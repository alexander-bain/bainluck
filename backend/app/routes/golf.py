"""
Golf category landing page endpoint.

Aggregates futures market odds across Polymarket, Kalshi, and The Odds API for golf tournaments.
Groups by tournament, merges cross-source golfer odds, and computes biggest movers.
Enriches with PGA tour schedule from DataGolf for accurate current-event detection.
"""

import asyncio
import inspect
import logging
import math
import re
import sys
import threading
import time
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, Callable, Mapping, Sequence

if TYPE_CHECKING:
    from app.services.datagolf_api import DataGolfPlayer

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy import literal, or_, select, text, func as sqlfunc
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models import FuturesMarket, FuturesOutcome, FuturesOddsSnapshot
from app.routes.admin_utils import _check_admin_secret
from app.services import get_db
from app.utils import golf_tournament_cache
from app.utils.datagolf_ids import (  # #13985
    EDITION_DATE_MATCH_WINDOW,
    parse_datagolf_id,
    pick_edition,
)
from app.utils.golf_blended_timeline import (
    GOLF_TIMELINE_BUILD_BUDGET_S,
    GOLF_TIMELINE_DIVISOR_ANCHOR_COUNT,
    GOLF_TIMELINE_FINISHED_ANCHOR_COUNT,
    GOLF_TIMELINE_FULL_FIELD_OUTCOME_LIMIT,
    GOLF_TIMELINE_FULL_MAX_DAYS,
    GOLF_TIMELINE_FULL_MAX_HOURS,
    GOLF_TIMELINE_MAX_BUCKETS,
    GOLF_TIMELINE_MAX_SQL_ROWS,
    GOLF_TIMELINE_PG_STATEMENT_TIMEOUT_MS,
    GOLF_TIMELINE_PLAY_BUCKET_SECONDS,
    GOLF_TIMELINE_PRE_RANGE_MAX_DAYS,
    GOLF_TIMELINE_PRE_TEE_MAX_BUCKETS,
    GOLF_TIMELINE_PROBE_BUCKET_CHUNK,
    GolfTimelineAbortedError,
    SnapshotReading,
    _ensure_utc,
    build_golf_blended_timeline,
    closed_bucket_cache_key,
    detach_winner_market,
    filter_datagolf_pre_tournament_overwrites,
    get_closed_bucket_cache,
    get_or_build_cached_timeline,
    history_fetch_floor,
    pick_anchor_eval_times,
    plan_probe_eval_times,
    plan_range_play_chunks,
    put_closed_bucket_cache,
    resolve_timeline_window_bounds,
    select_drawn_outcome_ids,
)
from app.utils.golf_evolution_market import (
    NON_CONTENDER_WINNER_RE,
    SETTLED_RESOLVE_MIN,
    contender_candidates,
    eligible_candidates,
    select_by_settled_resolution,
    select_by_snapshot_richness,
    select_team_match_play_evolution_market,
)
from app.utils.competition_identity import next_edition, resolve_competition  # #8139
from app.utils.majors_calendar import _as_utc_date  # one parser for the calendar's dates
from app.utils.odds_math import probability_to_american
from app.utils.golf_source_mark import golfer_price_mark, golfer_result_mark
from app.utils.golf_live_leaderboard import (
    _base_player_key,
    _canonical_player_key,
    _without_shared_name_moves,
    compute_1h_movement_from_timeline,
    enrich_leaderboard_payload,
    enrich_tournament_live_payload,
    extract_live_metadata_from_markets,
    is_confirmed_golf_finish,
    normalize_golfer_display_name_with_suffix,
    parse_datagolf_player_id,
    resolve_golf_tournament_state,
)
from app.utils.golf_status_helpers import (
    _golf_leaderboard_has_live_rows,
    _golf_status,
    _norm_player_name as _norm_lb_name,
)
from app.utils.futures_source_mark import futures_outcome_source_mark
from app.utils.source_mark import no_source_mark, quote_source_mark
from app.utils.futures_market_snapshot import reader_change_24h  # #10248
from app.utils.golf_event_format import (  # #7985
    canonical_team_side_name,
    is_team_match_play_key,
    is_team_side_name,
    normalize_team_side_name,
    select_team_side_matchup,
    withhold_individual_market,
)
from app.utils.golf_membership import (
    drop_foreign_field_markets,
    is_foreign_domain,
    is_prop_outcome,
)
from app.utils.golf_finished_winner import (
    build_detached_market_from_readings,
    leaderboard_updated_at,
    parse_golf_window_dt,
    resolve_finished_winner_end_cap,
    resolve_finished_winner_window,
    snapshot_bookmaker_for_market,
    stored_winner_is_post_end_contaminated,
)

logger = logging.getLogger(__name__)

router = APIRouter()

# ============================================================================
# Market validation — filter out non-golf false positives from LLM
# ============================================================================

# Non-golf terms in market names that indicate LLM miscategorization.
# The LLM sometimes classifies esports "Masters" events, entertainment props,
# and other non-golf markets as golf.
_NON_GOLF_RE = re.compile(
    r"\b(?:"
    # Esports
    r"vct|valorant|league\s+of\s+legends|\blol\b|dota|counter[-\s]?strike|"
    r"\bcs2?\b|esports?|overwatch|call\s+of\s+duty|fortnite|apex\s+legends|"
    r"rocket\s+league|starcraft|hearthstone|"
    # Sports leagues (not golf)
    r"\bnba\b|\bnfl\b|\bnhl\b|\bmlb\b|\bwnba\b|\bmls\b|\bufc\b|\bmma\b|"
    # Racquet sports that share tournament names with golf (#225: the "British
    # Open Squash" winner leaked into The (golf) Open's winner field and crowned
    # squash champion Paul Coll as a co-winner).
    r"\bsquash\b|\bbadminton\b|table\s+tennis|"
    r"\bepl\b|la\s+liga|serie\s+a|\bbundesliga\b|"
    r"super\s+bowl|world\s+series|stanley\s+cup|"
    # English football / EFL (prevents "EFL Championship" matching golf)
    r"\befl\b|english\s+football|football\s+league|"
    r"\bleague\s+(?:one|two)\b|championship\s+(?:relegation|promotion)|"
    r"\bfa\s+cup\b|\bcarabao\b|\bpremier\s+league\b|"
    r"\bligue\s+1\b|\beredivisie\b|\bscottish\b|"
    # Entertainment / media
    r"\boscar|emmy|grammy|golden\s+globe|tony\s+award|"
    r"netflix|hulu|disney\+|streaming|tv\s+show|television|"
    r"box\s+office|academy\s+award|"
    r"most[- ]watched|most[- ]streamed|"
    r"k-?pop|anime|manga|"
    r"movie|film\b|cinema|"
    r"reality\s+tv|talk\s+show|podcast|"
    r"album\s+of|concert|"
    r"motion\s+picture|producers?\s+guild|pga\s+award|"
    # Politics
    r"election|president(?:ial)?|senate|governor|congress|democrat|republican|"
    r"cabinet|supreme\s+court|"
    # Finance/crypto
    r"bitcoin|ethereum|crypto|stock\s+market|s&p|nasdaq|"
    # Weather
    r"temperature|weather|hurricane|tornado"
    r")\b",
    re.I,
)

# Positive golf signals — market names that indicate actual golf content.
# For Kalshi/Polymarket, passing the blocklist is necessary but not sufficient.
# The market name must also contain at least one golf-related term.
#
_GOLF_SIGNAL_RE = re.compile(
    r"\b(?:"
    r"golf|golfer|pga|lpga|"
    r"masters|"
    r"open|"
    r"classic|invitational|"
    r"ryder|presidents?\s+cup|"
    r"major|hole[-\s]in[-\s]one|"
    r"wgc|"
    r"liv\s+golf|korn\s+ferry|"
    r"dp\s+world|sunshine\s+tour|"
    r"asian\s+tour|european\s+tour|"
    r"top\s+\d+\s+finish|make\s+the?\s+cut|"
    r"birdie|bogey|eagle|par\s+\d|under\s+par"
    r")\b",
    re.I,
)

# ============================================================================
# The GENERIC-WORD gate (Q446) — a tournament word is not a sport claim
# ============================================================================
#
# `_GOLF_SIGNAL_RE` above accepts a market on `masters` alone, and `masters` is
# not a golf word: it is a generic English tournament word that darts, snooker,
# chess, esports and Philippine basketball all use. Measured on production
# 2026-08-29, that is not hypothetical. `GET /api/golf` was serving, inside its
# PGA Tour section:
#
#     New Zealand Darts Masters   15 "golfers"  (Simon Whitlock, James Wade)
#     Asia Masters 2026            4 "golfers"  (Dplus Challengers, T1 Esports
#                                                 Academy, NS Challengers, KT
#                                                 Challengers — a League of
#                                                 Legends bracket)
#
# The blocklist could not save either one: neither name contains a darts or an
# esports token, so both reached the allowlist and `masters` waved them through.
# Extending the blocklist is whack-a-mole — the next one is snooker, or pool, or
# a Masters of anything. The structural rule is that a GENERIC word is not
# evidence of a SPORT, so it may not stand alone.
#
# MONOTONE BY CONSTRUCTION, and that is the whole design (the rule `_is_placeholder_price`
# already follows below): this gate runs AFTER `_GOLF_SIGNAL_RE`, never instead of
# it, so it can only ever REJECT. No market that the golf page serves today starts
# being served because of this code. Verified over the full 7,622-row golf-identity
# population: 18 rejected, 0 admitted.
#
# WEAK: the words that may not stand alone.
_GOLF_WEAK_ONLY_RE = re.compile(
    r"\b(?:masters|open|classic|invitational|major)\b",
    re.I,
)

# ...and the rest of `_GOLF_SIGNAL_RE`, which may. Kept as its own pattern rather
# than as "signal minus weak" so that neither can be edited without the other
# being looked at.
_GOLF_STRONG_SIGNAL_RE = re.compile(
    r"\b(?:"
    r"golf|golfer|pga|lpga|"
    r"ryder|presidents?\s+cup|"
    r"hole[-\s]in[-\s]one|"
    r"wgc|"
    r"liv\s+golf|korn\s+ferry|"
    r"dp\s+world|sunshine\s+tour|"
    r"asian\s+tour|european\s+tour|"
    r"top\s+\d+\s+finish|make\s+the?\s+cut|"
    r"birdie|bogey|eagle|par\s+\d|under\s+par"
    r")\b",
    re.I,
)

# CORROBORATION 1 — Kalshi writes the tour into the ticker, ahead of the event
# name, and it does so systematically. That is a claim by the VENUE rather than by
# our own classifier, which is what makes it worth reading: `KXLPGAR2LEAD-CPKWO26`
# ("CPKC Women's Open End of Round 2 Leader") is real LPGA golf whose name says
# only "Open", and the first cut of this rule dropped it along with the darts.
#
# `KXPGAAWARDS` (the Producers Guild film awards) shares the `KXPGA` prefix and is
# NOT excluded here: `_NON_GOLF_RE` already refuses it on "pga award"/"motion
# picture" several lines earlier, so it never reaches corroboration.
#
# #6243: `dpwt` is the same tour abbreviated. Kalshi writes the DP World Tour
# placement series as `KXDPWTTOP5-…`/`KXDPWTTOP10-…` ("Fedex Open De France: Top 5
# Finishers"), and without it those failed this gate on the bare word "Open".
_KALSHI_GOLF_TICKER_RE = re.compile(
    r"^kx(?:pga|lpga|dpworldtour|dpwt|kornferry|kftour|liv|champtour|golf|prescup|rydercup)",
    re.I,
)

# #6243 — a TOURNAMENT QUESTION. The venue's golf ticker above is only read by the
# generic-word gate, which runs for a name `_GOLF_SIGNAL_RE` already accepted. A
# regular tour event is named "<Sponsor> Championship", which carries no golf word
# at all, so "Alfred Dunhill Links Championship Winner" (`KXDPWORLDTOUR-ALDLC26`, the
# traded field for the week's tournament) was refused before its ticker was ever
# read, and the golf hub's Win Probability chart had only DataGolf's one-snapshot
# model to draw. A no-signal name is admitted when the ticker declares golf AND the
# name asks one of the questions a golf tournament is asked. Both are required:
# Kalshi's Presidents Cup series (`KXPRESCUPMATCH`) writes "Singles: A vs B", which
# is golf but no tournament of its own, and must stay out of the tournament list.
_GOLF_TOURNAMENT_QUESTION_RE = re.compile(
    r"\bwinner\s*$|\bround\s+\d+\s+leader\b|\btop\s+\d+\s+finishers?\b",
    re.I,
)

# CORROBORATION 2 — a named golf event, not a generic word. `masters` and
# `the open` are absent because they are the two ambiguous ones and have measured
# disambiguators of their own (`_is_the_masters`, `_is_the_open`), which the caller
# consults separately.
_GOLF_MAJOR_NAME_RE = re.compile(
    r"\b(?:"
    r"u\.?s\.?\s+open|pga\s+championship|players\s+championship|"
    r"ryder\s+cup|presidents?\s+cup|tour\s+championship|fedex\s+cup|"
    # The full name is unambiguous where the bare word is not: chess writes
    # "Grand Masters", darts "Darts Masters", the PBA "Fuel Masters". Only Augusta
    # writes "Masters Tournament" — and `_is_the_masters` will not vouch for
    # "the 2022 US Masters Tournament", because "us" is not one of the two words
    # it allows in front.
    r"masters\s+tournament"
    r")\b",
    re.I,
)

# CORROBORATION 3 — a golf MARKET SHAPE. "Will <player> finish in the Top 10 at
# the 2026 <event>?" is how Polymarket writes a golf placement market, and those
# names carry no golf word at all beyond the event's own generic one. Not promoted
# into `_GOLF_STRONG_SIGNAL_RE`, because that pattern is also the outer gate and
# adding a term to it would ADMIT 2,197 markets the page does not serve today —
# measured, and out of scope for a queue whose ship is removing wrong content.
_GOLF_SHAPE_RE = re.compile(
    r"\bfinish\s+in\s+the\s+top\s+\d+\b|\balbatross\b",
    re.I,
)


# Kalshi external_id patterns that are NOT golf despite LLM classification.
# These tickers indicate tennis or cross-sport markets.
_NON_GOLF_TICKER_RE = re.compile(
    r"kxgrandslam|kxgolftennis",
    re.I,
)


def _is_golf_market(market) -> bool:
    """Validate that a market is actually golf-related, not a false positive."""
    source = market.source or ""
    external_id = (market.external_id or "").lower()
    name = market.name or ""

    # DataGolf markets: always golf
    if source == "datagolf":
        return True

    # Odds API markets: trust the sport key prefix
    if source == "odds_api":
        return external_id.startswith("golf_")

    # Reject markets with non-golf Kalshi tickers (tennis grand slams, cross-sport)
    if _NON_GOLF_TICKER_RE.search(external_id):
        return False

    # For Kalshi/Polymarket: reject markets with clear non-golf signals
    if _NON_GOLF_RE.search(name):
        return False

    # UX-P168: the same question, asked of the #1625 membership authority rather
    # than of this module's private copy. `_NON_GOLF_RE` and `FOREIGN_TERMS` had
    # drifted apart — the authority knows domains (darts, snooker, chess, rodeo)
    # this regex never listed, and every one of them runs an event called a
    # "Masters" or an "Open", which `_GOLF_SIGNAL_RE` accepts on its own.
    if is_foreign_domain(name):
        return False

    # Require at least one positive golf signal in the market name.
    # This catches entertainment markets that the LLM miscategorized as golf
    # (e.g., movie/show names) which don't trigger the blocklist but also
    # have no golf-related terms.
    if not _GOLF_SIGNAL_RE.search(name):
        # #6243: the venue declared golf in the ticker and the name is a
        # tournament question — see `_GOLF_TOURNAMENT_QUESTION_RE`.
        if _KALSHI_GOLF_TICKER_RE.search(external_id) and _GOLF_TOURNAMENT_QUESTION_RE.search(name):
            return True
        logger.debug("Golf filter: rejected '%s' (source=%s) — no golf signal", name, source)
        return False

    # THE GENERIC-WORD GATE (Q446). Everything above is unchanged; this runs after
    # it and can only reject. A market whose ONLY golf signal is a word every sport
    # owns must corroborate golf somewhere our classifier did not write it: the tour
    # the market itself declares (Kalshi encodes it in the ticker — `KXDPWORLDTOUR-OMEM26`
    # is how the real Omega European Masters survives this), a named golf event, one
    # of the two ambiguous majors via its own disambiguator, or a golf market shape.
    #
    # `llm_sport_category` is deliberately NOT corroboration: it is the field that put
    # every one of these rows here, so reading it back would be the classifier
    # vouching for itself.
    if _GOLF_STRONG_SIGNAL_RE.search(name):
        return True
    if not _GOLF_WEAK_ONLY_RE.search(name):
        # Signalled by something in `_GOLF_SIGNAL_RE` that is in neither list —
        # unreachable while the two patterns partition it, and an accept rather than
        # a reject so a future edit to one pattern cannot silently empty the page.
        return True
    if (
        _KALSHI_GOLF_TICKER_RE.search(external_id)
        or _declared_tour(name, external_id) is not None
        or _GOLF_MAJOR_NAME_RE.search(name)
        or _GOLF_SHAPE_RE.search(name)
        or _is_the_masters(name)
        or _is_the_open(name)
    ):
        return True

    logger.debug(
        "Golf filter: rejected '%s' (source=%s) — generic tournament word with no "
        "golf corroboration",
        name,
        source,
    )
    return False


# ============================================================================
# The golf identity prefilter — LAT-P058 / #1866
# ============================================================================
#
# This is the SQL superset that feeds `_is_golf_market` on the completed-tournament
# path. It was, when measured on production v3817, **the single largest consumer of
# physical reads in the entire database**:
#
#     1,110 calls/day · 492.2 MB physically read per call · mean 2,742 ms
#     = 533.7 GB/day = 19% of every physical read the database performs
#
# It reads 7,169 rows out of 779,617 (0.92%) and pays a full sequential scan of a
# 977 MB heap to find them, because the `OR` defeats every index on the table.
#
# THE MEASUREMENT THAT SHAPES THIS CODE (LAT-P058, production, `EXPLAIN` only):
#
#   | shape | plan | total cost |
#   |---|---|---|
#   | `OR`    | one Seq Scan                             | 128,191.5 |
#   | `UNION` | TWO Seq Scans + Sort + Unique            | 255,180.0 |
#
# A `UNION` rewrite of this predicate was built, indexed, measured, and **REFUSED**.
# It is not here, and it is not behind a flag. `docs/rulings/076-planner-cost-cannot-
# rank-two-statements.md` and `docs/audits/latency/lat-p061-split-scan-refused.md`
# carry the numbers; the short version, from 11 `EXPLAIN ANALYZE` runs whose last 8
# alternated the two shapes so warm-cache drift could not favour either arm:
#
#   | shape                        | planner cost | warm median | shared buffers |
#   |------------------------------|--------------|-------------|----------------|
#   | `OR` (this code, post-index) |     12,243.9 |  ≈ 18.4 ms  |          1.00x |
#   | `UNION`                      |      4,361.8 |  ≈ 88.2 ms  |      **2.45x** |
#
# The `UNION` is **4.79x SLOWER** while costing 2.8x LESS on paper — 94 of its 98 ms
# is a `HashAggregate` the `OR` never pays and the planner priced at nearly nothing.
# That inversion is ruling 076's first clause: planner cost cannot rank two different
# statements, only two plans for the same one.
#
# **THE DDL ALONE WAS THE WHOLE WIN, with the rewrite never once reachable.** The two
# partial indexes below took planner cost 128,191.5 -> 12,243.92, per-call physical
# reads 516.7 -> 2.395 MB (~216x, 427.6 -> 3.2 GB/day), warm runtime ~2,900 -> ~18 ms.
# Do not reintroduce the split scan to "finish" that work; the work is finished, and
# the split scan was never the part that did it.
#
# Ruling 076's second clause is why no flag survives here: measured-worse code behind
# a permanently-off switch is not a rollback path, it is a trap. A green-tested,
# documented alternative one `heroku config:set` away reads as an unfinished migration
# rather than a closed experiment, and someone eventually finishes it (#1917).

#: The two partial indexes this `OR` depends on for its `BitmapOr`. Live and
#: load-bearing — named here so the spec, the DDL and the code cannot drift apart
#: silently. NOT optional: without them this predicate is a full seq scan of a 977 MB
#: heap, which is the 19%-of-all-physical-reads defect described above.
GOLF_IDENTITY_INDEXES = ("ix_fm_golf_identity_category", "ix_fm_golf_identity_extid")


def golf_identity_select():
    """The golf identity prefilter: one statement, the indexed `OR`.

    Selects exactly the four columns the caller reads — `_is_golf_market` uses
    source/external_id/name and the slug test uses name — and no outcomes.

    There is deliberately no alternative shape and no switch. See the module comment
    above for the measurement that refused the `UNION`, and
    `test_golf_identity_prefilter.py` for the compiled-SQL and predicate-level proofs
    that this shape selects what it claims to.
    """
    cols = (
        FuturesMarket.id,
        FuturesMarket.source,
        FuturesMarket.external_id,
        FuturesMarket.name,
    )
    by_external_id = FuturesMarket.external_id.ilike("golf_%")
    by_category = FuturesMarket.llm_sport_category == "golf"

    return select(*cols).where(or_(by_external_id, by_category))


# ============================================================================
# Tournament classification
# ============================================================================

# Patterns that look like "Open Championship" but are NOT The Open Championship.
# Must be checked before _TOURNAMENT_PATTERNS to prevent false classification.
# "senior open" catches the U.S. Senior Open Championship (KXCHAMPTOUR-USSOC*)
# and The Senior Open Championship — Champions/senior-tour majors whose names
# contain "Open Championship" and would otherwise fold into The (British) Open's
# family, contaminating its winner group with a different field (L2-90 render gap).
# "last-chance qualifier"/"final qualifying" catch The Open's DISTINCT pre-tournament
# Final Qualifying event (KXPGATOUR-THOLCQ26, "The Open: Last-Chance Qualifier
# Winner") — a separate field of hopefuls competing for entry, not the championship
# itself; it name-matches "the open" and would otherwise surface on the championship
# page (L2-93 render gap, caught on the Open debut-eve pass).
_NOT_THE_OPEN_RE = re.compile(
    r"south\s+african\s+open|joburg\s+open|kenya\s+open|senior\s+open"
    r"|last[-\s]?chance\s+qualifier|final\s+qualifying",
    re.I,
)

# Order matters: more specific patterns first
_TOURNAMENT_PATTERNS = [
    (re.compile(r"(?:the\s+)?masters(?:\s+(?:tournament|golf|winner|champion))?(?!\s+(?:tour|bangkok|shanghai|madrid|tokyo|reykjavik|copenhagen))", re.I), "masters"),
    # NOTE: "Augusta National Invitational" is a Kalshi participation/field
    # market, NOT a winner market. Do NOT map it to "masters" — its high
    # per-golfer probabilities (80-95%) corrupt winner market averages.
    # It is suppressed below via the market probability sum guard.
    (re.compile(r"pga\s+championship", re.I), "pga_championship"),
    (re.compile(r"us\s+open|u\.s\.\s+open", re.I), "us_open"),
    (re.compile(r"the\s+open\s+championship|(?:the\s+)?open\s+championship|british\s+open|the\s+open\b", re.I), "the_open"),
    (re.compile(r"players\s+championship", re.I), "players"),
    (re.compile(r"ryder\s+cup", re.I), "ryder_cup"),
    (re.compile(r"presidents?\s+cup", re.I), "presidents_cup"),
    (re.compile(r"liv\s+golf", re.I), "liv"),
    (re.compile(r"tomorrow'?s?\s+golf\s+league|tgl\s+champion", re.I), "tgl"),
]

# #950: Polymarket intermittently obfuscates major trademarks (e.g. "uptspt
# Open" for "U.S. Open"). A scrambled name shares too few words with the real
# major, so it orphans into a separate card instead of merging. Normalize known
# scrambles to the canonical name BEFORE pattern matching. Small + reusable —
# extend as new scrambles are observed. (Defensive: as of prod 2026-06-18 no
# scrambled major name is present — current Polymarket major names are clean —
# but the obfuscation recurs, so this is forward insurance.)
_SCRAMBLED_MAJOR_FIXUPS: list[tuple[re.Pattern, str]] = [
    (re.compile(r"uptspt\s+open", re.I), "U.S. Open"),
]


def _fix_scrambled_major(market_name: str) -> str:
    """Replace a known scrambled major name with its canonical form."""
    for pattern, canonical in _SCRAMBLED_MAJOR_FIXUPS:
        if pattern.search(market_name):
            return pattern.sub(canonical, market_name)
    return market_name


TOURNAMENT_DISPLAY_NAMES = {
    "masters": "The Masters",
    "pga_championship": "PGA Championship",
    "us_open": "U.S. Open",
    "the_open": "The Open Championship",
    "players": "The Players Championship",
    "ryder_cup": "Ryder Cup",
    "presidents_cup": "Presidents Cup",
    "liv": "LIV Golf",
    "tgl": "TGL",
    "other": "Other Tournaments",
    # Women's variants — separated from men's to prevent cross-contamination
    "masters_womens": "The Masters (Women's)",
    "pga_championship_womens": "KPMG Women's PGA Championship",
    "us_open_womens": "U.S. Women's Open",
    "the_open_womens": "AIG Women's Open",
    "players_womens": "The Players Championship (Women's)",
}

MAJOR_TOURNAMENTS = {"masters", "pga_championship", "us_open", "the_open"}


# ============================================================================
# Fold discriminators — LEVEL and TOUR (UX-P126 / F4)
# ============================================================================
#
# `_normalize_tournament`'s Priority-1 patterns are SUBSTRING matches. Any market
# whose name merely CONTAINS a major's noun was claimed by that major's key, so
# unrelated events folded onto one card. Measured live 2026-08-24, key `masters`
# claimed 22 open markets spanning SEVEN distinct real-world events:
#
#   * Masters Tournament Winner            (odds_api — the actual Augusta major)
#   * Husqvarna British Masters ... x6     (DP World Tour, datagolf + kalshi)
#   * DP World Tour: British Masters x7    (the same event, polymarket)
#   * Asia Masters 2026 Winner             (not golf)
#   * Masters London 2026 x4               (Valorant)
#   * New Zealand Darts Masters: Winner    (darts)
#   * Hitpoint Masters 2026 Summer: Winner (esports)
#
# The user-visible cost is NOT a messy card — it is a MISSING one. The folded key
# inherits Augusta's DataGolf schedule (`_TOURN_TO_SCHED_KEY`), whose end_date is
# April, so `_filter_stale_tournaments` drops the whole group. On 2026-08-24 the
# Husqvarna British Masters — a real DP World Tour event teeing off in three days,
# with 13 open markets across three sources — was absent from `/api/golf` entirely,
# while the Tour Championship (identical Aug-27..30 dates) rendered fine.
#
# Two discriminators gate the claim; gender is handled separately by `_WOMENS_RE`.

# LEVEL: "Masters" alone is the major. Every other event qualifies the word with a
# sponsor, a place, or a discipline. Claim the major only when nothing qualifies it.
_MASTERS_TOKEN_RE = re.compile(r"\bmasters\b", re.I)
_MASTERS_ALLOWED_BEFORE = {"the", ""}
_MASTERS_ALLOWED_AFTER = {"tournament", "golf", "winner", "champion", "champions",
                          "odds", "field", "top", ""}


def _word_at(tokens: list[str], index: int) -> str:
    """Alphanumeric-only form of a boundary token, or '' when absent."""
    if not tokens:
        return ""
    return re.sub(r"[^a-z0-9]", "", tokens[index].lower())


# A clause separator ends the qualifier's reach. "PGA Tour: Masters Tournament" is
# Augusta with a source prefix, not an event called "Tour Masters" — without this,
# the level guard refused a legitimate Polymarket major.
_CLAUSE_END_RE = re.compile(r"[:\-–—,(|]\s*$")


def _preceding_word(text_before: str) -> str:
    """The qualifier immediately before a token, or '' across a clause boundary."""
    if not text_before.strip() or _CLAUSE_END_RE.search(text_before):
        return ""
    return _word_at(text_before.split(), -1)


def _is_the_masters(market_name: str) -> bool:
    """True only when 'Masters' in this name means the Augusta major."""
    for match in _MASTERS_TOKEN_RE.finditer(market_name):
        prev = _preceding_word(market_name[: match.start()])
        nxt = _word_at(market_name[match.end():].split(), 0)
        if prev and not (prev in _MASTERS_ALLOWED_BEFORE or prev.isdigit()):
            continue
        if nxt and not (nxt in _MASTERS_ALLOWED_AFTER or nxt.isdigit()):
            continue
        return True
    return False


# LEVEL, the same shape for `the_open`. Its specific arms ("Open Championship",
# "British Open") are unambiguous and bypass the check entirely, so the major's own
# card is never at risk. The bare `the open` arm is the loose one: it claimed
# "Will Anthropic sign the Open Weights and American AI Leadership letter?", where
# "open" is an ADJECTIVE. In golf it is a noun — terminal, or followed by a golf
# market-type word.
_THE_OPEN_BARE_RE = re.compile(r"\bthe\s+open\b", re.I)
_THE_OPEN_SPECIFIC_RE = re.compile(r"open\s+championship|british\s+open", re.I)
_THE_OPEN_ALLOWED_AFTER = {
    "championship", "champion", "winner", "golf", "tournament", "odds", "field",
    "top", "make", "cut", "round", "rounds", "leader", "finish", "finishers",
    "hole", "holes", "first", "second", "third", "fourth", "final", "playoff",
    "at", "in", "this", "next", "by", "before", "after", "",
}


def _is_the_open(market_name: str) -> bool:
    """True only when 'the Open' in this name means The Open Championship."""
    if _THE_OPEN_SPECIFIC_RE.search(market_name):
        return True
    for match in _THE_OPEN_BARE_RE.finditer(market_name):
        nxt = _word_at(market_name[match.end():].split(), 0)
        if nxt and not (nxt in _THE_OPEN_ALLOWED_AFTER or nxt.isdigit()):
            continue
        return True
    return False


# TOUR: a men's major is played on the PGA Tour; a market that explicitly declares
# one of these other tours is, by that declaration, a different event. `pga` is NOT
# here (Polymarket prefixes majors with "PGA Tour:"), and `lpga` is NOT here
# (gender is the `_womens` suffix's job, and `us_open_womens` is a real card).
_MAJOR_EXCLUSIVE_TOURS = {"dp_world", "korn_ferry", "sunshine", "asian", "tgl", "liv"}

_DECLARED_TOUR_PATTERNS = [
    (re.compile(r"\bdp\s+world\s+tour\b|\beuropean\s+tour\b", re.I), "dp_world"),
    (re.compile(r"\bkorn\s+ferry\b|\bnationwide\s+tour\b", re.I), "korn_ferry"),
    (re.compile(r"\bsunshine\s+tour\b", re.I), "sunshine"),
    (re.compile(r"\basian\s+tour\b", re.I), "asian"),
    (re.compile(r"\bliv\s+golf\b", re.I), "liv"),
    (re.compile(r"\btgl\b|tomorrow'?s?\s+golf\s+league", re.I), "tgl"),
]

# Kalshi encodes the tour in the ticker prefix, ahead of the event name.
_KALSHI_TICKER_TOUR_RE = [
    (re.compile(r"^kxdpworldtour", re.I), "dp_world"),
    (re.compile(r"^kxkornferry", re.I), "korn_ferry"),
    (re.compile(r"^kxliv", re.I), "liv"),
]


def _declared_tour(market_name: str, external_id: str | None = None) -> str | None:
    """The tour this market explicitly declares, or None when it declares nothing.

    Absence is permissive on purpose: cross-source folding is the product, and the
    odds_api major ("Masters Tournament Winner") declares no tour at all. Only an
    explicit CONTRADICTION blocks a fold.
    """
    eid = external_id or ""
    if eid.startswith("datagolf:"):
        parts = eid.split(":")
        if len(parts) >= 2:
            mapped = _datagolf_tour_to_key(parts[1])
            if mapped:
                return mapped
    for pattern, tour in _KALSHI_TICKER_TOUR_RE:
        if pattern.search(eid):
            return tour
    for pattern, tour in _DECLARED_TOUR_PATTERNS:
        if pattern.search(market_name):
            return tour
    return None


# The market-type tail that turns one tournament into one card. Separator optional.
_MARKET_TYPE_SUFFIX_RE = re.compile(
    r"\s*(?:[-–:]\s*)?(?:"
    r"Tournament\s+Winner|Winner|Champion"
    r"|Top\s+\d+(?:\s+Finish(?:ers)?)?"
    r"|(?:To\s+)?Make\s+(?:the\s+)?Cut"
    r"|(?:End\s+of\s+)?Round\s+\d+\s+Leader"
    r"|(?:First|Second|Third|Fourth|Final)\s+Round\s+Leader"
    r"|Hole[-\s]?in[-\s]?One"
    r")\s*\??\s*$",
    re.I,
)


_TOUR_PREFIX_RE = re.compile(
    r"^(?:PGA\s+Tour|DP\s+World\s+Tour|European\s+Tour|LPGA|Korn\s+Ferry\s+Tour"
    r"|Asian\s+Tour|Sunshine\s+Tour):\s*",
    re.I,
)


def _strip_market_chrome(name: str) -> str:
    """Drop the tour prefix and the market-type tail, leaving the event name."""
    clean = _MARKET_TYPE_SUFFIX_RE.sub("", name)
    clean = _TOUR_PREFIX_RE.sub("", clean)
    return re.sub(r"\s*\?\s*$", "", clean).strip()


def _slug_tournament(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")


def _display_name_from_markets(tourn_key: str, tourn_markets: list) -> str | None:
    """Recover the venue's own spelling of a tournament from its member markets.

    The key is a slug, and `_slug_tournament` turns every non-alphanumeric run
    into a separator rather than deleting it, so `Children's` and `Children S`
    collapse to the same `children_s` token. Re-casing the key cannot rebuild
    the apostrophe from that, which is how the Korn Ferry card came to read
    "Nationwide Children S Hospital Championship" (#7020). The markets still
    carry the real spelling, so read it there and keep the key for identity.

    Members disagree, though. One BMW PGA family carries both
    `BMW PGA Championship: To Make the Cut` and `Bmw Pga Championship: Top 10
    Finishers` (#7348), so taking the first member is a coin flip that can turn
    one garbled name into another. Prefer a candidate `.title()` could NOT have
    produced: an apostrophe, an ampersand or an acronym is exactly the
    information the slug destroyed, while a candidate equal to its own
    `.title()` carries none. Ties go to the most common spelling and then to
    the first seen, so a card does not rename itself between two requests that
    happened to order the markets differently.

    The slug-equality filter is the safety property, not a tidiness check: an
    accepted candidate slugifies back to this same key, so this can only
    restore characters the slug erased and can never change WHICH tournament
    the card is about. A member carrying a different event, or chrome we do not
    strip, is refused and the caller keeps its existing fallback.

    The one part of a key that no venue wrote is the `_womens` suffix the
    grouping appends when a member matches `_WOMENS_RE`. No member slugifies
    to `nw_arkansas_championship_womens`, so every LPGA card fell through to
    re-casing its key and read "Nw Arkansas Championship Womens" (#8124). A
    candidate may therefore match the key with that suffix removed. Gender is
    not lost: the card's `is_womens` and its LPGA tour label are computed from
    the member names, not from this string.
    """
    identity_keys = {tourn_key, tourn_key.removesuffix("_womens")}
    counts: dict[str, int] = {}
    for market in tourn_markets:
        name = getattr(market, "name", None)
        if not name:
            continue
        candidate = _strip_market_chrome(name)
        if not candidate or _slug_tournament(candidate) not in identity_keys:
            continue
        counts[candidate] = counts.get(candidate, 0) + 1

    if not counts:
        return None
    return max(counts, key=lambda c: (c != c.title(), counts[c]))


def _major_claim_allowed(key: str, market_name: str, external_id: str | None) -> bool:
    """Gate a Priority-1 major claim on the LEVEL and TOUR discriminators."""
    if key == "masters" and not _is_the_masters(market_name):
        return False
    if key == "the_open" and not _is_the_open(market_name):
        return False
    if key in MAJOR_TOURNAMENTS:
        declared = _declared_tour(market_name, external_id)
        if declared in _MAJOR_EXCLUSIVE_TOURS:
            return False
    return True


# Tokens every LIV market shares, so none of them can distinguish one LIV event
# from another. "liv golf" is the tour's name; it is the question, not the answer.
_LIV_GENERIC_TOKENS = {"liv", "golf", "tour", "tournament"}


def _names_a_scheduled_liv_event(market_name: str, schedule: list[dict] | None) -> bool:
    """True if this market names a SPECIFIC LIV event that the schedule knows about.

    UX-P127 residual 2. Priority-1's `liv\\s+golf` pattern is a tour claim, and it was
    swallowing the events: nine open markets sat under key `liv` on 2026-08-24 —
    LIV Golf Indianapolis (5), LIV Golf New York (2), a corporate-shutdown question
    and a Q1-2027 eligibility question — one bucket holding four different subjects.

    The discriminator is anchored on the SCHEDULE rather than a city regex, for the
    same reason F4's was anchored on the tour: a regex would have to enumerate every
    venue LIV ever visits, and the day it misses one the market silently rejoins the
    bucket. With no schedule (DataGolf down) this returns False and the tour key is
    kept — no authority, no split.

    A match requires the event's DISTINGUISHING tokens, not merely a shared one.
    "LIV Golf New York" needs both `new` and `york`, so "announce a new team" cannot
    forge the claim — one shared token is exactly how F4's original defect worked.
    """
    if not schedule:
        return False

    market_tokens = {w.lower() for w in re.findall(r"[a-z]{3,}", market_name, re.I)}

    for entry in schedule:
        name = entry.get("name", "")
        if not re.search(r"\bliv\s+golf\b", name, re.I):
            continue
        distinguishing = {
            w.lower() for w in re.findall(r"[a-z]{3,}", name, re.I)
        } - _LIV_GENERIC_TOKENS
        if not distinguishing:
            continue
        # One-word venues ("Indianapolis") need that word; multi-word venues
        # ("New York") need at least two, so no single generic word suffices.
        needed = min(2, len(distinguishing))
        if len(market_tokens & distinguishing) >= needed:
            return True

    return False


# PGA Tour Signature Events — elevated purse/field, top-tier regular season events
_SIGNATURE_EVENTS = {
    "arnold_palmer_invitational",
    "the_genesis_invitational",
    "genesis_invitational",
    "the_players_championship",
    "memorial_tournament",
    "the_sentry",
    "at_t_pebble_beach",
    "at_t_pebble_beach_pro_am",
    "rbc_heritage",
    "wells_fargo_championship",
    "travelers_championship",
    "fedex_st_jude_championship",
}

from app.utils.name_normalization import clean_slug as _clean_slug, strip_diacritics as _strip_diacritics_canonical, _SPONSOR_SUFFIX_RE

TOURNAMENT_ORDER = [
    "masters", "pga_championship", "us_open", "the_open",
    "players", "ryder_cup", "presidents_cup",
    # Women's majors after men's majors
    "masters_womens", "pga_championship_womens", "us_open_womens", "the_open_womens",
    "liv", "tgl", "other",
]

# Max golfers to return per tournament
_MAX_GOLFERS = 15

# Outcomes that are not individual golfer names — skip these.
# Catches prop market outcomes that leak through when Kalshi groups
# multiple market types (winner, tour, nationality, score, margin)
# under the same tournament name.
_PROP_OUTCOME_RE = re.compile(
    r"(?:"
    r"\d\+\s|"                   # "1+ golf major..."
    r"\bany\s+golfer\b|"         # "Any golfer"
    r"\bcombined\b|"             # "...combined"
    r"\band\b.*\bcombined\b|"    # "X, Y, and Z combined"
    r"^yes$|^no$|"               # Binary yes/no outcomes
    # Tour name outcomes (from "tour of winner" props)
    r"^pga\s+tour$|"             # "PGA Tour"
    r"^liv$|"                    # "LIV"
    r"^dp\s+world|"              # "DP World Tour"
    r"^european\s+tour|"         # "European Tour"
    r"^korn\s+ferry|"            # "Korn Ferry Tour"
    r"^asian\s+tour|"            # "Asian Tour"
    # Country/region outcomes (from "nationality of winner" props)
    r"\bunited\s+states\b|"      # "United States"
    r"\bunited\s+kingdom\b|"     # "United Kingdom & Ireland"
    r"\bcontinental\s+europe\b|" # "Continental Europe"
    r"\brest\s+of\s+(?:the\s+)?world\b|" # "Rest of World"
    r"^(?:europe|asia|africa|australia|international)$|"  # Single-word regions
    # Score/margin outcomes (from "winning score" and "margin" props)
    r"\bexactly\s+\d+|"          # "Exactly 1 stroke", "Exactly 0 strokes"
    r"\bstroke|"                  # Anything with "stroke(s)"
    r"\bwinning\s+score|"        # "Winning Score: -13 to -15"
    r"-\d+\s+to\s+-\d+|"         # Score ranges like "-13 to -15"
    r"\bunder\s+par\b|"          # "Under par" props
    r"\bover\s+par\b|"           # "Over par" props
    r"\bbogey|"                   # "Bogey-free round" etc.
    r"\bbirdie"                   # "Most birdies" etc.
    r")",
    re.I,
)

# Ordinal words a source may use where another uses a digit. UX-P070: the round-leader
# exclusion below enumerated Kalshi's digit phrasing ("Round 2 Leader") plus exactly ONE
# hand-patched word ("first round leader"), so Polymarket's "Second/Third/Final Round
# Leader" classified as an OUTRIGHT WINNER market. Enumerating a naming convention is
# only ever complete for the source it was read off; spell both spellings once, here.
_ORDINAL_WORD = r"first|second|third|fourth|fifth|sixth|seventh|final"

# Round-leader markets in EITHER phrasing and EITHER spelling — "Round 2 Leader",
# "End of Round 1 Leader", "First Round Leader", "Second Round Leader", "2nd Round
# Leader". These are placement markets about a single round, never the tournament
# winner, and must never reach the winner field.
_ROUND_LEADER_RE_SRC = (
    r"\bround\s+(?:\d+|" + _ORDINAL_WORD + r")\s+leader\b|"
    r"\b(?:\d+(?:st|nd|rd|th)|" + _ORDINAL_WORD + r")\s+round\s+leader\b"
)

# Markets that are NOT outright winner markets — exclude from headline probability.
# These include field/participation markets, placement, and prop bets.
#
# UX-P070 — this pattern was wrong in BOTH directions, and both errors came from
# reading one source's titles:
#   * UNDER-exclusion: see `_ROUND_LEADER_RE_SRC` above.
#   * OVER-exclusion: `\btour\b.*\bwinner\b` was written for the Kalshi prop "Tour of
#     Winner", but `.*` makes it swallow every tour-PREFIXED title Polymarket uses —
#     "PGA Tour: FedEx St. Jude Championship Winner", "DP World Tour: … Winner",
#     "Korn Ferry Tour: … Winner". Measured across futures_markets: 23 golf markets
#     dropped (20 resolved carrying 1,957 priced outcomes), and ZERO golf true
#     positives — there is no golf "Tour of Winner" market in the table at all.
#     The correct phrasing was already derived once, for #955, and is documented in
#     `app.utils.golf_evolution_market.NON_CONTENDER_WINNER_RE` with a comment naming
#     this exact over-breadth ("must NOT match a real field like 'PGA Tour: U.S. Open
#     Winner' … rather than a broad 'tour .* winner'"). It was applied to the CHART
#     consumer and not to this one, so the two copies disagreed and the aggregation
#     kept the broken half. Same prop phrasing is used here now.
_NON_WINNER_MARKET_RE = re.compile(
    r"(?:"
    r"\bcompete\s+(?:in|at)\b|"  # "Golfers to compete in/at The Masters"
    r"\bplay\s+(?:in|at)\b|"     # "Will Tiger Woods play in/at..."
    r"\bparticipat|"             # "participate in"
    # Kalshi's participation market, by its full name. The bare word also refused
    # every tournament called "... Invitational", which then had no winner market
    # left and so no card (#16504).
    r"\baugusta\s+national\s+invitational\b|"
    r"\bmake\s+(?:the\s+)?cut\b|" # "Make Cut" / "Make the Cut" placement markets
    r"\bmade\s+(?:the\s+)?cut\b|" # "Made Cut" / "Made the Cut" (past tense)
    r"\bTop\s+\d+\b|"            # "Top 5/10/20 Finishers"
    + _ROUND_LEADER_RE_SRC + r"|"  # every round-leader phrasing/spelling (UX-P070)
    + r"\b(?:miss|made)\s+the\s+cut\b|"
    r"\bfield\s+size\b|"         # "Field size" props
    r"\bnumber\s+of\b|"          # "Number of birdies" etc.
    r"\bhole[- ]in[- ]one\b|"    # Hole-in-one props
    r"\bplayoff\b|"              # "Will there be a playoff"
    r"\bwill\b.*\bplay\b|"       # "Will X play in..."
    r"\bwill\b.*\bcompete\b|"    # "Will X compete in/at..."
    r"\btee\s+(?:it\s+)?up\b|"   # "Will X tee up at..."
    r"\bin\s+the\s+field\b|"     # "Will X be in the field?"
    r"\bcaptain\b|"              # "U.S. Team Captain at 2027 Ryder Cup"
    # Prop market types (Kalshi creates separate events for these)
    r"\bnationality\b|"          # "Nationality of Winner"
    # "Country/Tour/Region of (the) Winner" — the PROP phrasing, not a broad
    # `country|tour .* winner`, which swallowed real tour-prefixed winner fields
    # (UX-P070; phrasing proven by #955's NON_CONTENDER_WINNER_RE).
    r"\b(?:country|tour|region|state)\s+of\s+(?:the\s+)?winner\b|"
    r"\bwinner'?s?\s+tour\b|"    # "Winner's Tour"
    r"\bwinning\s+score\b|"      # "Winning Score"
    r"\bscore\s+range\b|"        # "Score Range"
    r"\bmargin\s+of\s+victory\b|" # "Margin of Victory"
    r"\bwinning\s+margin\b|"     # "Winning Margin"
    r"\bmargin\s+in\s+stroke|"   # "Margin in strokes"
    r"\b(?:over|under)\s+par\b|" # "Over/Under Par"
    r"\bstroke[s]?\s+(?:margin|lead|ahead)\b" # "Strokes margin/lead"
    r")",
    re.I,
)

# Positive outright-winner signal — paired with _NON_WINNER_MARKET_RE (which
# excludes props like "Nationality of Winner") to detect a true winner field.
_WINNER_MARKET_RE = re.compile(r"\b(?:winner|to\s+win)\b", re.I)

# The evolution-chart pick (which winner market draws the path-to-resolution
# line) moved to `app.utils.golf_evolution_market` as a pure module, alongside the
# LAT-P020/#1107 fix that batched its inputs — ruling 005, extract-on-touch.
# Re-exported under the original private names because `_NON_CONTENDER_WINNER_RE`
# is also read by `_golf_winner_renorm_factor` below and imported by
# `tests/test_golf_tournament_render.py`.
_SETTLED_RESOLVE_MIN = SETTLED_RESOLVE_MIN
_NON_CONTENDER_WINNER_RE = NON_CONTENDER_WINNER_RE


def _golf_winner_renorm_factor(
    market_name: str,
    n_outcomes: int,
    prob_sum: float,
    mutually_exclusive: bool | None = None,
) -> float | None:
    """Renormalization factor for a golf winner market, or None to skip it (#926).

    #11995: an explicitly exclusive winner field supplies RAW inputs (factor
    1); `_build_tournament_entry` normalizes its final complete blend. The
    legacy bands below retain admission for the other fields.

    Kalshi tournament-WINNER markets are independent per-golfer binaries that sum
    well over 100% (gotcha #23). They represent a real field, so we renormalize
    them to sum 1.0 (factor = 1/sum) instead of dropping them at the >1.5
    participation-market skip — but ONLY when there's a positive winner signal,
    ≥4 candidates, and it isn't a participation/threshold/prop market. Markets
    summing <=1.5 are returned with factor 1.0 (used as-is, unchanged — keeps the
    existing majors like the 1.483-sum U.S. Open winner identical).

    THE CONTRACT, STATED HONESTLY (UX-P070). A previous version of this docstring
    claimed "genuine participation markets (make-cut, top-N, round-leader, scores)
    return None". **That is only true above the 1.5 threshold.** The `prob_sum <= 1.5`
    early return fires FIRST and is name-blind, so a one-outcome "Second Round Leader"
    summing 0.5 returns 1.0 — verified by direct call. This function is a
    RENORMALIZATION rule, not an exclusion rule; excluding placement markets is the
    caller's job, via `_NON_WINNER_MARKET_RE`. The docstring mattered: it read as a
    second line of defence that does not exist, so the ordinal gap in that regex had
    nothing behind it.

    🔴 #4402 — SCALING TO 1.0 ASSUMES EXACTLY ONE WINNER, AND THE NAME DOES NOT SAY.
    "Golfers to win a PGA Tour Major in 2027" reads as a winner field to
    `_WINNER_MARKET_RE` and is not one: a season holds FOUR majors, so four golfers
    win. Its 112 outcomes summed 9.346 and this function returned 1/9.346, which put
    **Scottie Scheffler on the Discover golf hero at 6% while Kalshi priced him at
    56.5%** — a ~9x understatement on page one, measured 2026-09-09. Its sibling
    "…before 2030" is worse: sum 31.48, factor 1/31.48.

    So the caller now passes `futures_markets.mutually_exclusive`, which the database
    has held all along and this rule never read, and an explicitly NON-exclusive field
    is refused rather than scaled. Refused, not rescaled: no factor makes a
    four-winner market sum to 1.0 honestly, and returning None is what this function
    already does with every other oversumming market it cannot vouch for.

    UNKNOWN IS NOT NO. The default is `None`, which keeps the pre-#4402 path exactly,
    because absence of the flag is not evidence of non-exclusivity and the cost of
    over-refusing is a card that vanishes. Measured on the live population the day
    this shipped: 75 open golf markets, 44 `false` / 31 `true` / **0 null**, and of
    the 16 winner-matching fields with ≥4 priced outcomes, every genuine
    single-tournament field (Amgen Irish Open, the four majors, the datagolf winners)
    is `true` AND sums 1.00-1.15 — under the 1.5 early return, so untouched by this
    gate either way. The only rows it moves are the two season-scope Kalshi markets.
    """
    if mutually_exclusive is True and n_outcomes >= 2 and (
        _WINNER_MARKET_RE.search(market_name) and not _NON_WINNER_MARKET_RE.search(market_name)
    ):
        # #11995: blend raw eligible inputs, then normalize the final full field.
        return 1.0
    if prob_sum <= 1.5:
        return 1.0
    if mutually_exclusive is False:
        return None
    is_winner_field = (
        n_outcomes >= 4
        and bool(_WINNER_MARKET_RE.search(market_name))
        and not _NON_WINNER_MARKET_RE.search(market_name)
    )
    if is_winner_field and prob_sum > 0:
        return 1.0 / prob_sum
    return None


# Women's / LPGA detection — THE ONE GENDER DISCRIMINATOR (UX-P126 / F4).
#
# There used to be two. The fold key at `get_golf` used this regex; the completed-
# tournament path used an inline `women|lpga|chevron|amundi`. They disagreed in both
# directions: the inline one knew the two sponsor-named LPGA majors (Chevron, Amundi
# Evian) that this one did not, and this one knew "ladies" and the possessive
# boundary that the inline one did not. A Chevron Championship market therefore
# folded onto a MEN'S key here while being labelled `is_womens: true` there — the
# same market, two answers, on two surfaces. A discriminator that two callers
# implement twice is not a discriminator.
_WOMENS_RE = re.compile(r"\b(?:lpga|women'?s?|ladies|chevron|amundi)\b", re.I)

# ============================================================================
# Tour classification — classify each tournament by tour
# ============================================================================

_TOUR_CLASSIFICATION_PATTERNS = [
    (re.compile(r"\b(?:dp\s+world|european\s+tour|rolex\s+series)\b", re.I), "dp_world"),
    (re.compile(r"\b(?:lpga|women'?s?\s+(?:open|championship|tour))\b", re.I), "lpga"),
    (re.compile(r"\bliv\s+golf\b", re.I), "liv"),
    (re.compile(r"\b(?:korn\s+ferry|nationwide)\b", re.I), "korn_ferry"),
    (re.compile(r"\b(?:sunshine\s+tour)\b", re.I), "sunshine"),
    (re.compile(r"\b(?:asian\s+tour)\b", re.I), "asian"),
    (re.compile(r"\btgl\b|tomorrow'?s?\s+golf", re.I), "tgl"),
]

# UX-P185. A last-resort NAME recognizer for the PGA Tour, applied only where every
# authoritative signal has already declined. It exists so that inverting the default
# below (unknown tour -> None, not "pga") cannot strip a badge from a market that
# says PGA Tour in its own title, e.g. the `KXGOLFMAJOR` series
# ("Golfers to win a PGA Tour Major in 2027"), which carries no tour-bearing ticker.
# It is deliberately NOT in the list above: the list runs ahead of the DataGolf and
# ticker evidence, and a bare `pga` must never outrank either.
_PGA_NAME_FALLBACK_RE = re.compile(r"\bpga\b", re.I)

# UX-P185. Kalshi names the tour in the SERIES segment of its ticker — the text before
# the first "-" — and it is the only tour signal a Kalshi-only tournament carries.
# Matched as an ANCHORED prefix on that segment alone.
#
# ⚠️ A substring test over the whole external_id is lethal here, measured against
# production 2026-08-30: `KXECULPGAME` (Ecuadorian league football, 210 markets)
# contains "LPGA", and every `...CUPGAME` series — `KXEFLCUPGAME`, `KXFACUPGAME`,
# `KXCONCACAFCCUPGAME`, 15 more — contains "PGA", as does `KXEFLCHAMPIONSHIPGAME`.
#
# ⚠️ `KXLIV` is DELIBERATELY ABSENT. It would be the obvious fourth entry and it is a
# false friend: `KXLIVENATIONUS` ("Courts consider Live Nation a monopoly?") shares the
# prefix. LIV Golf needs no ticker rule — every LIV event names itself in the market
# title and `\bliv\s+golf\b` above already claims it.
#
# Every prefix below was swept over the full production table before being added; each
# resolves only to golf: KXDPWORLDTOUR 63 markets / 5 series, KXLPGA 52 / 4,
# KXKFTOUR 15 / 1.
_KALSHI_SERIES_TOUR_PREFIXES = [
    ("KXDPWORLDTOUR", "dp_world"),
    ("KXLPGA", "lpga"),
    ("KXKFTOUR", "korn_ferry"),
    ("KXPGA", "pga"),
]


def _kalshi_series_tour(kalshi_external_ids: list[str] | None) -> str | None:
    """Read the tour out of a Kalshi series ticker, or None if none of them says.

    Callers pass ids they have already scoped to `source == "kalshi"`; the `KX`
    guard here is a second belt, not the scoping.
    """
    for external_id in kalshi_external_ids or []:
        if not external_id or not external_id.startswith("KX"):
            continue
        series = external_id.split("-", 1)[0]
        for prefix, tour in _KALSHI_SERIES_TOUR_PREFIXES:
            if series.startswith(prefix):
                return tour
    return None

TOUR_DISPLAY_NAMES = {
    "pga": "PGA Tour",
    "dp_world": "DP World Tour",
    "lpga": "LPGA Tour",
    "liv": "LIV Golf",
    "korn_ferry": "Korn Ferry Tour",
    "sunshine": "Sunshine Tour",
    "asian": "Asian Tour",
    "tgl": "TGL",
    "major": "Major",
}


# DataGolf tour codes → our tour keys
_DG_TOUR_TO_KEY = {
    "pga": "pga",
    "euro": "dp_world",
    "dp_world": "dp_world",
    "kft": "korn_ferry",
    "korn_ferry": "korn_ferry",
    "opp": "pga",         # opposite-field PGA Tour events (same week as majors)
    "alt": "dp_world",    # alternate/co-sanctioned events
    "asian": "asian",
    "asian_tour": "asian",
    "liv": "liv",
    "lpga": "lpga",
}


def _datagolf_tour_to_key(tour: str | None) -> str | None:
    """Map a DataGolf tour code or label to our public tour key."""
    if not tour:
        return None
    normalized = re.sub(r"[^a-z0-9]+", "_", tour.lower()).strip("_")
    return _DG_TOUR_TO_KEY.get(normalized)


def _classify_tour(
    market_name: str,
    tournament_key: str,
    is_major: bool,
    is_womens: bool,
    market_external_ids: list[str] | None = None,
    market_metadata_tours: list[str] | None = None,
    kalshi_external_ids: list[str] | None = None,
) -> str | None:
    """Classify a tournament into a tour. Returns a tour key, or None if unknown.

    UX-P185 — this used to default to `"pga"`, which is why a DP World Tour event
    with no DataGolf coverage (the Omega European Masters, ticker
    `KXDPWORLDTOUR-OMEM26`) was badged **PGA Tour** and filed under the PGA Tour
    heading, one section away from the Husqvarna British Masters — the other DP
    World Tour event of the same week, which DataGolf did cover.

    The two additions below sit strictly INSIDE what used to be `return "pga"`, so
    no tournament that resolves to a non-PGA tour today can change: only a
    tournament that reaches the old blind default can, and it changes to its true
    tour, to `pga` on its own say-so, or to None. None degrades honestly — the card
    reads `⛳ Golf` rather than naming a tour we cannot evidence.
    """
    if is_major:
        return "major"
    if is_womens:
        return "lpga"
    for pattern, tour in _TOUR_CLASSIFICATION_PATTERNS:
        if pattern.search(market_name):
            return tour
    # Prefer DataGolf's explicit tournament tour metadata when present.
    # Some events have generic names (e.g. Hainan Open) and otherwise fall
    # through to the PGA default.
    if market_metadata_tours:
        for tour in market_metadata_tours:
            mapped = _datagolf_tour_to_key(tour)
            if mapped:
                return mapped
    # Check DataGolf external_id for authoritative tour classification
    # e.g., "datagolf:euro:123:win" → "dp_world"
    if market_external_ids:
        for eid in market_external_ids:
            if eid and eid.startswith("datagolf:"):
                parts = eid.split(":")
                if len(parts) >= 2:
                    mapped = _datagolf_tour_to_key(parts[1])
                    if mapped:
                        return mapped
    # Kalshi's own series ticker is authoritative for a Kalshi-only tournament,
    # and for most weeks of the DP World Tour it is the ONLY tour signal there is.
    ticker_tour = _kalshi_series_tour(kalshi_external_ids)
    if ticker_tour:
        return ticker_tour
    # Last resort before giving up: the title says PGA itself.
    if _PGA_NAME_FALLBACK_RE.search(market_name):
        return "pga"
    # Unknown. Say so — do not guess PGA Tour on a tournament's behalf.
    return None

# ============================================================================
# Tour event extraction — sub-group "other" into named tour events
# ============================================================================

# Known PGA Tour event name patterns to extract from market names.
# These appear in Kalshi/Polymarket market names like:
#   "Cognizant Classic in The Palm Beaches Winner?"
#   "PGA Tour: Genesis Invitational Top 5"
_TOUR_EVENT_RE = re.compile(
    r"(?:PGA\s+Tour:\s*)?"  # Optional "PGA Tour:" prefix (Polymarket)
    r"((?:"
    # Named tournaments — add new ones as they appear
    r"Cognizant\s+Classic(?:\s+in\s+The\s+Palm\s+Beaches)?"
    r"|Genesis\s+Invitational"
    r"|Arnold\s+Palmer\s+Invitational"
    r"|Honda\s+Classic"
    r"|Valspar\s+Championship"
    r"|WGC[- ].*?(?=\s+(?:Winner|Top|End|Round|Make|Playoff))"
    r"|(?:Investec\s+)?South\s+African\s+Open(?:\s+Championship)?"
    r"|Joburg\s+Open"
    r"|Kenya\s+Open"
    r"|Honda\s+LPGA\s+Thailand"
    r"|HSBC\s+Women'?s?\s+World\s+Championship"
    r"|(?:DP\s+World\s+Tour|European\s+Tour|Sunshine\s+Tour|Asian\s+Tour)[:\s]+\w[\w\s]*?(?=\s+(?:Winner|Top|End|Round))"
    r"))",
    re.I,
)

# Display names for dynamically-extracted tour events.
# Keys are the normalized form (lowered, non-alpha replaced with underscores).
_TOUR_EVENT_DISPLAY_NAMES = {
    "cognizant_classic_in_the_palm_beaches": "Cognizant Classic",
    "cognizant_classic": "Cognizant Classic",
    "investec_south_african_open_championship": "South African Open",
    "investec_south_african_open": "South African Open",
    "south_african_open_championship": "South African Open",
    "south_african_open": "South African Open",
    "honda_lpga_thailand": "Honda LPGA Thailand",
    "hsbc_women_s_world_championship": "HSBC Women's World Championship",
    "hsbc_womens_world_championship": "HSBC Women's World Championship",
}


def _extract_tour_event(market_name: str) -> str | None:
    """Extract a tour event name from a market name, or None if not a tour event."""
    m = _TOUR_EVENT_RE.search(market_name)
    if m:
        name = m.group(1).strip()
        # Clean up trailing "in The Palm Beaches" etc. for display key
        return name
    return None


# ============================================================================
# DataGolf PGA schedule cache
# ============================================================================

_golf_schedule_cache: dict = {"data": None, "ts": 0}
_GOLF_SCHEDULE_TTL = 3600  # 1 hour


# UX-P127: the schedule is the only authority `_normalize_tournament` has for folding
# two spellings of one event together (Priority 2), so an event on a tour we never
# load cannot be folded at all. Loading `pga` alone is what split the British Masters
# across two cards and what let key `liv` swallow LIV Golf Indianapolis and New York.
# Order matters: on a key collision the earlier tour wins, so PGA stays canonical.
_SCHEDULE_TOURS = ("pga", "euro", "liv")


def _display_venue(course: str | None) -> str:
    """#9341: DataGolf lists a multi-course venue joined by a bare ';'
    ("Old Course St. Andrews;Carnoustie;Kingsbarns Golf Links"), and every card
    printed it verbatim. Split, drop repeats (compared without a trailing
    "(Par NN)": "Royal Johannesburg East Course (Par 70)" is the same course, while
    Torrey Pines' "(South Course)" and "(North Course)" are two), and join with ', '."""
    seen: set[str] = set()
    parts: list[str] = []
    for raw in (course or "").split(";"):
        part = raw.strip()
        if not part:
            continue
        key = re.sub(r"\s*\(par\s*\d+\)\s*$", "", part, flags=re.I).casefold()
        if key in seen:
            continue
        seen.add(key)
        parts.append(part)
    return ", ".join(parts)


def _schedule_key(event_name: str) -> str:
    """The schedule's stable key for a tournament name.

    Sponsor suffixes are stripped so "Arnold Palmer Invitational Presented By
    Mastercard" -> "arnold_palmer_invitational", which keeps keys matching
    _SIGNATURE_EVENTS entries.
    """
    clean_name = _SPONSOR_SUFFIX_RE.sub("", event_name)
    return re.sub(r"[^a-z0-9]+", "_", clean_name.lower()).strip("_")


async def _get_golf_schedule() -> list[dict]:
    """The DataGolf schedule, with ESPN's word on which tournaments are in play.

    #7450: DataGolf's `get-schedule` status never says a tournament is being
    played. On 2026-09-25, day two of both, the Presidents Cup and the FedEx Open de
    France read `upcoming` (all 94 PGA entries on 2026-09-20 read `completed` or
    `upcoming`, and `in-progress` appeared zero times). `_golf_status` and the
    phone's Golf hero both key on that status, so a tournament being played was
    drawn as one that hadn't started. ESPN's scoreboard says `in` for both. That is
    evidence of play, not the calendar, so it is the signal used here.
    """
    schedule = await _get_datagolf_schedule()
    if not schedule:
        return schedule
    try:
        espn_by_tour = await _get_espn_golf_scoreboards()
    except Exception as e:  # noqa: BLE001 — the overlay must never cost the schedule
        logger.warning("ESPN golf scoreboard overlay failed: %s", e)
        return schedule
    return _overlay_espn_champion(
        _overlay_espn_in_progress(schedule, espn_by_tour), espn_by_tour,
    )


# ESPN league slug -> the schedule's `tour`. ESPN's DP World board is `eur`.
_ESPN_GOLF_LEAGUE_TO_TOUR = {"pga": "pga", "eur": "euro", "liv": "liv"}

# Its own cache, much shorter than the schedule's hour. A status is only true
# while play lasts: on the hour-long cache it would still say `in-progress` for up
# to an hour after the last putt, and turn on up to an hour after the first tee
# shot.
_espn_golf_cache: dict = {"data": None, "ts": 0}
_ESPN_GOLF_TTL = 300


async def _get_espn_golf_scoreboards() -> dict[str, list[dict]]:
    """ESPN's golf boards keyed by schedule tour (5-minute cache).

    A tour ESPN did not answer is absent from the result, and absence overlays
    nothing, so a dark ESPN leaves DataGolf's status exactly as it was. An empty
    result is cached too, so a dark ESPN isn't retried on every request.
    """
    import asyncio

    now_ts = time.time()
    if _espn_golf_cache["data"] is not None and (now_ts - _espn_golf_cache["ts"]) < _ESPN_GOLF_TTL:
        return _espn_golf_cache["data"]

    from app.services.espn_api import ESPNAPIService

    service = ESPNAPIService(timeout=3.0, rate_limit_delay=0.0)
    by_tour: dict[str, list[dict]] = {}
    try:
        leagues = list(_ESPN_GOLF_LEAGUE_TO_TOUR)
        boards = await asyncio.gather(
            *(service.get_golf_scoreboard(league) for league in leagues),
            return_exceptions=True,
        )
        for league, board in zip(leagues, boards):
            if isinstance(board, list):
                by_tour[_ESPN_GOLF_LEAGUE_TO_TOUR[league]] = board
    finally:
        await service.close()
    _espn_golf_cache["data"] = by_tour
    _espn_golf_cache["ts"] = now_ts
    return by_tour


def _espn_event_inside_schedule_dates(espn_event: dict, entry: dict) -> bool:
    """True when ESPN's start date falls inside the schedule entry's own dates.

    One day of slack each side for time zones (ESPN stamps the Presidents Cup
    `2026-09-24T04:00Z`, DataGolf `2026-09-24`). An entry or event missing a date
    is refused: a name alone does not make two tournaments the same one.
    """
    try:
        espn_start = date.fromisoformat(str(espn_event.get("start") or "")[:10])
        start = date.fromisoformat(str(entry.get("start_date") or "")[:10])
        end = date.fromisoformat(str(entry.get("end_date") or "")[:10])
    except ValueError:
        return False
    return start - timedelta(days=1) <= espn_start <= end + timedelta(days=1)


def _overlay_espn_in_progress(
    schedule: list[dict], espn_by_tour: dict[str, list[dict]],
) -> list[dict]:
    """Mark `in-progress` the schedule entries ESPN reports as being played.

    It takes three things to agree: the same tour, the same schedule key, and
    ESPN's start date inside the entry's dates. ESPN's state is `in`, which also
    covers a weather suspension (still being played). Only `in` counts: an
    `upcoming` entry never becomes `completed` from here, and a `completed` entry
    is left alone. `in-progress` is DataGolf's own spelling, which
    `_golf_status` reads as live and the phone's Golf hero keys on.

    Returns a new list and never mutates an entry, because the entries belong to
    the hour-long schedule cache and this status lasts only as long as play does.
    """
    out: list[dict] = []
    for entry in schedule:
        status = (entry.get("status") or "").lower().replace("-", "_")
        if status not in ("completed", "in_progress"):
            for event in espn_by_tour.get(entry.get("tour")) or []:
                if (
                    event.get("state") == "in"
                    and _schedule_key(event.get("name") or "") == entry.get("key")
                    and _espn_event_inside_schedule_dates(event, entry)
                ):
                    entry = {**entry, "status": "in-progress"}
                    break
        out.append(entry)
    return out


def _overlay_espn_champion(
    schedule: list[dict], espn_by_tour: dict[str, list[dict]],
) -> list[dict]:
    """Carry ESPN's champion onto the schedule entry of a tournament it calls final.

    #9212: a finished tournament had no finished state anywhere in the golf
    payload. DataGolf's schedule still read `upcoming` for the FedEx Open de
    France at 23:4xZ on its final day (#7450: that status never moves), and the
    only other evidence of an ending was a price — Polymarket's winner at 1.0,
    which the /sports card printed as "100.0% · Leader" under a pulsing LIVE.
    The venues' own grades came too late or too early to use: Kalshi's winner
    rows went `resolved` at 14:15Z with no winner (#2644's close-time class),
    Polymarket graded Fitzpatrick at 23:38Z, two hours after ESPN's final, and
    our DataGolf winner market was graded off the round-3 leaderboard at 02:15Z,
    before the final round was played. ESPN's `STATUS_FINAL` is the authority.

    Matched exactly as `_overlay_espn_in_progress` matches (tour, schedule key,
    ESPN's start inside the entry's dates), and it writes ``champion`` ONLY. It
    deliberately leaves ``status`` alone: `completed` is what
    `_filter_stale_tournaments` drops, and dropping the card is the opposite of
    what a reader needs the evening a tournament ends — its result.

    Returns a new list and never mutates an entry (the hour-long schedule cache).
    """
    out: list[dict] = []
    for entry in schedule:
        for event in espn_by_tour.get(entry.get("tour")) or []:
            champion = event.get("champion")
            if (
                champion
                and event.get("status") == "STATUS_FINAL"
                and _schedule_key(event.get("name") or "") == entry.get("key")
                and _espn_event_inside_schedule_dates(event, entry)
            ):
                entry = {**entry, "champion": champion}
                break
        out.append(entry)
    return out


def _name_champion_as_the_card_does(t: dict) -> None:
    """Spell ``champion`` the way this card spells that golfer (#9212).

    ESPN says "Matt Fitzpatrick"; the card's field row says "Matthew Fitzpatrick"
    (`_match_key` folds the alias). A client matching the champion to a row by
    name needs the card's spelling. No row matches (a team side ESPN abbreviates,
    a golfer the card does not list) ⇒ ESPN's own name stands.
    """
    champion = t.get("champion")
    if not champion:
        return
    key = _match_key(champion)
    field = t.get("_all_golfers") or t.get("golfers") or []
    same_base = [g["name"] for g in field if g.get("name") and _match_key(g["name"]) == key]
    if len(same_base) > 1:
        # Two players share this base name. The champion is the row whose
        # Jr./III matches ESPN's; if that does not pick exactly one row, nobody
        # is marked (two rows spelled alike cannot be told apart by a name).
        from app.utils.golf_live_leaderboard import _base_player_key

        def _suffix(name: str) -> str:
            canon = _canonical_player_key(name)
            return canon[len(_base_player_key(name)):].strip()

        same_base = [n for n in same_base if _suffix(n) == _suffix(champion)]
        if len(same_base) != 1:
            same_base = []
    matched = same_base[0] if same_base else None
    if matched:
        t["champion"] = matched
    for g in field:
        g["source_mark"] = golfer_result_mark(g.get("name"), matched)
    for overflow in t.get("overflow_outcomes", []):
        overflow["source_mark"] = golfer_result_mark(overflow.get("name"), matched)


async def _get_datagolf_schedule() -> list[dict]:
    """Fetch the PGA, DP World and LIV schedules from DataGolf (1-hour cache).

    Returns a list of tournament dicts with name, start/end dates, venue, status and
    the tour that supplied them. Tours are fetched independently: one tour failing
    degrades that tour's events only, and returns whatever the others gave. An empty
    list means every tour failed.
    """
    now_ts = time.time()
    if _golf_schedule_cache["data"] is not None and (now_ts - _golf_schedule_cache["ts"]) < _GOLF_SCHEDULE_TTL:
        return _golf_schedule_cache["data"]

    from app.services.datagolf_api import DataGolfAPIService

    service = DataGolfAPIService()
    result: list[dict] = []
    seen_keys: set[str] = set()
    per_tour: list[str] = []
    try:
        for tour in _SCHEDULE_TOURS:
            try:
                tournaments = await service.get_schedule(tour=tour)
            except Exception as e:
                # Isolated per tour on purpose. Before UX-P127 a single failure
                # returned [] for the whole route, so every tournament lost its dates.
                logger.warning("DataGolf %s schedule unavailable: %s", tour, e)
                continue

            added = 0
            for t in tournaments:
                if not t.event_name:
                    continue

                key = _schedule_key(t.event_name)
                if not key or key in seen_keys:
                    continue
                seen_keys.add(key)

                result.append({
                    "name": t.event_name,
                    "key": key,
                    "start_date": f"{t.start_date}T00:00:00+00:00" if t.start_date else None,
                    "end_date": f"{t.end_date}T00:00:00+00:00" if t.end_date else None,
                    "venue": _display_venue(t.course),
                    "location": t.location or "",
                    "status": t.status or "",
                    "round": str(t.current_round) if t.current_round else "",
                    "tour": tour,
                })
                added += 1
            per_tour.append(f"{tour}={added}")

        _golf_schedule_cache["data"] = result
        _golf_schedule_cache["ts"] = now_ts
        logger.info(
            "DataGolf schedule: loaded %d tournaments (%s)",
            len(result),
            ", ".join(per_tour) or "no tours available",
        )
        return result

    except Exception as e:
        logger.warning("Failed to fetch golf schedule from DataGolf: %s", e)
        return []
    finally:
        await service.close()


_strip_diacritics = _strip_diacritics_canonical


# Stopwords to strip when matching tournament names
_TOURN_STOPWORDS = {"the", "a", "at", "in", "of", "presented", "by", "pga", "tour"}


def _match_market_to_schedule(market_name: str, schedule: list[dict]) -> str | None:
    """Fuzzy-match a futures market name against DataGolf tournament names.

    Returns the DataGolf schedule key if matched, None otherwise.
    """
    if not schedule:
        return None

    # Clean market name: strip "PGA Tour:" prefix and common suffixes
    clean_market = re.sub(r"^PGA\s+Tour:\s*", "", market_name, flags=re.I)
    clean_market = re.sub(r"\s+(Winner|Top\s+\d+|End\s+of|Round\s+\d+|Make\s+Cut|Made\s+Cut)\b.*", "", clean_market, flags=re.I)
    clean_market = re.sub(r"\s*\?\s*$", "", clean_market)

    market_words = {w.lower() for w in re.findall(r"[a-z]{3,}", clean_market, re.I)} - _TOURN_STOPWORDS

    if len(market_words) < 2:
        return None

    best_match = None
    best_overlap = 0

    for entry in schedule:
        event_name = entry.get("name", "")
        # Strip "presented by X", "at X" suffixes for matching
        clean_event = re.sub(r"\s+(?:presented\s+by|at)\s+.*$", "", event_name, flags=re.I)
        event_words = {w.lower() for w in re.findall(r"[a-z]{3,}", clean_event, re.I)} - _TOURN_STOPWORDS

        if len(event_words) < 2:
            continue

        overlap = len(market_words & event_words)
        if overlap >= 2 and overlap > best_overlap:
            best_overlap = overlap
            best_match = entry.get("key")

    return best_match


def _normalize_golfer_name(name: str) -> str:
    """Normalize a golfer name for display.

    Handles DataGolf 'Last, First' format, Polymarket quoted names,
    and common prefix/suffix noise from prediction market outcomes.
    """
    name = name.strip()
    name = re.sub(r"^(Yes|No)\s*[-:]\s*", "", name, flags=re.I)
    # Strip wrapping quotes (Polymarket NegRisk format)
    name = re.sub(r'^"(.*)"$', r"\1", name)
    # Strip suffixes BEFORE comma reversal so "Love III, Davis" →
    # "Love, Davis" → "Davis Love" (not "Davis Love III, Love" order bug).
    name = re.sub(r"\s+(?:Jr|Sr|III|II|IV)\.?(?=\s*,|\s*$)", "", name, flags=re.I)
    # Convert "Last, First" to "First Last" (DataGolf format)
    # Unicode \w handles accented capitals (Højgaard, Müller, Skarsgård)
    # The first-name group uses [\w.'"-] to handle initials like "J.J." and
    # hyphenated names.
    comma_match = re.match(r"^(\w[\w'-]+),\s+([\w.]['.\w-]+.*)$", name, flags=re.UNICODE)
    if comma_match:
        name = f"{comma_match.group(2)} {comma_match.group(1)}"
    return name


# Common first-name aliases for golfer dedup across sources.
# Maps short/informal name → canonical form used in match keys.
_NAME_ALIASES: dict[str, str] = {
    "matt": "matthew",
    "mike": "michael",
    "alex": "alexander",
    "dan": "daniel",
    "bob": "robert",
    "rob": "robert",
    "will": "william",
    "bill": "william",
    "billy": "william",
    "chris": "christopher",
    "dave": "david",
    "tony": "anthony",
    "tom": "thomas",
    "tommy": "thomas",
    "rick": "richard",
    "dick": "richard",
    "nick": "nicholas",
    "ben": "benjamin",
    "sam": "samuel",
    "joe": "joseph",
    "jim": "james",
    "jimmy": "james",
    "jake": "jacob",
    "ed": "edward",
    "pat": "patrick",
    "steve": "steven",
    "charlie": "charles",
    "max": "maximilian",
    "cam": "cameron",
    # "si" omitted — conflicts with Korean names (Si Woo Kim)
    "sepp": "josef",
}


# #9752: one golfer, two names across venues — a legal name and the name she
# plays under, which no first-name alias rule can derive. Keyed and valued in
# `_match_key` form (after the given-name join).
_GOLFER_FULL_NAME_ALIASES: dict[str, str] = {
    "atthaya thitikul": "jeeno thitikul",
}


def _merge_abbreviated_golfers(golfer_data: dict[str, dict]) -> dict[str, dict]:
    """Merge abbreviated-name entries into full-name entries.

    Sportsbooks often abbreviate golfer names to "F. Lastname" while DataGolf
    and prediction markets use full names. This creates separate entries with
    different match keys (e.g., "c smith" vs "cameron smith").

    Algorithm:
    1. Group entries by last name (final token in match key)
    2. Identify abbreviated entries (1-char first part like "c") and
       initial entries (2-char first part like "ct", "jj")
    3. For each, find longer entries where the first letter matches
    4. If exactly ONE match → merge (unambiguous)
    5. If multiple matches → skip (ambiguous; DataGolf filter handles it)

    Handles three merge types:
    - "c smith" (1 char) → "cameron smith" (full name)
    - "j spaun" (1 char) → "jj spaun" (2-char initials)
    - "c pan" (1 char) → "ct pan" (2-char initials)

    Also handles _NAME_ALIASES reversals: "t finau" merges into
    "anthony finau" because "tony" (starts with 't') aliases to "anthony".

    A `long["probabilities"].extend(short["probabilities"])` line used to sit in
    the merge body. No golfer entry has ever carried a `probabilities` key —
    `_aggregate_golfer_outcome` is the only thing that builds one, and it sets
    `name` / `sources` / `movement_24h` / `movement_is_dated` /
    `dated_deltas` / `undated_change` / `opening_probability` — and nothing
    reads one, so that line
    could only ever raise `KeyError`. Its caller `_build_tournament_entry` is
    unguarded, so the whole golf base rebuild died with it, taking every golf
    card on Discover and the `/golf` page with it. It has never fired in
    production (golf serves normally, so `to_merge` is empty on today's field),
    which is exactly why it survived: the crash lives on the merge path, and the
    merge path is the rare one. Removing dead code that can only crash is
    strictly safer than the status quo — there is no behaviour to preserve,
    because the alternative to the removed line is an exception.
    """
    from collections import defaultdict

    # Build reverse alias map: expanded_name → set of first chars that alias to it
    # e.g., "anthony" → {"t"} (from tony→anthony), "thomas" → {"t"} (from tommy)
    _alias_first_chars: dict[str, set[str]] = {}
    for short, long in _NAME_ALIASES.items():
        _alias_first_chars.setdefault(long, set()).add(short[0])
    # Also add the canonical name's own first char
    for long_name in set(_NAME_ALIASES.values()):
        _alias_first_chars.setdefault(long_name, set()).add(long_name[0])

    def _first_chars_match(abbrev_first: str, candidate_first: str) -> bool:
        """Check if abbreviated first char(s) could match a candidate's first token."""
        # Direct first-letter match
        if candidate_first[0] == abbrev_first[0]:
            return True
        # Check alias reversals: does any alias starting with abbrev_first[0]
        # expand to candidate_first?
        possible_chars = _alias_first_chars.get(candidate_first, set())
        return abbrev_first[0] in possible_chars

    # Group by last name
    by_last: dict[str, list[str]] = defaultdict(list)
    for key in golfer_data:
        parts = key.split()
        if parts:
            by_last[parts[-1]].append(key)

    to_merge: dict[str, str] = {}  # abbreviated_key → full_key

    for last_name, keys in by_last.items():
        if len(keys) < 2:
            continue

        for key in keys:
            if "::dg:" in key:
                continue
            parts = key.split()
            first = " ".join(parts[:-1])

            # Is this an abbreviated entry? (1-char first part, all alpha)
            if not first or len(first) != 1 or not first.isalpha():
                continue

            # Find ALL longer entries where first letter could match
            candidates = [
                k for k in keys
                if k != key
                and "::dg:" not in k
                and len(k.split()[0]) > 1
                and _first_chars_match(first, k.split()[0])
                and not (
                    golfer_data[key].get("dg_id") is not None
                    and golfer_data[k].get("dg_id") is not None
                    and golfer_data[key]["dg_id"] != golfer_data[k]["dg_id"]
                )
            ]

            if len(candidates) == 1:
                to_merge[key] = candidates[0]

    if not to_merge:
        return golfer_data

    # Execute merges: fold abbreviated data into full-name entries
    for short_key, long_key in to_merge.items():
        if short_key not in golfer_data or long_key not in golfer_data:
            continue

        short = golfer_data[short_key]
        long = golfer_data[long_key]

        # Merge sources and probabilities
        long["sources"].update(short["sources"])
        comparison_members = long.setdefault("comparison_members", {})
        for label in short["sources"]:
            member = short.get("comparison_members", {}).get(label)
            if member is None:
                comparison_members.pop(label, None)
            else:
                comparison_members[label] = member
        if short.get("is_winner") is True:
            long["is_winner"] = True
            if long.get("resolution_source") in (None, "ungradeable_result"):
                long["resolution_source"] = short.get("resolution_source")

        # #3013 — the per-source moves merge exactly as `sources` just did (the
        # short entry's source wins, and brings its own dated delta or none),
        # and the move is recomputed from them, so the merged golfer states the
        # move of the merged blend. The provenance travels WITH the value
        # (#7179): it is recomputed from the same per-source inputs as the
        # number, never copied from one side.
        long_dated = long.setdefault("dated_deltas", {})
        short_dated = short.get("dated_deltas") or {}
        for label in short["sources"]:
            if label in short_dated:
                long_dated[label] = short_dated[label]
            else:
                long_dated.pop(label, None)
        if long.get("undated_change") is None:
            long["undated_change"] = short.get("undated_change")
        _set_blend_movement(long)
        if short["opening_probability"] is not None and long["opening_probability"] is None:
            long["opening_probability"] = short["opening_probability"]

        del golfer_data[short_key]
        logger.info("Golf dedup: merged '%s' into '%s'", short_key, long_key)

    return golfer_data


# Every round of a concluded tournament is over, including rounds whose own
# leader market never graded and rounds that were never played. Deliberately a
# sentinel rather than 4: the round number is parsed out of a free-text market
# name (`Round\s+(\d+)`), so it is upstream text, not a bounded enum, and a
# ceiling of 4 would quietly let a "Round 5" playoff market render live on a
# finished tournament. Terminal means terminal.
_TERMINAL_ROUND_CEILING = sys.maxsize


def _completed_round_ceiling(
    round_markets: list[tuple[str, int | None, bool]],
    tournament_settled: bool = False,
) -> int:
    """Last completed round, inferred from round-market signals (The Open 2026 p0).

    Each tuple is (kind, round_number, has_graded_winner). A round is complete
    when its LEADER market is graded (`is_winner` set on the actual leader) —
    Kalshi leaves the market status='open' (gotcha #33), so is_winner, not
    status, is the round-complete signal. Top-N projection markets never grade
    themselves, so they are settled purely by inference: every round <= this
    ceiling is over. A graded Top-N market does NOT count (only leaders mark a
    round done). Returns 0 when no round has concluded (nothing settles).

    `tournament_settled` is the TERMINAL CASE, and it is the whole of #1803.

    The inference above is **self-referential**: only round N's own leader can
    mark round N over. The Masters carries no Round 4 Leader market at all, so
    its ceiling pinned at 2 permanently and "Round 3 Leader" rendered a live
    ladder (McIlroy 80%, Young 11%) under a SETTLED banner four months after the
    tournament ended. Nothing in the inference could ever have raised it — the
    signal that would settle round 3 is precisely the signal that does not exist.

    So the terminal case does NOT come from widening the inference; widening the
    inference is how this bug got here. It comes from the tournament's
    **assigned** status, which is authoritative and was simply never consulted —
    ruling 031's assigned-beats-inferred applied to STATE rather than identity.

    UX-P069: this is the same shape as `app.utils.settledness
    .settled_under_assigned_state`, which the other five adapters now call, but over
    an `int` ceiling rather than a `bool` — so it keeps its own `max()` instead of
    being contorted into a shared boolean signature. Read that module for the
    reasoning; the monotonicity argument below is identical.

    Combined with `max()`, never a replacement, and that is load-bearing: the
    terminal case can only ever RAISE the ceiling, so consulting it makes a round
    look MORE settled and never less. A tournament genuinely in play is
    unreachable by this argument — `tournament_settled` is False there and the
    value is bit-for-bit the inference it has always been. Suppressing a round
    that is actually live is the direction that costs a reader real information,
    and monotonicity is what makes that direction structurally impossible rather
    than merely unintended.
    """
    completed = [
        rnd
        for (kind, rnd, has_winner) in round_markets
        if kind == "leader" and has_winner and isinstance(rnd, int)
    ]
    inferred = max(completed) if completed else 0
    return max(inferred, _TERMINAL_ROUND_CEILING if tournament_settled else 0)


def _round_scoped_market_complete(name: str | None, max_completed_round: int) -> bool:
    """True when a round-scoped RELATED market belongs to a round already over.

    The Open 2026 p0 follow-up. "Round 1 Scores", "Round 2 Lowest Score" and
    friends encode their round in the name; once that round is over they must not
    keep showing live odds (settled-means-settled). The round-complete signal is
    the same cross-market ceiling the round groups use (`_completed_round_ceiling`
    — highest round whose leader is graded). Tournament-wide markets with no round
    number ("Lowest Round Score") and the live/future round ("End of Round 4 …"
    while round 4 is in play) return False — only settled PAST rounds are hidden.
    """
    m = re.search(r"Round\s+(\d+)", name or "", re.I)
    if not m:
        return False
    return int(m.group(1)) <= max_completed_round


def _round_outcome_in_field(
    name: str | None, is_winner: bool, field_keys: set[str], apply_filter: bool
) -> bool:
    """Field-membership guard for a round-scoped prop outcome (The Open 2026 p0).

    Kalshi "End of Round N Leader" markets carry a ~165-name speculative candidate
    roster that includes players who are NOT in the field — past champions and
    celebrities (Tiger Woods, Phil Mickelson, John Daly, Ernie Els). Rendered
    verbatim, they appeared as live round-leader outcomes. Keep an outcome only
    when:
      * the filter is OFF (no DataGolf-authoritative field for this event — the
        golfer list IS the padded source list, so filtering would be a no-op and
        we must not risk dropping a real entrant), OR
      * it is the graded round winner (authoritative even if its name key somehow
        misses the roster — never drop a settled winner), OR
      * its name matches a field competitor (same `_match_key` the placement grid
        already uses to line Kalshi outcomes up with the DataGolf field).
    """
    if not apply_filter:
        return True
    if is_winner:
        return True
    return _match_key(name or "") in field_keys


def _match_key(name: str) -> str:
    """
    Create a matching key from a golfer name for cross-source dedup.

    Handles name variations across DataGolf, Polymarket, Kalshi, and Odds API:
    - DataGolf: "Scheffler, Scottie" → "scottie scheffler"
    - Polymarket: "Scottie Scheffler" → "scottie scheffler"
    - Kalshi: "Yes: Scottie Scheffler" → "scottie scheffler"
    - Odds API: "S. Scheffler" → "s scheffler"
    - Diacritics: "Skarsgård" → "skarsgard"
    - Aliases: "Matt Fitzpatrick" → "matthew fitzpatrick"
    - Multi-initial: "J. Spaun" (Odds API) → "jj spaun" (matches "J.J. Spaun")
    """
    clean = _normalize_golfer_name(name)
    clean = re.split(r"\s+[-\u2013]\s+|\s+for\s+", clean, maxsplit=1)[0]
    clean = _strip_diacritics(clean)
    clean = clean.lower()
    clean = re.sub(r"^the\s+", "", clean)
    clean = clean.split(":")[0].strip()
    # Remove Jr./Sr./III suffixes for matching
    clean = re.sub(r"\b(?:jr|sr|iii|ii|iv)\.?\b", "", clean)
    clean = re.sub(r"[^a-z0-9\s]", "", clean).strip()
    clean = re.sub(r"\s+", " ", clean)
    # Collapse adjacent single-letter tokens into one token.
    # "j j spaun" → "jj spaun", "c t pan" → "ct pan".
    # This handles space-separated initials from sportsbooks ("J. J. Spaun").
    parts = clean.split()
    collapsed: list[str] = []
    i = 0
    while i < len(parts):
        if len(parts[i]) == 1 and parts[i].isalpha():
            # Gather consecutive single-letter tokens
            letters = parts[i]
            while i + 1 < len(parts) and len(parts[i + 1]) == 1 and parts[i + 1].isalpha():
                i += 1
                letters += parts[i]
            collapsed.append(letters)
        else:
            collapsed.append(parts[i])
        i += 1
    parts = collapsed
    # Expand first-name aliases for cross-source dedup
    if parts and parts[0] in _NAME_ALIASES:
        parts[0] = _NAME_ALIASES[parts[0]]
    # #9752: a given name written in two parts is one token. Polymarket writes
    # "Hyo-Joo Kim" (the hyphen strip above already gives "hyojoo kim") while
    # Kalshi writes "Hyo Joo Kim", so the same golfer got two rows and the
    # merged LOTTE card would have listed her twice. Only equal-after-joining
    # names become equal, so every pair that matched before still matches.
    if len(parts) >= 3:
        parts = ["".join(parts[:-1]), parts[-1]]
    clean = " ".join(parts)
    return _GOLFER_FULL_NAME_ALIASES.get(clean, clean)


def _normalize_tournament(
    market_name: str,
    schedule: list[dict] | None = None,
    external_id: str | None = None,
) -> str:
    """Extract tournament key from a market name. Returns 'other' if no match."""
    # #950: de-obfuscate scrambled major trademarks (e.g. Polymarket's "uptspt
    # Open") so the event merges onto the canonical major card, not an orphan.
    market_name = _fix_scrambled_major(market_name)
    # Priority 1: Hardcoded major/special patterns
    for pattern, key in _TOURNAMENT_PATTERNS:
        if pattern.search(market_name):
            if key == "the_open" and _NOT_THE_OPEN_RE.search(market_name):
                continue
            # UX-P126/F4: LEVEL + TOUR discriminators. A substring match is not a
            # claim — "British Masters" is not Augusta, and a market declaring the
            # DP World Tour is not a men's major. Falling through here sends the
            # market to Priority 2/3/4, where it earns its own key.
            if not _major_claim_allowed(key, market_name, external_id):
                continue
            # UX-P127: `liv` is a TOUR key. A market naming a scheduled LIV event
            # falls through to Priority 2, which folds every spelling of that event
            # onto one card; only tour-level questions keep the bucket.
            if key == "liv" and _names_a_scheduled_liv_event(market_name, schedule):
                continue
            return key

    # Priority 2: DataGolf schedule fuzzy match
    if schedule:
        schedule_key = _match_market_to_schedule(market_name, schedule)
        if schedule_key:
            # Guard: don't let South African/Joburg/Kenya Open
            # fuzzy-match The Open Championship schedule entry
            if "open" in schedule_key and _NOT_THE_OPEN_RE.search(market_name):
                pass  # Skip — fall through to tour event regex
            elif schedule_key == "the_open_championship":
                return "the_open"  # Canonical key for The Open
            else:
                return schedule_key

    # Priority 3: Hardcoded tour event regex
    #
    # UX-P126/F4: `_TOUR_EVENT_RE`'s generic arm stops at a lookahead on the market
    # type, so "DP World Tour: British Masters First Round Leader" came back as
    # "DP World Tour: British Masters First" — a dangling ordinal AND an unstripped
    # tour prefix, i.e. a key of its own per round. Priority 3 now gets the same
    # chrome strip Priority 4 does, so all four surfaces of one event share a key.
    tour_event = _extract_tour_event(_strip_market_chrome(market_name))
    if tour_event:
        key = _slug_tournament(_strip_market_chrome(tour_event))
        if key:
            return key

    # Priority 4: Generic tournament name extraction — strip market type
    # suffixes (" - Winner", " - Top 5 Finish", etc.) and slugify.
    # Handles DataGolf markets ("LECOM Suncoast Classic - Winner") and other
    # well-structured names that don't match hardcoded patterns.
    #
    # UX-P126/F4: the suffix list used to REQUIRE a dash for everything except a
    # bare trailing "Winner"/"Champion", so one tournament fragmented into one key
    # per market type — measured live 2026-08-24, the TOUR Championship held 13 open
    # markets across 7 keys (`tour_championship`, `..._top_5`, `..._top_10`,
    # `..._top_20`, `..._first_round_leader`, `..._second_round_leader`,
    # `..._third_round_leader`, `..._hole_in_one`) and `/api/golf` served a card
    # carrying only the 6 that happened to use dashes. The LPGA FM Championship,
    # live that same week, fragmented across all 7 of its markets and surfaced no
    # card at all. Separator-optional, and the tails Polymarket and Kalshi actually
    # write ("First Round Leader", "End of Round 1 Leader", "Top 5 Finishers",
    # "To Make the Cut", "Hole-in-One") are all named.
    key = _slug_tournament(_strip_market_chrome(market_name))
    if key and len(key) >= 3:
        return key

    return "other"


# #9752: words that cannot tell one event from another. A fold core made only of
# these ("championship", "open_womens") never folds anything.
_FOLD_GENERIC_TOKENS = frozenset({
    "lpga", "women", "womens", "ladies", "championship", "open", "classic",
    "invitational", "tournament", "tour", "golf", "the", "of", "at", "and",
})
# Two groups of one tournament resolve on neighbouring days. Kalshi's per-round
# markets resolve two weeks after the final round, so the window compares each
# group's EARLIEST resolution.
_FOLD_RESOLUTION_WINDOW = timedelta(days=14)


def _fold_core(tourn_key: str) -> str:
    """The key with its sponsor tail and `_womens` suffix removed.

    The sponsor strip is the served slug's own (`_SPONSOR_SUFFIX_RE`), so two keys
    with the same core are two cards that already share one URL.
    """
    base = tourn_key.removesuffix("_womens").replace("_", " ")
    return _slug_tournament(_SPONSOR_SUFFIX_RE.sub("", base))


def _fold_market_tour(market) -> str | None:
    """The tour one market declares, for the fold only.

    `_declared_tour` plus the Kalshi series ticker, which it deliberately does not
    read for LPGA (it gates men's-major claims). `KXLPGATOUR-…` is the only place
    Kalshi's LOTTE markets say LPGA.
    """
    declared = _declared_tour(market.name or "", market.external_id)
    if declared:
        return declared
    if getattr(market, "source", None) == "kalshi":
        return _kalshi_series_tour([market.external_id])
    return None


def _group_declared_tours(tourn_markets: list) -> set[str]:
    return {tour for m in tourn_markets if (tour := _fold_market_tour(m))}


def _earliest_resolution(tourn_markets: list):
    dates = [m.resolution_date for m in tourn_markets if m.resolution_date]
    return min(dates) if dates else None


def _fold_sponsor_split_tournaments(
    tournament_markets: dict[str, list],
) -> tuple[dict[str, list], dict[str, str]]:
    """Fold one tournament that two venues titled differently onto one key. #9752.

    Kalshi lists "LOTTE Championship presented by Hoakalei" and says LPGA only in
    its ticker (`KXLPGATOUR-…`); Polymarket lists "LPGA: LOTTE Championship". The
    grouping keyed them `lotte_championship_presented_by_hoakalei` and
    `lotte_championship_womens`, and /sports showed two cards for one event with
    two different favourites. PGA events are folded by the DataGolf schedule
    (Priority 2 strips the sponsor); LPGA is deliberately not on that schedule
    (see `_fill_dates_from_espn_lpga_calendar`), so nothing folded it.

    A group folds onto another only when ALL of these hold:

    * same core — the key minus its sponsor tail and `_womens` suffix — and the
      core names something beyond generic words;
    * no tour contradiction — the markets' declared tours (ticker, DataGolf id,
      name prefix) agree or are absent;
    * gender agrees — a group without the `_womens` suffix joins a women's group
      only if its own markets declare the LPGA, so a men's event never folds
      into a women's event of the same name;
    * dates agree — both groups carry resolution dates and the earliest ones are
      within `_FOLD_RESOLUTION_WINDOW`. A group with no date at all never folds:
      the same name is exactly what last year's edition shares with this one, so
      without a date there is no evidence the two groups are the same week.

    The surviving key prefers the `_womens` form, then the shortest, then the
    alphabetically first, so the choice does not depend on market order. Returns
    the folded mapping and `{folded_away_key: surviving_key}` for callers that
    route by key afterwards (h2h).
    """
    by_core: dict[str, list[str]] = defaultdict(list)
    for key in tournament_markets:
        if key.startswith("other_") or key == "other":
            continue
        core = _fold_core(key)
        if not core or not (set(core.split("_")) - _FOLD_GENERIC_TOKENS):
            continue
        by_core[core].append(key)

    aliases: dict[str, str] = {}
    for keys in by_core.values():
        if len(keys) < 2:
            continue
        keys = sorted(keys, key=lambda k: (not k.endswith("_womens"), len(k), k))
        survivor = keys[0]
        for other in keys[1:]:
            survivor_markets = tournament_markets[survivor]
            other_markets = tournament_markets[other]
            other_tours = _group_declared_tours(other_markets)
            if len(_group_declared_tours(survivor_markets) | other_tours) > 1:
                continue
            if survivor.endswith("_womens") != other.endswith("_womens"):
                mens_side = other_tours if survivor.endswith("_womens") else _group_declared_tours(survivor_markets)
                if mens_side != {"lpga"}:
                    continue
            a = _earliest_resolution(survivor_markets)
            b = _earliest_resolution(other_markets)
            if a is None or b is None or abs(a - b) > _FOLD_RESOLUTION_WINDOW:
                continue
            survivor_markets.extend(other_markets)
            aliases[other] = survivor

    if not aliases:
        return tournament_markets, {}
    folded = {k: v for k, v in tournament_markets.items() if k not in aliases}
    logger.info("Golf fold (#9752): %s", ", ".join(f"{k} -> {v}" for k, v in sorted(aliases.items())))
    return folded, aliases


def _is_three_way_team_winner(market) -> bool:
    """An exclusive cup winner field names two distinct teams and Tie."""
    names = [o.name.strip() for o in market.outcomes]
    return (
        getattr(market, "mutually_exclusive", None) is True
        and len(names) == 3
        and "tie" in {name.lower() for name in names}
        and is_team_match_play_key(_normalize_tournament(getattr(market, "name", "")))
        and len(
            {
                canonical_team_side_name(name)
                for name in names
                if is_team_side_name(name)
            }
        )
        == 2
    )


def _is_h2h_matchup(market) -> bool:
    """Check if a market is a head-to-head matchup (exactly 2 golfer outcomes summing to ~1.0)."""
    if _is_three_way_team_winner(market):
        # A cup's third outcome belongs in its winner field and divisor.
        return False
    valid = [
        o for o in market.outcomes
        if o.current_probability is not None
        and o.name.strip().lower() not in (
            "yes", "no", "tie", "field", "other", "the field",
        )
    ]
    if len(valid) != 2:
        return False
    prob_sum = sum(float(o.current_probability) for o in valid)
    if prob_sum < 0.85 or prob_sum > 1.15:
        return False
    for o in valid:
        if not _match_key(o.name):
            return False
        if len(o.name.strip().split()) < 2:
            return False
    return True


#: #8692 — how old a "24h ago" basis may be. The basis is the source's number AS
#: OF now−23h: its latest write at or before that instant, which for a source that
#: writes only on change (or stops between rounds) is an older row.
#:
#: The old window was "a write captured 23–25h ago". DataGolf's in-play model
#: writes every ~5 minutes during play and not at all between rounds, so every
#: evening it had no row in that window and dropped out of the blend's move —
#: production 2026-09-25 19:25Z, Fitzpatrick read ▲9.9 on a blend that had moved
#: ≈+15.7, because DataGolf's own 0.169 → 0.440 (last write 9/24 17:58Z) was not
#: counted. Coverage then flipped with the time of day, so one golfer's "today"
#: jumped 10+ points between two hourly rebuilds with no price change.
#:
#: The ceiling is measured, not guessed: DataGolf's market-wide between-round
#: silences on production were 9h and 13h (FedEx Open de France, 9/24 17:58Z →
#: 9/25 06:51Z is the 13h one), so 23h + 13h = 36h covers every one of them. The
#: pre-tournament silences ran 18–42h and a move that old is not "today", so they
#: stay undated — a source with no write inside the cap has no basis, exactly as
#: before, and `_set_blend_movement` averages only the sources that have one.
MOVE_BASIS_MIN_AGE = timedelta(hours=23)
MOVE_BASIS_MAX_AGE = timedelta(hours=36)

# One index probe per outcome on `idx_fos_outcome_captured (outcome_id,
# captured_at)`: measured on production 2026-09-25 over the 2,695 open golf
# outcomes, 137 ms, where the same 13h range read as a row_number() scan touched
# 84,628 rows in 1.8 s. `CAST(...)` rather than `::integer[]` because asyncpg
# parses the `::` spelling as a bind (the `routes/futures.py` precedent).
_MOVE_BASIS_SQL = text(
    """
    SELECT o.outcome_id, basis.probability
      FROM unnest(CAST(:outcome_ids AS integer[])) AS o(outcome_id)
      CROSS JOIN LATERAL (
            SELECT s.probability
              FROM futures_odds_snapshots s
             WHERE s.outcome_id = o.outcome_id
               AND s.captured_at <= :newest
               AND s.captured_at >= :oldest
             ORDER BY s.captured_at DESC
             LIMIT 1
           ) AS basis
    """
)


async def _fetch_24h_snapshots(
    db: AsyncSession, outcome_ids: list[int], now: datetime,
) -> dict[int, float]:
    """Each outcome's probability as of ~24h ago, keyed by outcome id.

    The basis is the latest write at or before `now - MOVE_BASIS_MIN_AGE` that is
    no older than `now - MOVE_BASIS_MAX_AGE` (#8692). An outcome with no write in
    that span is ABSENT, never present with a guess: absence is what keeps its
    source out of the dated mean and off the word "today" (#3013, #7179).
    """
    if not outcome_ids:
        return {}

    snap_result = await db.execute(
        _MOVE_BASIS_SQL,
        {
            "outcome_ids": list(outcome_ids),
            "newest": now - MOVE_BASIS_MIN_AGE,
            "oldest": now - MOVE_BASIS_MAX_AGE,
        },
    )
    return {row.outcome_id: float(row.probability) for row in snap_result}


#: #9766 — when a winner board's ~24h-ago COLUMN is not a field, it is not a basis.
#: Kalshi's LOTTE Championship board (63115883) was listed 9/28 22:50Z and its first
#: prints put 113 of 117 legs at 9%+ (09-29 02:49Z, column sum 14.76; still 10.57 at
#: 05:51Z) before the book filled to ~1% a leg (sum 1.39). Three different golfers
#: printed the same 0.13 → 0.12 → 0.091 at the same minutes. Subtracting that column
#: gave five golfers who had not moved "▼8–9 pts" and the whole of /golf's Biggest
#: movers. The untraded-mid rule cannot see it: no leg sits at 0.5.
#:
#: A column is refused when its legs' basis prices sum to MORE THAN A WHOLE FIELD
#: (the module's one-winner bound, 1.5 — no subset of a one-winner field can) AND to
#: more than twice what the SAME legs sum now. The first arm alone would refuse a field
#: legitimately renormalized both days (1.6 → 1.7); the second alone would refuse a
#: handful of longshots drifting 0.05 → 0.02. Measured on production 2026-09-30 08:25Z
#: over the 32 open golf markets with a basis: every aggregated winner field reads a
#: ratio of 1.51 or less (odds_api Masters, 1.628 over 1.078); LOTTE reads 7.6. The
#: other boards over both bounds are round-leader and top-N markets, which never
#: reach this path.
MOVE_BASIS_FIELD_CEILING = 1.5
MOVE_BASIS_RESHAPE_RATIO = 2.0


def _basis_column_is_not_a_field(legs: list[tuple[float, float]]) -> bool:
    """True when a winner board's ~24h-ago column cannot be the same field (#9766).

    `legs` is `(current, basis)` — raw, unscaled — for every leg the caller will
    aggregate that HAS a basis. A refused column makes the whole board undated for the
    move, exactly as an absent basis does (#3013, #7179): its source drops out of the
    blend's dated mean and cannot be called "today". Refused per board, never per leg:
    one leg's opening print is indistinguishable from a real move; the column is not.
    """
    basis_sum = sum(basis for _, basis in legs)
    current_sum = sum(current for current, _ in legs)
    return (
        basis_sum > MOVE_BASIS_FIELD_CEILING
        and basis_sum > MOVE_BASIS_RESHAPE_RATIO * current_sum
    )


# An EMPTY ORDER BOOK: nobody is quoting either side, so the best bid sits at/below
# the floor and the best ask at/above the ceiling. Its midpoint is ~0.5, and that 0.5
# is an artifact of the emptiness — not a price anyone would trade at (gotcha #19:
# "if there is no trade and no bid, skip").
EMPTY_BOOK_BID = 0.01
EMPTY_BOOK_ASK = 0.99


def _kalshi_untraded_mid(source: str | None, prob: float | None) -> bool:
    """Kalshi's untraded-midpoint sentinel — the historical rule, unchanged (#23).

    Named rather than retyped: this predicate had THREE hand-written copies in this
    module, and UX-P070 exists because two copies of a *different* golf rule drifted
    apart and the aggregation path kept the broken half (#1620, this lane's recurring
    find). One definition cannot disagree with itself.
    """
    return (source or "") == "kalshi" and prob is not None and float(prob) == 0.5


# How close a stored price has to be to its own ask to BE that ask. Matches the
# tolerance `is_fabricated_midpoint` uses for the same kind of "is this number the
# arithmetic, or a coincidence" question.
_PRICE_IS_ASK_TOLERANCE = 0.0005


def _price_is_unaccepted_offer(outcome) -> bool:
    """True when THIS outcome's printed number is a seller's offer nobody took (Q446).

    THE SPECIMEN, production 2026-08-29. `GET /api/golf` served, under PGA Tour:

        Omega European Masters   4 golfers
          Andreas Halvorsen 10%  ·  Adrian Meronk 10%
          Eddie Pepperell   10%  ·  Antoine Rozner 10%

    Four of a ~156-player field, each at an identical 10%, summing to 0.4. Behind
    every one of them: `yes_bid 0.0000 / yes_ask 0.1000`, and `last_price 0.0000`
    in every snapshot the market has ever had. Nobody has bid on any golfer in this
    tournament and nobody has ever traded one. The 10% is Kalshi's ask — the
    former `_kalshi_yes_probability` fallback publishing an unaccepted offer as a
    probability, which is this queue's "a number never written, something else shown
    in its place".

    PER OUTCOME, AND THAT SCOPE IS THE CERT-450 REPAIR. This rule used to be
    `_field_is_offer_sheet`, asked of the whole field and answered all-or-nothing: a
    field was refused only when NOT ONE competitor carried a bid. On the Nexo
    round-leader shape that is 137 ask-only rows laundered by the one golfer somebody
    happened to bid on — the branch even pinned the behaviour in a test called
    `test_one_real_bid_anywhere_saves_the_field`. But a bid on Rory McIlroy is not
    evidence about Adrian Meronk. Provenance belongs to the number, not to its
    neighbours, and the ship is that readers stop seeing placeholder prices — which
    137 of them plainly still were.

    The old scope was defended on the grounds that "a lone longshot at bid 0.00 /
    ask 0.02 is a normal thing for a real market to contain". It is — and its 2% is
    still a number nobody will pay a cent for. Darkening it removes a fabricated row
    from the tail; it does not remove a reading, because there was never a reading
    there. What the deep tail costs is COMPLETENESS, and the callers already present
    these fields as partial lists (`_MAX_GOLFERS`, prop top-5), so an absent tail
    reads as absent rather than as zero.

    TWO CONDITIONS, each carrying a control:

      * the printed number IS this outcome's own ask — this is what separates "no
        bid right now" from "the only number here is an offer". The CPKC Women's
        Open and FM Championship round-leader fields carry no bid on any outcome
        either, but their prices are `last_price`: real trades on a book that has
        since gone one-sided. They differ from the ask and they survive, outcome by
        outcome, exactly as they did under the field rule.
      * no bid stands behind it. NULL and 0.0000 are the same fact here and this is
        NOT the gotcha #53 hazard that makes `_is_placeholder_price` fail open on an
        absent side: the ASK is present, so this book was read. A book we read, that
        quotes an offer and reports nothing on the bid side, has no bid.

    An outcome with no ask at all cannot reach this rule, so the odds_api and
    DataGolf model fields are untouched by construction rather than by exemption.

    Renormalization is unaffected and stays conservative: `outcome_prob_sum` is taken
    over every priced outcome BEFORE any darkening, so the survivors of a thinned
    field are scaled by the full field's sum. They can only come out understated,
    never inflated — which is the direction a false number must never travel.
    """
    prob = getattr(outcome, "current_probability", None)
    if prob is None:
        return False
    ask = getattr(outcome, "current_yes_ask", None)
    if ask is None:
        return False
    if abs(float(prob) - float(ask)) >= _PRICE_IS_ASK_TOLERANCE:
        return False
    bid = getattr(outcome, "current_yes_bid", None)
    return bid is None or float(bid) <= 0


def _is_placeholder_price(outcome, source: str | None) -> bool:
    """True when this outcome's number is a placeholder rather than a quote.

    MONOTONE, and that is the whole design: the Kalshi arm is bit-for-bit the rule
    that has always run, and the empty-book arm can only ever ADD a skip. So no
    outcome that is priced today becomes unpriced unless its book is provably empty,
    and Kalshi behaviour is unchanged by construction rather than by inspection.

    FAILS OPEN on absent data. A NULL bid/ask means "we were never told", which is not
    the same fact as "nobody is quoting" (gotcha #53 — an absence is not a reading).
    DataGolf carries no book at all, so the model field is untouched.

    Why this is needed NOW: it is the safety half of the tour-prefix fix above. That
    fix ADMITS Polymarket winner markets which were being dropped wholesale, and 23 of
    the 25 open golf markets holding a 0.5 outcome hold an empty book behind it. The
    untraded skip was gated to ``source == "kalshi"``, so admitting Polymarket without
    this would have traded one wrong number for another.

    The unaccepted-offer arm (CERT-450) is the third, and it preserves the
    monotonicity above because it can only ever ADD a skip. It is where the old
    `_field_is_offer_sheet` went, and asking the question HERE rather than of the
    whole field is the entire repair: the field form could only refuse a field in
    which nobody had bid on anybody, so a single genuine quote certified every other
    competitor's ask.
    """
    prob = getattr(outcome, "current_probability", None)
    if prob is None:
        return False
    if _kalshi_untraded_mid(source, prob):
        return True
    if _price_is_unaccepted_offer(outcome):
        return True
    bid = getattr(outcome, "current_yes_bid", None)
    ask = getattr(outcome, "current_yes_ask", None)
    if bid is None or ask is None:
        return False
    return float(bid) <= EMPTY_BOOK_BID and float(ask) >= EMPTY_BOOK_ASK


def _dedup_winner_markets(tourn_key: str, tourn_markets: list) -> tuple[dict[str, int], set[int]]:
    """Per-source dedup of winner-type markets, keeping the one with most golfer outcomes.

    Returns (source_best, dedup_candidates) where source_best maps source to best market id.
    """
    source_groups: dict[str, list[tuple[int, int]]] = defaultdict(list)
    dedup_candidates: set[int] = set()
    team_winner_ids = {m.id for m in tourn_markets if _is_three_way_team_winner(m)}

    for m in tourn_markets:
        if _NON_WINNER_MARKET_RE.search(m.name):
            continue
        dedup_candidates.add(m.id)
        if team_winner_ids and m.id not in team_winner_ids:
            logger.info(
                "Golf cup %s: winner market %s withheld: incompatible_outcome_set",
                tourn_key, m.id,
            )
            continue
        src = m.source or "unknown"
        golfer_count = sum(
            1 for o in m.outcomes
            if o.current_probability is not None
            and o.name.strip().lower() not in ("tie", "field", "other", "the field")
            and not _PROP_OUTCOME_RE.search(o.name.strip())
        )
        source_groups[src].append((m.id, golfer_count))

    source_best: dict[str, int] = {}
    for src, candidates in source_groups.items():
        best_id, best_count = max(candidates, key=lambda x: x[1])
        source_best[src] = best_id
        if len(candidates) > 1:
            logger.info(
                "Golf dedup: source '%s' has %d winner markets for %s, "
                "selected market %d (%d golfer outcomes, skipping %d)",
                src, len(candidates), tourn_key, best_id, best_count,
                len(candidates) - 1,
            )

    return source_best, dedup_candidates


def _extract_prop_market(market, source_label: str) -> dict | None:
    """Extract a prop market (Top 5/10/20, Make Cut) into a response dict."""
    source = market.source or "unknown"
    # Unaccepted offers are darkened one at a time inside the loop below
    # (`_is_placeholder_price`), not refused as a field (CERT-450). A field that is
    # ALL offers loses every outcome and returns None here, exactly as the field
    # rule did; a field that is mostly offers loses only the fabricated rows.
    prop_outcomes = []
    for outcome in market.outcomes:
        if outcome.current_probability is None:
            continue
        p = float(outcome.current_probability)
        if _is_placeholder_price(outcome, source):
            continue
        raw = outcome.name.strip()
        if raw.lower() in ("tie", "field", "other", "the field"):
            continue
        prop_outcomes.append({
            "name": _normalize_golfer_name(raw),
            "probability": round(p, 3),
        })
    if not prop_outcomes:
        return None
    prop_outcomes.sort(key=lambda x: x["probability"], reverse=True)
    return {
        "name": market.name,
        "source": source_label,
        "outcomes": prop_outcomes[:5],
    }


def _extract_yes_no_prop(market, source_label: str) -> dict | None:
    """#952: surface a non-winner yes/no market as a single-probability prop.

    Markets like "U.S. Open: Playoff", "First Time Winner?", "Hole-in-One" are
    binary yes/no questions that were dropped at the <=2-outcome gate, so
    albatross/hole-in-one/playoff/first-time-winner/record-low-round never
    surfaced. Represent each as the YES probability (e.g. "Playoff: 22% Yes")
    with ``kind="binary"``; the frontend renders a single bar, not a Yes/No pair.
    """
    yes_p: float | None = None
    for o in market.outcomes:
        if o.current_probability is None:
            continue
        nm = (o.name or "").strip().lower()
        if nm == "yes":
            yes_p = float(o.current_probability)
        elif nm == "no" and yes_p is None:
            yes_p = 1.0 - float(o.current_probability)
    if yes_p is None:
        return None
    # Kalshi untraded mid (raw 0.5) is a placeholder, not a real price (#23).
    # `yes_p` may be DERIVED (1 - the "No" leg), so there is no single outcome whose
    # book could be consulted — this arm stays the magic-number rule, but shares its
    # one definition with the other two call sites.
    if _kalshi_untraded_mid(market.source, yes_p):
        return None
    return {
        "name": market.name,
        "source": source_label,
        "kind": "binary",
        "yes_probability": round(yes_p, 3),
        "outcomes": [{"name": "Yes", "probability": round(yes_p, 3)}],
    }


def _pin_golfer_name(entry: dict, candidate: str, candidate_is_datagolf: bool) -> None:
    """Pick the golfer's display name by a rule, not by which outcome came first (#3013).

    Sources spell one golfer differently ("Matt" / "Matthew Fitzpatrick" share a
    match key), and the entry used to keep whichever outcome the query happened
    to return first, so the card's name flipped between reads. Order: DataGolf's
    spelling (the field authority, and the source the invitee filter already
    trusts), then the longest form, then alphabetical so a tie cannot flip.
    """
    current = entry["name"]
    current_is_datagolf = bool(entry.get("name_from_datagolf"))

    def rank(name: str, from_datagolf: bool) -> tuple:
        return (from_datagolf, len(name), tuple(-ord(c) for c in name))

    if rank(candidate, candidate_is_datagolf) > rank(current, current_is_datagolf):
        entry["name"] = candidate
        entry["name_from_datagolf"] = candidate_is_datagolf


def _set_blend_movement(entry: dict) -> None:
    """Set `movement_24h` / `movement_is_dated` from the per-source moves (#3013).

    The card shows the BLEND — the mean of `sources` — so the move it states
    must be the blend's: the mean of the per-source dated deltas, over the
    sources that have a ~24h-ago basis (`_fetch_24h_snapshots`, #8692). It
    used to keep the single largest source move, so a leader whose DataGolf
    number jumped 25 points while Kalshi and Polymarket moved a few read "up 25 points today" on a blend
    that had moved about half that.

    No dated source ⇒ the undated per-write change, exactly as before (#7179:
    `movement_is_dated` stays False on that arm, so no caller says "today").
    Any dated source ⇒ no fallback: a dated answer, even "unchanged", outranks
    a per-write delta of unknown age. Under the 0.001 floor ⇒ no movement.
    """
    dated = entry.get("dated_deltas") or {}
    if dated:
        mean = sum(dated.values()) / len(dated)
        if abs(mean) >= 0.001:
            entry["movement_24h"] = round(mean, 4)
            entry["movement_is_dated"] = True
        else:
            entry["movement_24h"] = None
            entry["movement_is_dated"] = False
        return
    undated = entry.get("undated_change")
    entry["movement_24h"] = round(undated, 4) if undated is not None else None
    # Every line that assigns `movement_24h` also states that value's
    # provenance — the invariant #7179 made local.
    entry["movement_is_dated"] = False


def _colliding_player_keys_for_markets(
    markets: list,
) -> tuple[frozenset[str], frozenset[str]]:
    """Return ``(colliding_base_keys, colliding_canonical_keys)`` across all outcomes.

    Inspects EVERY outcome (including ``current_probability is None``) so two
    distinct golfers sharing a base name — e.g. ``"Harbor Jr., Cam"`` (``dg_1``)
    and ``"Harbor, Cam"`` (``dg_2``) — stay separate even when one player's win
    price is missing on a delayed poll. Only flags a base name as colliding when
    either (a) two distinct DataGolf ``dg_id``s map to it, OR (b) at least one
    outcome carries a generational suffix and distinct suffix-bearing vs bare
    canonical keys exist (so cross-venue legal/playing-name aliases like
    ``"Jeeno Thitikul"`` / ``"Atthaya Thitikul"`` continue to merge).
    """
    from collections import defaultdict

    from app.utils.golf_live_leaderboard import _base_player_key

    canons_by_base: dict[str, set[str]] = defaultdict(set)
    has_suffix_base: set[str] = set()
    dg_ids_by_base: dict[str, set[int]] = defaultdict(set)
    dg_ids_by_canon: dict[str, set[int]] = defaultdict(set)
    for market in markets or ():
        for outcome in getattr(market, "outcomes", None) or ():
            raw_name = (getattr(outcome, "name", None) or "").strip()
            if not raw_name:
                continue
            if raw_name.lower() in ("tie", "field", "other", "the field"):
                continue
            if _PROP_OUTCOME_RE.search(raw_name):
                continue
            base = _match_key(raw_name)
            canon = _canonical_player_key(raw_name)
            base_canon = _base_player_key(raw_name)
            if not base:
                continue
            if canon:
                canons_by_base[base].add(canon)
                if base_canon and canon != base_canon:
                    has_suffix_base.add(base)
            dg_id = parse_datagolf_player_id(getattr(outcome, "external_id", None))
            if dg_id is not None:
                dg_ids_by_base[base].add(dg_id)
                if canon:
                    dg_ids_by_canon[canon].add(dg_id)

    colliding_bases = frozenset(
        base
        for base in set(canons_by_base) | set(dg_ids_by_base)
        if len(dg_ids_by_base.get(base, ())) > 1
        or (base in has_suffix_base and len(canons_by_base.get(base, ())) > 1)
    )
    colliding_canons = frozenset(
        canon for canon, ids in dg_ids_by_canon.items() if len(ids) > 1
    )
    return colliding_bases, colliding_canons


def _aggregate_golfer_outcome(
    outcome, source_label: str, golfer_data: dict[str, dict],
    prob_24h_ago: dict[int, float], prob_scale: float = 1.0,
    *, include_overflow: bool = False, market=None, team_match_play: bool = False,
    colliding_base_keys: frozenset[str] = frozenset(),
    colliding_canonical_keys: frozenset[str] = frozenset(),
) -> None:
    """Aggregate a single outcome into golfer_data, tracking sources and movement.

    `prob_scale` renormalizes independent-binary winner fields (gotcha #23, #926)
    to sum 1.0; it is applied consistently to the stored probability, the 24h
    delta, and the opening probability so movement isn't distorted.

    ═══ `movement_24h` IS TWO DIFFERENT MEASUREMENTS UNDER ONE NAME (#7179) ═══

    The first arm subtracts the source's number as of ~24h ago (#8692), which is
    a genuinely DATED day's move. The second arm falls back to
    `probability_change_24h`, which every writer stores as `new - previous` for a
    previous write of unknown age — the #4079 defect. Both land in the same
    field, so a reader of that field cannot tell a dated move from a per-write
    delta, and the tournament card spends it on the word "today".

    So each write records WHICH arm produced it in `movement_is_dated`. This
    flag only lets a caller that wants to say "today" find out whether it may —
    the A8 rule that a fix here narrows what may be SAID, never what is SHOWN.

    #3013 changed the VALUE on the dated arm: it is now the blend's move (the
    mean of the per-source dated deltas, `_set_blend_movement`), not the
    largest single source's. Ranking (`_score_tournament`), liveness
    (`_tournament_is_live`), the golf page and the Discover card all read that
    one number, so they now read the move of the probability they print.

    Measured on production 2026-09-19 over all 4,319 open golf outcomes: 2,766
    dated, 1,553 with no movement at all, and **0 on the fallback** — so this is
    a latent defect, not a live one. It is reachable, not dead: 66 Kalshi golf
    outcomes carry a meaningful `probability_change_24h`, and each would take the
    fallback the moment its snapshot lapsed (a market younger than 23h has no
    in-window snapshot and can already have a per-write delta).
    """
    prob = float(outcome.current_probability) * prob_scale
    raw_name = outcome.name.strip()

    is_overflow = raw_name.lower() in ("tie", "field", "other", "the field")
    if is_overflow and not include_overflow:
        return
    team_side = team_match_play and is_team_side_name(raw_name)
    if _PROP_OUTCOME_RE.search(raw_name) and not team_side:
        return

    is_datagolf = source_label == "datagolf_model"
    outcome_dg_id = (
        parse_datagolf_player_id(getattr(outcome, "external_id", None))
        if is_datagolf
        else None
    )
    if is_overflow:
        display_name = raw_name
        key = f"overflow:{raw_name.casefold()}"
    elif team_side:
        display_name = raw_name
        key = f"team:{canonical_team_side_name(raw_name)}"
    else:
        base_key = _match_key(raw_name)
        if base_key and base_key in colliding_base_keys:
            display_name = normalize_golfer_display_name_with_suffix(raw_name)
            canon_key = _canonical_player_key(raw_name) or base_key
            if canon_key in colliding_canonical_keys and outcome_dg_id is not None:
                key = f"{canon_key}::dg:{outcome_dg_id}"
            else:
                key = canon_key
        else:
            display_name = _normalize_golfer_name(raw_name)
            key = base_key
    if not key:
        return

    if key not in golfer_data:
        golfer_data[key] = {
            "name": display_name,
            "is_field": is_overflow,
            "name_from_datagolf": is_datagolf,
            **({"dg_id": outcome_dg_id} if outcome_dg_id is not None else {}),
            "sources": {},
            "movement_24h": None,
            # False until an arm sets `movement_24h`, so "no movement" and "an
            # undated movement" are the same answer to "may this be called
            # today's?" — which is the only question this field is asked.
            "movement_is_dated": False,
            # #3013 — each source's DATED move, keyed like `sources` and written
            # in lockstep with it, so `movement_24h` can be the move of the
            # number the card shows (the blend) rather than of one source.
            "dated_deltas": {},
            "undated_change": None,
            "opening_probability": None,
        }
    else:
        _pin_golfer_name(golfer_data[key], display_name, is_datagolf)
        if outcome_dg_id is not None and golfer_data[key].get("dg_id") is None:
            golfer_data[key]["dg_id"] = outcome_dg_id

    entry = golfer_data[key]
    entry["sources"][source_label] = prob
    if market is not None:
        entry.setdefault("comparison_members", {})[source_label] = (market, outcome)
    else:
        entry.setdefault("comparison_members", {}).pop(source_label, None)
    if getattr(outcome, "is_winner", None) is True:
        entry["is_winner"] = True
        if entry.get("resolution_source") in (None, "ungradeable_result"):
            entry["resolution_source"] = getattr(outcome, "resolution_source", None)

    # Lockstep with the line above: `sources` is last-write-wins per source, so
    # the dated delta for that source must be THIS outcome's or none — never an
    # earlier outcome's move sitting beside a later outcome's price. A delta
    # under the 0.001 floor is still a dated answer ("this source did not
    # move") and is kept: dropping it would let the one source that did move
    # speak for the whole blend, which is #3013.
    if outcome.id in prob_24h_ago:
        entry["dated_deltas"][source_label] = prob - prob_24h_ago[outcome.id] * prob_scale
    else:
        entry["dated_deltas"].pop(source_label, None)

    # #10248 D5: never for DataGolf. Its rows now carry a per-write delta (a
    # 90 s move in play), and this arm prints it as `movement_24h`; DataGolf's
    # day move is the dated arm above (`prob_24h_ago`) or nothing.
    if (
        not is_datagolf
        and entry["undated_change"] is None
        and outcome.probability_change_24h is not None
    ):
        change = float(outcome.probability_change_24h) * prob_scale
        if abs(change) >= 0.001:
            entry["undated_change"] = change

    _set_blend_movement(entry)

    if outcome.opening_probability is not None and golfer_data[key]["opening_probability"] is None:
        golfer_data[key]["opening_probability"] = round(
            float(outcome.opening_probability) * prob_scale, 3
        )


def _build_tournament_entry(
    tourn_key: str, tourn_markets: list,
    golfer_data: dict[str, dict], prop_markets_list: list[dict],
    market_ids: list[int], market_sources: list[str],
    earliest_commence, latest_resolution,
    *, mutually_exclusive: bool | None = None, field_complete: bool = True,
) -> dict | None:
    """Build a single tournament response dict from aggregated golfer data."""
    golfer_data = _merge_abbreviated_golfers(golfer_data)

    # Filter to invitees when DataGolf field data exists
    has_datagolf = "datagolf" in market_sources
    if has_datagolf:
        datagolf_keys = {k for k, v in golfer_data.items() if "datagolf_model" in v["sources"]}
        if datagolf_keys:
            filtered_count = sum(k not in datagolf_keys and not v.get("is_field")
                                 for k, v in golfer_data.items())
            if filtered_count > 0:
                logger.info("Golf invitee filter: removed %d non-field golfers from %s", filtered_count, tourn_key)
            golfer_data = {k: v for k, v in golfer_data.items()
                           if k in datagolf_keys or v.get("is_field")}

    golfers = []
    for key, data in golfer_data.items():
        source_vals = list(data["sources"].values())
        avg_prob = sum(source_vals) / len(source_vals) if source_vals else 0
        golfers.append({
            "_source_group": key,  # The normalizer may remove placeholder rows.
            "name": data["name"],
            **({"dg_id": data["dg_id"]} if data.get("dg_id") is not None else {}),
            "is_field": bool(data.get("is_field")),
            "probability": avg_prob,
            "movement_24h": data["movement_24h"],
            # #7179 — whether `movement_24h` is a DATED day's move (a ~24h-ago
            # basis subtraction, #8692) or a per-write delta of unknown age. Carried
            # onto the published golfer so the tournament card can ask before it
            # says "today"; `.get()` rather than `[]` is not defensiveness here,
            # it is the merge above being allowed to produce entries this loop
            # does not own.
            "movement_is_dated": bool(data.get("movement_is_dated")),
            "sources": data["sources"],
            "opening_probability": data["opening_probability"],
            "is_winner": data.get("is_winner"),
            "resolution_source": data.get("resolution_source"),
        })

    if mutually_exclusive is True:
        from app.utils.futures_market_snapshot import normalize_blended_field

        normalize_blended_field(
            golfers,
            [
                list(data["comparison_members"].values())
                if len(data.get("comparison_members", {})) == len(data["sources"])
                else []
                for data in golfer_data.values()
            ],
            field_complete=field_complete,
        )
    # A priced overflow contract participates in the same full-field allocation,
    # but is not a golfer and must not acquire a player rank or profile link.
    overflow_outcomes, named_golfers = [], []
    for golfer in golfers:
        data = golfer_data[golfer.pop("_source_group")]
        golfer["source_mark"] = golfer_price_mark(data, golfer["probability"])
        (overflow_outcomes if golfer.pop("is_field") else named_golfers).append(golfer)
    golfers = named_golfers
    golfers.sort(key=lambda g: g["probability"], reverse=True)

    if not golfers:
        # #7985: "no golfers" is the right reason to drop a stroke-play card and
        # the wrong reason to drop a team match-play one. The Presidents Cup's
        # only individual outcomes were the phantoms the serve guard just
        # withheld; its REAL market — Kalshi's Team USA 81.5% v Team World
        # 14.5% — is an h2h matchup, and h2h matchups are routed and attached
        # AFTER this function returns. So returning None here would have fixed
        # the phantom by deleting the Presidents Cup from /golf during the
        # Presidents Cup, trading a truth defect for a notice-27 marquee
        # absence.
        #
        # The card is kept alive to be judged once its h2h and prop markets are
        # on it; `_drop_contentless_team_cards` does that, and drops it there if
        # it turns out to carry nothing.
        if not is_team_match_play_key(tourn_key):
            return None

    all_golfers = golfers
    for g in all_golfers:
        if "rendered_percent" not in g:
            g["probability"] = round(g["probability"], 3)
        g["american_odds"] = probability_to_american(g["probability"])
    for i, g in enumerate(all_golfers):
        g["rank"] = i + 1

    golfers = all_golfers[:_MAX_GOLFERS]

    return {
        **_tournament_metadata(tourn_key, tourn_markets, earliest_commence, latest_resolution),
        "market_ids": market_ids,
        "market_sources": market_sources,
        "market_names": [m.name for m in tourn_markets],
        "golfers": golfers,
        "prop_markets": prop_markets_list,
        "_all_golfers": all_golfers,
        **({"overflow_outcomes": overflow_outcomes} if overflow_outcomes else {}),
    }


def _tournament_metadata(
    tourn_key: str,
    tourn_markets: list[FuturesMarket],
    earliest_commence: datetime | None,
    latest_resolution: datetime | None,
) -> dict:
    order_idx = TOURNAMENT_ORDER.index(tourn_key) if tourn_key in TOURNAMENT_ORDER else 50
    # The hand-maintained maps win, then the venue's own spelling, and only then
    # the slug. Re-casing the key is lossy (#7020) and every entry the maps have
    # gained for it — `hsbc_women_s_world_championship` among them — was this
    # same defect patched one tournament at a time.
    display_name = TOURNAMENT_DISPLAY_NAMES.get(tourn_key) or _TOUR_EVENT_DISPLAY_NAMES.get(tourn_key)
    if not display_name:
        display_name = _display_name_from_markets(tourn_key, tourn_markets) or tourn_key.replace("_", " ").title()
    is_tour_event = tourn_key not in TOURNAMENT_ORDER and not tourn_key.startswith("other_") and tourn_key != "other"

    if tourn_key.startswith("other_"):
        display_name = tourn_markets[0].name if tourn_markets else "Other"
        display_name = re.sub(r"\s*\?\s*$", "", display_name)
        order_idx = TOURNAMENT_ORDER.index("other") if "other" in TOURNAMENT_ORDER else 99

    if is_tour_event and latest_resolution:
        order_idx = 50

    is_womens = (
        bool(_WOMENS_RE.search(display_name))
        or any(_WOMENS_RE.search(m.name) for m in tourn_markets)
    )

    tour_name_for_classify = display_name
    if tourn_markets:
        tour_name_for_classify = tourn_markets[0].name
    market_ext_ids = [m.external_id for m in tourn_markets if m.external_id]
    # Scoped to Kalshi HERE, where `source` is known — `_classify_tour` never has to
    # infer a provider from the shape of an id it was handed.
    kalshi_ext_ids = [
        m.external_id
        for m in tourn_markets
        if m.external_id and getattr(m, "source", None) == "kalshi"
    ]
    market_metadata_tours = [
        m.market_metadata.get("tour")
        for m in tourn_markets
        if m.market_metadata and m.market_metadata.get("tour")
    ]
    tour = _classify_tour(
        tour_name_for_classify, tourn_key,
        tourn_key in MAJOR_TOURNAMENTS, is_womens,
        market_external_ids=market_ext_ids,
        market_metadata_tours=market_metadata_tours,
        kalshi_external_ids=kalshi_ext_ids,
    )

    return {
        "key": tourn_key,
        "name": display_name,
        "is_major": tourn_key in MAJOR_TOURNAMENTS,
        "is_tour_event": is_tour_event,
        "is_womens": is_womens,
        "tour": tour,
        # Same shape the upcoming-schedule serializer already uses: no tour, no label.
        "tour_label": TOUR_DISPLAY_NAMES.get(tour) if tour else None,
        "order": order_idx,
        "sort_date": latest_resolution.isoformat() if is_tour_event and latest_resolution else None,
        "commence_time": (
            earliest_commence.replace(second=0, microsecond=0).isoformat()
            if earliest_commence
            else None
        ),
        "resolution_date": latest_resolution.isoformat() if latest_resolution else None,
    }


def _promote_team_matchup_to_card(tournaments: list[dict]) -> int:
    """Lead a team match-play card with its two teams. (#7985)

    The withhold upstream takes the phantom individual field off the Presidents
    Cup card. This is what replaces it. The card component enters its cup
    renderer on `golfers.length === 2` and reads its hero from `golfers[0]`; it
    never reads `h2h_matchups`. So the event's real market — Kalshi's Team USA
    81.5% v Team World 14.5% — has to be moved into `golfers` to be rendered at
    all. Without this the fix trades "led by a golfer who is not in the event"
    for "a title with nothing under it", which is what CERT-3289 blocked.

    Runs after h2h matchups are attached (they are routed late) and before
    `_drop_contentless_team_cards`, so a card that gets its teams here is no
    longer contentless and survives on them.

    #8769: it used to fill only a card with NO golfers, on the reading that
    whatever golfers a cup card had were "a real field". A cup has no individual
    champion, so they never are. On production 2026-09-26 the live Presidents
    Cup card read "47.0% USA — Leader" over Matsuyama 21.5% · Kim 14.0% while
    International led on both venues. Polymarket's winner market is `USA` /
    `International` — one word each, so `_is_h2h_matchup` does not take it —
    and `_PROP_OUTCOME_RE`'s region arm drops `International` as a nationality
    prop, leaving `USA` alone at the head of Kalshi's points-leader field.
    The card had 14 entries, so it never became a cup, and the correct pair
    (Team International 49.5 v Team USA 42.5) sat in `h2h_matchups` unread.

    So on a team match-play card the team pair leads WHATEVER the card holds,
    and the individuals go: the cup renderer draws two sides and nothing under
    them. `select_team_side_matchup` only ever returns a pair whose two sides
    both name teams, so this still cannot put a person at the top of the card.
    Where there is no pair, a lone team side is taken off the card
    (`_strip_lone_team_side`) — one team with no opponent is never a hero.
    An existing winner field with both teams and overflow keeps its blend.
    Returns the number of cards led.
    """
    promoted = 0
    for t in tournaments:
        if not is_team_match_play_key(t.get("key")):
            continue
        field = t.get("golfers") or []
        if (
            t.get("overflow_outcomes")
            and len(field) == 2
            and all(is_team_side_name(row.get("name")) for row in field)
        ):
            # The winner pipeline already blended these sides with any Tie.
            continue
        matchup = select_team_side_matchup(t.get("h2h_matchups"))
        if not matchup:
            _strip_lone_team_side(t)
            continue

        # Shaped exactly like `_build_tournament_entry`'s golfers, because the
        # card, the feed serializer and the movers loop all read that shape and
        # a short entry would KeyError one of them. `movement_24h=None` is a
        # statement, not a placeholder: the h2h entry carries no 24h basis, and
        # None is how this payload already says "no movement to report" — it is
        # what keeps these two out of `biggest_movers`, where a team is not a
        # mover. `golfer_a` is the higher probability by `_build_h2h_entry`'s
        # own construction, so rank follows the list.
        sides = [
            {
                "name": matchup[slot]["name"],
                "probability": matchup[slot]["probability"],
                "movement_24h": None,
                "movement_is_dated": False,
                "sources": {matchup.get("source") or "unknown": matchup[slot]["probability"]},
                "source_mark": matchup[slot].get("source_mark")
                or no_source_mark("source_evidence_incomplete"),
                "opening_probability": None,
                "rank": rank,
            }
            for rank, slot in enumerate(("golfer_a", "golfer_b"), start=1)
        ]
        t["golfers"] = sides
        # The two teams ARE the whole field of a team match-play card. Keeping
        # `_all_golfers` in step matters because it is what the 132-entry field
        # in the filing was measured on.
        t["_all_golfers"] = list(sides)
        promoted += 1
        logger.info(
            "Golf #7985: leading team match-play card '%s' with %s %.1f%% v %s %.1f%%",
            t.get("name") or t.get("key"),
            sides[0]["name"], sides[0]["probability"] * 100,
            sides[1]["name"], sides[1]["probability"] * 100,
        )
    return promoted


def _strip_lone_team_side(t: dict) -> None:
    """Take a team side with no opponent off a team match-play card. (#8769)

    Reached only when the card has no team pair to lead with. A clean pair
    already in `golfers` (two DIFFERENT sides and nothing else) is left alone;
    anything else that names a side is a fragment of a team market whose other
    side was dropped upstream, and ranked beside players it reads as the
    leader of a field it is not in. Players are left where they were — what
    leads a cup card with no team market is #7985's question, not this one.
    """
    golfers = t.get("golfers") or []
    sides = {normalize_team_side_name(g.get("name")) for g in golfers if is_team_side_name(g.get("name"))}
    if not sides or (len(golfers) == 2 and len(sides) == 2):
        return
    kept = [g for g in golfers if not is_team_side_name(g.get("name"))]
    for rank, g in enumerate(kept, start=1):
        g["rank"] = rank
    t["golfers"] = kept
    t["_all_golfers"] = [
        g for g in t.get("_all_golfers", []) if not is_team_side_name(g.get("name"))
    ]
    logger.info(
        "Golf #8769: took %d lone team side(s) off team match-play card '%s'",
        len(golfers) - len(kept), t.get("name") or t.get("key"),
    )


def _drop_contentless_team_cards(tournaments: list[dict]) -> list[dict]:
    """Drop a team match-play card that ended up with nothing to show. (#7985)

    `_build_tournament_entry` lets a team match-play tournament through with no
    golfers, because its real market is an h2h matchup that is not attached
    until later. This is where that licence is paid back: once h2h matchups and
    props ARE attached, a card with no golfers, no matchups and no props is an
    empty card, and an empty card is worse than an absent one.

    Only ever removes a card this rule created — a tournament with golfers is
    untouched, and a non-team card never reached here empty in the first place.
    """
    kept: list[dict] = []
    for t in tournaments:
        if (
            is_team_match_play_key(t.get("key"))
            and not t.get("golfers")
            and not t.get("h2h_matchups")
            and not t.get("prop_markets")
        ):
            logger.info(
                "Golf: dropping team match-play card '%s' — no golfers, no h2h, no props",
                t.get("name") or t.get("key"),
            )
            continue
        kept.append(t)
    return kept


def _route_h2h_to_tournament(
    market, golfer_to_tournaments: dict[str, set[str]],
    tourn_by_commence: list[tuple[datetime, str]], schedule: list,
) -> str | None:
    """Route a head-to-head matchup market to its tournament."""
    valid_outcomes = [
        o for o in market.outcomes
        if o.current_probability is not None
        and o.name.strip().lower() not in ("yes", "no", "tie", "field", "other", "the field")
    ]
    if len(valid_outcomes) != 2:
        return None

    a, b = valid_outcomes
    a_key = _match_key(a.name)
    b_key = _match_key(b.name)
    if not a_key or not b_key:
        return None

    a_tourns = golfer_to_tournaments.get(a_key, set())
    b_tourns = golfer_to_tournaments.get(b_key, set())
    shared = a_tourns & b_tourns

    name_key = _normalize_tournament(market.name, schedule, market.external_id)
    if name_key != "other" and _WOMENS_RE.search(market.name):
        name_key = name_key + "_womens"

    if len(shared) == 1:
        return next(iter(shared))
    if len(shared) > 1:
        return name_key if name_key in shared else next(iter(shared))

    either = a_tourns | b_tourns
    if len(either) == 1:
        return next(iter(either))
    if name_key != "other":
        return name_key

    # commence_time fallback
    if not market.commence_time:
        return None
    m_ct = market.commence_time
    best_key = None
    best_delta = timedelta(days=4)
    for ct, tk in tourn_by_commence:
        delta = abs(ct - m_ct) if ct.tzinfo else abs(ct.replace(tzinfo=timezone.utc) - m_ct)
        if delta < best_delta:
            best_delta = delta
            best_key = tk
    return best_key


def _build_h2h_entry(market, tourn_key: str) -> dict:
    """Build a single H2H matchup dict from a market."""
    valid_outcomes = [
        o for o in market.outcomes
        if o.current_probability is not None
        and o.name.strip().lower() not in ("yes", "no", "tie", "field", "other", "the field")
    ]
    a, b = valid_outcomes[0], valid_outcomes[1]
    source = market.source or "unknown"
    source_label = "datagolf_model" if source == "datagolf" else source
    a_prob = float(a.current_probability)
    b_prob = float(b.current_probability)
    if b_prob > a_prob:
        a, b = b, a
        a_prob, b_prob = b_prob, a_prob

    return {
        "market_id": market.id,
        "source": source_label,
        "golfer_a": {
            "name": _normalize_golfer_name(a.name.strip()),
            "probability": round(a_prob, 3),
            "source_mark": quote_source_mark([{"key": source, "probability": a_prob}]),
        },
        "golfer_b": {
            "name": _normalize_golfer_name(b.name.strip()),
            "probability": round(b_prob, 3),
            "source_mark": quote_source_mark([{"key": source, "probability": b_prob}]),
        },
    }


_SCHEDULE_KEYS = {
    "masters": "masters_tournament",
    "us_open": "u_s_open",
    "the_open": "the_open_championship",
    "players": "the_players_championship",
}


def _schedule_for_tournament(key: str, schedule_by_key: dict[str, dict]) -> dict:
    return schedule_by_key.get(key) or schedule_by_key.get(_SCHEDULE_KEYS.get(key, "")) or {}


def _enrich_with_schedule(
    tournaments: list[dict], schedule_by_key: dict[str, dict],
) -> None:
    """Enrich tournaments with DataGolf schedule data (venue, dates, etc.)."""
    for t in tournaments:
        t["slug"] = _clean_slug(t["name"])
        sched = _schedule_for_tournament(t["key"], schedule_by_key)
        if sched:
            t["venue"] = sched.get("venue") or t.get("venue") or None
            t["location"] = sched.get("location") or None
            if not t.get("winner_market_id"):
                t["schedule_status"] = sched.get("status") or None
                # #9212: ESPN's champion for a tournament it calls final.
                t["champion"] = sched.get("champion") or None
                _name_champion_as_the_card_does(t)
            if sched.get("start_date"):
                t["start_date"] = sched["start_date"]
            if sched.get("end_date"):
                # Preserve any non-midnight actual close timestamp before #1077
                # normalizes `resolution_date` to the DataGolf schedule date, so
                # `_load_golf_expectation_context` covers the full final round
                # while still excluding post-close readings.
                if t.get("resolution_date") and "actual_resolution_date" not in t:
                    t["actual_resolution_date"] = t["resolution_date"]
                t["end_date"] = sched["end_date"]
                # #1077: normalize resolution_date to the DataGolf tournament
                # end_date. As shipped, resolution_date carried the Kalshi
                # close-time artifact (gotcha #14), which diverges wildly across
                # surfaces for the same tournament (The Open 2026: Kalshi Aug-2,
                # detail-header Aug-16, real dates Jul-16–19). Once a real
                # schedule end_date exists it is the ground truth, so all
                # surfaces key the same date and resolution_date stops being a
                # latent countdown/header footgun.
                t["resolution_date"] = sched["end_date"]


# #8139 — the standing competition a golf tournament key belongs to. ASSIGNED.
#
# Never derived from the key's text. `ryder_cup` -> `ryder-cup` reads as a pure
# format translation right up until you run it on `us_open`: golf has one and
# tennis has one, and `majors_calendar.yaml` deliberately refuses the `us-open`
# alias for that exact reason ("an ambiguous alias that silently picks a winner
# is the inference this register exists to refuse"). Same doctrine as
# `competition_identity.py`, which asserts its own absence of inference in a
# test: a wrong assignment is one wrong line, visible in a diff, fixable by
# anyone; a wrong rule is subtly wrong everywhere at once and belongs to nobody.
_TOURN_TO_COMPETITION_SLUG = {
    "ryder_cup": "ryder-cup",
    "masters": "the-masters",
    "the_open": "the-open-championship",
}


def _fill_dates_from_calendar(tournaments: list[dict], now: datetime) -> None:
    """Give a dateless tournament the horizon calendar's next edition. #8139.

    DataGolf's schedule is the current season, so a tournament whose next
    edition is in a LATER season has no row there and `_enrich_with_schedule`
    leaves it with `start_date: null`. The Ryder Cup is the standing case: it is
    biennial and lands in odd years, so it is off the DataGolf schedule for ~51
    weeks out of every 104, and the card could say nothing at all about when it
    is. `majors_calendar.yaml` already carries the answer (2027-09-17 ->
    2027-09-19, ASSIGNED, with a venue note) and is already the horizon
    sentinel's source of truth for exactly this question.

    Three properties, each of which is the reason for one line below:

    1. **It fills, it never overrules.** A row that already has either date
       keeps both. DataGolf is the live schedule and outranks a roadmap file.
    2. **It cannot revive anything.** This runs AFTER `_filter_stale_tournaments`,
       so a row the row's own signals call finished is already gone and can
       never be stamped back to life by a future calendar date. `next_edition`
       is independently incapable of returning a finished edition, so the
       ordering and the source agree rather than one covering for the other.
    3. **It cannot cross a sport.** The register row's `domain` must read
       `golf`. Without it the map is the only thing standing between a golf card
       and a tennis competition that shares a name — the precise collision the
       register's own comment refuses to encode as an alias.

    `resolution_date` and `commence_time` are left exactly as they were: the
    first is the market's real resolution and the second is a capture stamp, and
    neither becomes truer for the calendar knowing a date of play (#1077's
    normalization is the DataGolf path's, where a live schedule earns it).

    `date_confidence` travels WITH the dates. Most far-future rows in the
    calendar are `approximate` — "the sport's conventional window, refine when
    set" — and a producer that drops that attestation on the floor has laundered
    a roadmap estimate into a fact nobody downstream can question. No renderer
    reads it today; it is served so that one can.
    """
    for t in tournaments:
        if t.get("start_date") or t.get("end_date"):
            continue
        slug = _TOURN_TO_COMPETITION_SLUG.get(t.get("key") or "")
        if not slug:
            continue
        row = resolve_competition(slug)
        if not row or str(row.get("domain") or "").strip().lower() != "golf":
            continue
        entry = next_edition(slug, now)
        if not entry:
            continue
        start = _as_utc_date(entry.get("start"))
        if not start:
            continue
        end = _as_utc_date(entry.get("end")) or start
        t["start_date"] = f"{start.isoformat()}T00:00:00+00:00"
        t["end_date"] = f"{end.isoformat()}T00:00:00+00:00"
        t["date_confidence"] = entry.get("date_confidence")


# #8591 — ESPN's LPGA season calendar, for the cards DataGolf cannot date.
# DataGolf's schedule has no LPGA, so an LPGA card never meets a schedule row and
# the hub fell back to its earliest market commence: the NW Arkansas Championship
# (Sep 25-27) was dated "Mon, Sep 21", the day its market opened. ESPN's lpga
# scoreboard carries the whole season in `leagues[0].calendar` (32 events).
# Its own cache, hourly like the DataGolf schedule; a dark ESPN retries sooner.
_espn_lpga_calendar_cache: dict = {"data": None, "ts": 0, "ttl": 0}
_ESPN_LPGA_CALENDAR_TTL = 3600
_ESPN_LPGA_CALENDAR_DARK_RETRY = 300

# Words that name no particular event. What is left of a card's key after these
# (`nw_arkansas_championship_womens` -> {nw, arkansas}) must ALL appear in ESPN's
# label ("Walmart NW Arkansas Championship pres. by P&G").
_LPGA_GENERIC_TOKENS = frozenset({
    "lpga", "women", "womens", "ladies", "championship", "open", "classic",
    "tournament", "tour", "golf", "the", "of", "at", "by", "and", "pres", "presented",
})
# ESPN's start must sit inside [market opened - 3d, market resolves + 3d]. With
# only one bound known, the other is 120 days away.
_LPGA_CALENDAR_SLACK = timedelta(days=3)
_LPGA_CALENDAR_HORIZON = timedelta(days=120)


async def _get_espn_lpga_calendar() -> list[dict]:
    """ESPN's LPGA season calendar (1-hour cache). `[]` when ESPN is dark."""
    now_ts = time.time()
    cache = _espn_lpga_calendar_cache
    if cache["data"] is not None and (now_ts - cache["ts"]) < cache["ttl"]:
        return cache["data"]

    from app.services.espn_api import ESPNAPIService

    service = ESPNAPIService(timeout=3.0, rate_limit_delay=0.0)
    try:
        calendar = await service.get_golf_calendar("lpga")
    finally:
        await service.close()
    cache["data"] = calendar or []
    cache["ts"] = now_ts
    cache["ttl"] = _ESPN_LPGA_CALENDAR_TTL if calendar is not None else _ESPN_LPGA_CALENDAR_DARK_RETRY
    return cache["data"]


def _lpga_name_tokens(text: str) -> set[str]:
    text = text.lower().replace("'", "").replace("\u2019", "")
    return {w for w in re.findall(r"[a-z0-9]+", text) if len(w) >= 2 and not w.isdigit()}


def _fill_dates_from_espn_lpga_calendar(
    tournaments: list[dict], calendar: list[dict], now: datetime | None = None,
) -> None:
    """Give a dateless women's card its dates from ESPN's LPGA calendar. #8591.

    Same contract as `_fill_dates_from_calendar`, and called at the same point
    (after the stale filter, so a date can never revive a finished row):

    1. **It fills, it never overrules.** A row with either date keeps both.
    2. **Name AND dates must agree, and only one entry may.** Every distinctive
       word of the card's key must be in ESPN's label, ESPN's start must fall in
       the card's own market window, and exactly one calendar entry may pass
       both. Two candidates or none leave the row as it was.
    3. **It never moves a key.** LPGA is deliberately NOT added to the schedule
       `_normalize_tournament` matches against, where a fuzzy LPGA row could pull
       a card onto a new key (and a new URL) or cross a men's event.

    `resolution_date` and `commence_time` stay as they were, as in #8139.

    #9596 — two ways a real LPGA card missed its row, both on the LOTTE
    Championship (played Oct 1-4, 2026), which `/sports` then called LIVE on price
    movement two days before round 1:

    * **The card is LPGA by its tour, not only by its name.** "LOTTE Championship
      presented by Hoakalei" carries no women's word, so `is_womens` reads False,
      while `_classify_tour` already filed it `lpga` off its Kalshi ticker.
    * **A market served now opened no later than now.** A Kalshi `commence_time`
      is often the market's CLOSE (gotcha #14): LOTTE's read 2026-10-18, the same
      as its resolution, which put the window's floor two weeks after round 1.
      With `now` given, a commence in the future is capped at today.
    """
    today = now.date() if now else None
    for t in tournaments:
        if t.get("start_date") or t.get("end_date"):
            continue
        if not (t.get("is_womens") or t.get("tour") == "lpga"):
            continue
        wanted = _lpga_name_tokens((t.get("key") or "").replace("_", " ")) - _LPGA_GENERIC_TOKENS
        if not wanted:
            continue
        opened = _as_utc_date(t.get("commence_time"))
        if opened is not None and today is not None and opened > today:
            opened = today
        resolves = _as_utc_date(t.get("resolution_date"))
        if opened is None and resolves is None:
            continue
        lo = opened - _LPGA_CALENDAR_SLACK if opened else resolves - _LPGA_CALENDAR_HORIZON
        hi = resolves + _LPGA_CALENDAR_SLACK if resolves else opened + _LPGA_CALENDAR_HORIZON
        matches = []
        for entry in calendar:
            start = _as_utc_date(entry.get("start"))
            if start is None or not (lo <= start <= hi):
                continue
            if not wanted <= _lpga_name_tokens(entry.get("name") or ""):
                continue
            matches.append((start, entry))
        if len(matches) != 1:
            continue
        start, entry = matches[0]
        end = _as_utc_date(entry.get("end")) or start
        if end < start:
            continue
        t["start_date"] = f"{start.isoformat()}T00:00:00+00:00"
        t["end_date"] = f"{end.isoformat()}T00:00:00+00:00"


def _filter_stale_tournaments(tournaments: list[dict], now: datetime) -> list[dict]:
    """Remove completed or stale tournaments based on schedule/date signals."""
    now_date = now.date()
    filtered = []
    for t in tournaments:
        if t.get("schedule_status") == "completed" and not t.get("winner_market_id"):
            continue
        end_date_str = t.get("end_date")
        if end_date_str:
            try:
                if datetime.fromisoformat(end_date_str).date() < now_date - timedelta(days=1):
                    continue
            except (ValueError, TypeError):
                pass
        elif t.get("start_date"):
            try:
                if datetime.fromisoformat(t["start_date"]).date() < now_date - timedelta(days=7):
                    continue
            except (ValueError, TypeError):
                pass
        elif t.get("resolution_date"):
            try:
                if datetime.fromisoformat(t["resolution_date"]).date() < now_date - timedelta(days=7):
                    continue
            except (ValueError, TypeError):
                pass
        filtered.append(t)
    return filtered


# How many upcoming tournaments the golf page names. The DataGolf schedule runs to
# the end of the season, so this bounds the DISPLAY, not the data.
_MAX_UPCOMING = 10


def _upcoming_from_schedule(
    schedule: list[dict] | None,
    now: datetime,
    limit: int = _MAX_UPCOMING,
) -> list[dict]:
    """Name the tournaments that have not started yet, soonest first.

    UX-P169. This section used to be built from the `events` table filtered to
    `Sport.key ILIKE 'golf_%'`. Golf has SIX rows there in all of history, every
    one of them `closed`, and they are props and mis-ingests, not tournaments:
    "Hole-in-One vs Arnold Palmer Invitational", "U.S. Team Captain vs 2027 Ryder
    Cup", and a Philippine BASKETBALL game (Phoenix Fuel Masters vs Timplados
    Hotshots). So the section could only ever render nothing — which is what a
    reader saw — or, if one of those rows had ever been in the future, nonsense.

    The DataGolf schedule is the authority for what is coming, and it was already
    loaded here and already serialized into the same payload as `pga_schedule`.

    ⚠️ The schedule arrives GROUPED BY TOUR, not in date order. Fed through
    unsorted a reader reads Sep, Oct, Nov, Dec, then Sep again. The sort is the
    load-bearing line in this function, not a tidy-up.
    """
    if not schedule:
        return []

    dated: list[tuple[datetime, dict]] = []
    for entry in schedule:
        raw_start = entry.get("start_date")
        if not raw_start:
            continue
        try:
            start = datetime.fromisoformat(raw_start)
        except (TypeError, ValueError):
            continue
        if start.tzinfo is None:
            start = start.replace(tzinfo=timezone.utc)
        if start <= now:
            continue
        tour_key = _datagolf_tour_to_key(entry.get("tour"))
        dated.append((
            start,
            {
                "key": entry.get("key"),
                "name": entry.get("name"),
                "start_date": entry.get("start_date"),
                "end_date": entry.get("end_date"),
                "venue": entry.get("venue") or None,
                "location": entry.get("location") or None,
                "tour": tour_key,
                "tour_label": TOUR_DISPLAY_NAMES.get(tour_key) if tour_key else None,
            },
        ))

    dated.sort(key=lambda pair: pair[0])
    return [item for _, item in dated[:limit]]


#: The one key `GET /api/golf` serves its card from, written hourly by
#: `app.tasks.precompute_category_pages._precompute_golf` with a 7,200 s TTL.
#: Named (UX-P270) because a SECOND reader now exists: the progression table
#: takes this payload as the authority for the win column, so that the two
#: numbers a user sees on `/categories/golf` come from the same bytes. A reader
#: that hardcoded the string could drift from the writer and fail silently open,
#: which reads as "the fix did nothing" rather than as an error.
GOLF_CATEGORY_CACHE_KEY = "bainluck:category:golf"

# A venue close can follow the final putt by weeks. It identifies the
# edition, while an explicit outcome grade establishes the result.
_GOLF_WINNER_CLOSE_GRACE = timedelta(days=21)


#: #12740 — how long before the first tee a reading may have last stood and
#: still be "the reading in force". Retention merges equal-price runs into their
#: first row and extends ``valid_until``, so a price that simply did not move is
#: covered by this window through ``valid_until``; a source that had gone quiet
#: for days before the start is not a pregame number, it is an old one.
PREGAME_READING_MAX_AGE = timedelta(hours=48)

_PREGAME_AS_OF_SQL = text(
    """
    SELECT o.outcome_id, snap.probability, snap.yes_bid, snap.yes_ask
      FROM unnest(CAST(:outcome_ids AS integer[])) AS o(outcome_id)
      CROSS JOIN LATERAL (
            SELECT s.probability, s.yes_bid, s.yes_ask
              FROM futures_odds_snapshots s
             WHERE s.outcome_id = o.outcome_id
               AND s.captured_at < :cutoff
               AND COALESCE(s.valid_until, s.captured_at) >= :floor
             ORDER BY s.captured_at DESC
             LIMIT 1
           ) AS snap
    """
)


class _AsOfOutcome:
    """An outcome priced at the reading in force at the cutoff (#12740).

    Delegates everything to the real row except the price fields the pipeline
    reads (`current_probability` and the book the placeholder rule checks) and
    the fields that would leak the present into the past (movement, opening,
    result). No reading at the cutoff means no price, so the pipeline skips it
    exactly as it skips an unpriced outcome today.
    """

    def __init__(self, real, snap):
        self._real = real
        self.current_probability = None if snap is None else snap[0]
        self.current_yes_bid = None if snap is None else snap[1]
        self.current_yes_ask = None if snap is None else snap[2]
        self.opening_probability = None
        self.probability_change_24h = None
        self.is_winner = None
        self.resolution_source = None

    def __getattr__(self, name):
        return getattr(self._real, name)


class _AsOfMarket:
    """A market whose outcomes are `_AsOfOutcome`s; everything else is the real row."""

    def __init__(self, real, snaps: dict):
        self._real = real
        self.outcomes = [_AsOfOutcome(o, snaps.get(o.id)) for o in real.outcomes]

    def __getattr__(self, name):
        return getattr(self._real, name)


def _pregame_cutoff(tourn: dict, tourn_markets: list, redis_client) -> tuple[datetime | None, str | None]:
    """The first tee for this tournament, and how it was known.

    ``first_play``: the first in-play poll that saw round 1 under way (#12782),
    the earliest across this tournament's DataGolf events. ``start_date``: the
    fallback, midnight UTC of the start date — honest "before the tournament
    day", just earlier. Neither: no cutoff, so no Pregame.
    """
    from app.utils.golf_first_play import read_first_play

    seen: list[datetime] = []
    if redis_client is not None:
        for market in tourn_markets:
            parsed = parse_datagolf_id(getattr(market, "external_id", None))
            if parsed is not None:
                moment = read_first_play(redis_client, parsed.tour, parsed.event_id)
                if moment is not None:
                    seen.append(moment)
    if seen:
        return min(seen), "first_play"
    raw = tourn.get("start_date")
    if raw:
        try:
            start = datetime.fromisoformat(str(raw)[:10]).replace(tzinfo=timezone.utc)
        except ValueError:
            return None, None
        return start, "start_date"
    return None, None


async def _attach_pregame(db, tournaments: list[dict], tournament_markets: dict, now: datetime) -> None:
    """Serve each golfer's pregame probability and mark at the tournament cutoff.

    #12740. "Pregame" used to be the first reading ever stored, which can be
    weeks early or, for a market picked up late, mid-tournament. It is now the
    same blend as the live number, computed over each outcome's reading in
    force at the first tee (`_AsOfMarket` through `_build_one_tournament`), so
    Pregame and Now are comparable.

    Empty, never a guess: before the cutoff (the tournament has not started,
    and its current number IS its pregame number), and for a golfer no source
    priced before the cutoff.
    """
    try:
        from app.tasks.redis_state import get_redis_client

        redis_client = get_redis_client()
    except Exception:  # noqa: BLE001 — the fallback cutoff still works without Redis
        redis_client = None

    for tourn in tournaments:
        for golfer in (tourn.get("_all_golfers") or []) + (tourn.get("golfers") or []):
            golfer["pregame_probability"] = None
            golfer["pregame_source_mark"] = None
        tourn["pregame_as_of"] = None
        tourn["pregame_cutoff_basis"] = None

        tourn_markets = tournament_markets.get(tourn.get("key")) or []
        if not tourn_markets:
            continue
        cutoff, basis = _pregame_cutoff(tourn, tourn_markets, redis_client)
        if cutoff is None or cutoff > now:
            continue
        if basis and basis != "start_date":
            # #16939: Keep a recorded play start available to the recap even
            # when no pre-start reading exists yet, while keeping pregame blank.
            tourn["pregame_as_of"] = cutoff.isoformat()
            tourn["pregame_cutoff_basis"] = basis
        outcome_ids = [o.id for m in tourn_markets for o in m.outcomes]
        if not outcome_ids:
            continue
        rows = await db.execute(
            _PREGAME_AS_OF_SQL,
            {"outcome_ids": outcome_ids, "cutoff": cutoff, "floor": cutoff - PREGAME_READING_MAX_AGE},
        )
        snaps = {
            r.outcome_id: (
                float(r.probability) if r.probability is not None else None,
                float(r.yes_bid) if r.yes_bid is not None else None,
                float(r.yes_ask) if r.yes_ask is not None else None,
            )
            for r in rows
        }
        if not snaps:
            continue
        as_of = _build_one_tournament(
            tourn.get("key"), [_AsOfMarket(m, snaps) for m in tourn_markets], {},
        )
        if not as_of:
            continue
        # Two players who share a base name each keep their OWN first-tee number.
        # Both builds above ran over the same markets, so a namesake row carries
        # the same DataGolf id (or the same exact spelling) in each of them.
        colliding_bases, _colliding_canons = _colliding_player_keys_for_markets(tourn_markets)

        def _pregame_key(row: dict) -> str:
            base = _match_key(row.get("name") or "")
            if not base or base not in colliding_bases:
                return base
            row_dg = row.get("dg_id")
            if isinstance(row_dg, int) and not isinstance(row_dg, bool):
                return f"dg:{row_dg}"
            return _canonical_player_key(row.get("name") or "")

        pregame_by_key: dict[str, tuple[float, dict]] = {}
        for g in (as_of.get("_all_golfers") or as_of.get("golfers") or []):
            key = _pregame_key(g)
            if key and g.get("probability") is not None:
                pregame_by_key[key] = (
                    round(float(g["probability"]), 4),
                    g["source_mark"],
                )
        for golfer in (tourn.get("_all_golfers") or []) + (tourn.get("golfers") or []):
            pregame = pregame_by_key.get(_pregame_key(golfer))
            if pregame is not None:
                golfer["pregame_probability"], golfer["pregame_source_mark"] = pregame
        tourn["pregame_as_of"] = cutoff.isoformat()
        tourn["pregame_cutoff_basis"] = basis


def _build_one_tournament(tourn_key: str, tourn_markets: list, prob_24h_ago: dict) -> dict | None:
    """One tournament's entry from its markets: the cross-source aggregation.

    Lifted out of :func:`get_golf` unchanged (#12740) so the same pipeline can
    run a second time over AS-OF copies of the markets (each outcome priced at
    the reading in force at the first tee) to produce the "Pregame" number. One
    pipeline for both numbers is what keeps Pregame and Now comparable: the
    placeholder rule, the per-market rescale and the field normalization apply
    to both exactly the same way.
    """
    golfer_data: dict[str, dict] = {}
    prop_markets_list: list[dict] = []
    market_ids = []
    market_sources = []
    earliest_commence = None
    latest_resolution = None
    team_format_withheld = 0
    winner_field_exclusive = True
    winner_field_complete = True

    source_best, dedup_candidates = _dedup_winner_markets(tourn_key, tourn_markets)
    colliding_base_keys, colliding_canonical_keys = _colliding_player_keys_for_markets(tourn_markets)

    for market in tourn_markets:
        market_ids.append(market.id)
        market_sources.append(market.source or "unknown")
        source = market.source or "unknown"
        source_label = "datagolf_model" if source == "datagolf" else source

        if market.commence_time:
            if earliest_commence is None or market.commence_time < earliest_commence:
                earliest_commence = market.commence_time
        if market.resolution_date:
            if latest_resolution is None or market.resolution_date > latest_resolution:
                latest_resolution = market.resolution_date

        if market.id in dedup_candidates and market.id != source_best.get(source):
            continue

        # #7985: the rows the mint guard was too late for. A team match-play
        # event has no cut and no individual champion, so our own
        # `datagolf:…:{win,top_5,top_10,top_20,make_cut}` markets for it are
        # answers to questions it cannot be asked. Withheld here rather than
        # left to rank, because the aggregation below cannot tell a phantom
        # 6.1% from a real one — it ranked Jackson Koivun to the top of the
        # Presidents Cup card out of a 132-player field for a 24-player
        # event. `withhold_individual_market` can only reach markets we
        # minted; Kalshi's Team USA v Team World on the same card is out of
        # its reach by construction.
        #
        # Placed AFTER the commence/resolution harvest above on purpose: the
        # withheld rows still date the card, so the guard changes what the
        # card SAYS without changing when it thinks the event is.
        if withhold_individual_market(tourn_key, source, market.external_id):
            team_format_withheld += 1
            continue

        # Per-golfer binary markets: drop the winner-field fragments, but
        # surface NON-winner yes/no questions (playoff, hole-in-one,
        # first-time winner, albatross, record-low-round) as single-prob
        # props instead of dropping them entirely (#952).
        if len(market.outcomes) <= 2:
            outcome_names = {o.name.strip().lower() for o in market.outcomes if o.name}
            if outcome_names & {"yes", "no"}:
                if _NON_WINNER_MARKET_RE.search(market.name):
                    prop = _extract_yes_no_prop(market, source_label)
                    if prop:
                        prop_markets_list.append(prop)
                continue

        # Skip participation/field markets (prob sum >> 1) — EXCEPT Kalshi
        # tournament-WINNER fields, which are independent per-golfer binaries
        # that also sum >100% (gotcha #23); those get renormalized to a real
        # field instead of dropped (#926). Markets summing <=1.5 are unchanged.
        #
        # #4402: and the market's own `mutually_exclusive` flag goes with it. A
        # name saying "win" does not mean one winner — "Golfers to win a PGA Tour
        # Major in 2027" has four — and scaling a four-winner field to sum 1.0 put
        # Scheffler on the Discover hero at 6% against Kalshi's 56.5%.
        outcome_prob_sum = sum(
            float(o.current_probability)
            for o in market.outcomes
            if o.current_probability is not None
        )
        renorm_factor = _golf_winner_renorm_factor(
            market.name,
            len(market.outcomes),
            outcome_prob_sum,
            # `getattr`, not attribute access: this route's own fixtures build
            # markets as `SimpleNamespace` and three suites' worth of them predate
            # the column. Missing reads as UNKNOWN, which is the pre-#4402 path —
            # the same graceful degradation the default encodes. A test asserts
            # `FuturesMarket` really has the column, so this can never quietly
            # become a permanent `None` through a rename.
            mutually_exclusive=getattr(market, "mutually_exclusive", None),
        )
        if renorm_factor is None:
            continue

        # #9357: the full-field sum above is the GATE (it refuses non-exclusive
        # and participation fields) and stays exactly as it was. The SCALE is not:
        # a field that passed as one-winner is rescaled by the sum of the legs this
        # loop will actually aggregate. Kalshi's Dunhill Links Winner carried 21
        # bid legs (sum 0.636) under 133 withheld ask-only offers (full sum 6.861),
        # so 1/6.861 printed Fleetwood's traded 12.5% as 1.8%. Bounded both ways:
        # the result is never below the old factor and never above 1.0, so no leg
        # is ever lifted past its own quote (CERT-450's concern is inflation, and
        # survivors at or under 1.5 are used as-is, as every other field is).
        if renorm_factor < 1.0:
            aggregated_prob_sum = sum(
                float(o.current_probability)
                for o in market.outcomes
                if o.current_probability is not None
                and not _is_placeholder_price(o, source)
            )
            traded_factor = _golf_winner_renorm_factor(
                market.name,
                len(market.outcomes),
                aggregated_prob_sum,
                mutually_exclusive=getattr(market, "mutually_exclusive", None),
            )
            if traded_factor is not None:
                renorm_factor = min(1.0, max(renorm_factor, traded_factor))

        # Non-winner markets go to props
        if _NON_WINNER_MARKET_RE.search(market.name):
            prop = _extract_prop_market(market, source_label)
            if prop:
                prop_markets_list.append(prop)
            continue

        # #9766: a board whose ~24h-ago column is not a field has no basis. Read
        # over the legs the loop below aggregates, so withheld offers weigh on
        # neither side.
        market_basis = prob_24h_ago
        basis_legs = [
            (float(o.current_probability), prob_24h_ago[o.id])
            for o in market.outcomes
            if o.current_probability is not None
            and o.id in prob_24h_ago
            and not _is_placeholder_price(o, source)
        ]
        if _basis_column_is_not_a_field(basis_legs):
            market_basis = {}
            logger.info(
                "Golf #9766: refused the 24h basis of '%s' (market %s): %d legs "
                "summed %.3f then, %.3f now",
                market.name, getattr(market, "id", None), len(basis_legs),
                sum(b for _, b in basis_legs), sum(c for c, _ in basis_legs),
            )

        # Aggregate winner outcomes
        team_match_play = _is_three_way_team_winner(market)
        winner_field_exclusive &= getattr(market, "mutually_exclusive", None) is True
        winner_field_complete &= all(
            o.current_probability is not None and not _is_placeholder_price(o, source)
            and (
                not _PROP_OUTCOME_RE.search(o.name)
                or (team_match_play and is_team_side_name(o.name))
            )
            for o in market.outcomes
        )
        withheld = 0
        for outcome in market.outcomes:
            if outcome.current_probability is None:
                continue
            # Skip placeholder prices before any renormalization — an untraded
            # Kalshi mid, any source's empty book (UX-P070), or a price that is
            # merely this outcome's own unaccepted ask (CERT-450). The scale
            # applied here comes from the survivors' own sum (#9357, above), but
            # only ever downward: survivors summing <= 1.5 are used as-is, so
            # four 10% quotes stay four 10% quotes and never become four 25%
            # "forecasts". Scaling by the FULL field's sum, as this used to, let
            # withheld offers deflate every real quote beside them.
            if _is_placeholder_price(outcome, source):
                withheld += 1
                continue
            _aggregate_golfer_outcome(
                outcome, source_label, golfer_data, market_basis,
                prob_scale=renorm_factor,
                include_overflow=getattr(market, "mutually_exclusive", None) is True,
                market=market,
                team_match_play=team_match_play,
                colliding_base_keys=colliding_base_keys,
                colliding_canonical_keys=colliding_canonical_keys,
            )
        if withheld:
            logger.debug(
                "Golf: withheld %d placeholder-priced outcome(s) from field '%s' "
                "(market %s)",
                withheld, market.name, getattr(market, "id", None),
            )

    if team_format_withheld:
        logger.info(
            "Golf #7985: withheld %d minted individual stroke-play market(s) "
            "from team match-play tournament '%s'",
            team_format_withheld, tourn_key,
        )

    entry = _build_tournament_entry(
        tourn_key, tourn_markets, golfer_data, prop_markets_list,
        market_ids, market_sources, earliest_commence, latest_resolution,
        mutually_exclusive=winner_field_exclusive, field_complete=winner_field_complete,
    )
    if entry is not None:
        live_meta = extract_live_metadata_from_markets(tourn_markets)
        if live_meta:
            entry["_live_metadata"] = live_meta
    return entry


def _strip_internal_category_flags(payload: dict) -> dict:
    """Remove internal-only routing flags before serializing GET /api/golf."""
    for tournament in payload.get("tournaments") or ():
        if isinstance(tournament, dict):
            tournament.pop("_authoritative_field_applied", None)
            tournament.pop("_live_metadata", None)
    current_event = payload.get("current_event")
    if isinstance(current_event, dict):
        current_event.pop("_authoritative_field_applied", None)
        current_event.pop("_live_metadata", None)
    return payload


@router.get("")
async def get_golf_cached(
    db: AsyncSession = Depends(get_db),
):
    """Return golf data (Redis-cached to avoid OOM on 512MB dyno).

    Every payload this route serves is stamped with a per-tournament win receipt
    (UX-P271 / CERT-746) so the progression table can bind its Win column to the
    exact snapshot the caller is looking at. This response is HTTP-cacheable for
    `max-age=300, stale-while-revalidate=60`, so "the card the browser is holding"
    and "the card Redis holds now" are genuinely different objects, and the receipt
    is what lets the other endpoint tell them apart.

    Stamping is a pure function of the bytes being served, so it is applied on the
    cache-hit path too: an unstamped payload left over from a previous deploy still
    reaches the client with a usable receipt.
    """
    import json as _json
    from app.tasks.redis_state import get_async_redis_client
    from app.utils.golf_card_snapshot import SNAPSHOT_TTL_S, stamp_card_payload

    try:
        rc = get_async_redis_client()
        cached = await rc.get(GOLF_CATEGORY_CACHE_KEY)
        await rc.aclose()
        if cached:
            payload = _strip_internal_category_flags(_json.loads(cached))
            # No re-registration on a hit: the writer registered these bytes, and a
            # receipt recomputed from the served payload resolves against them.
            stamp_card_payload(payload)
            return payload
    except Exception:
        pass

    payload = _strip_internal_category_flags(await get_golf(db))

    # Cache-miss rebuild. These bytes were never written to the card key, so
    # nothing else will ever register them — but they are about to be served, and
    # a served card that cannot be bound to is the defect this ships against.
    try:
        rc = get_async_redis_client()
        try:
            for key, body in stamp_card_payload(payload):
                await rc.set(key, body, ex=SNAPSHOT_TTL_S)
        finally:
            await rc.aclose()
    except Exception:
        # Registration is best-effort: an unbindable receipt degrades to the
        # echo-and-converge path, never to a failed page.
        logger.debug("golf card snapshot registration failed", exc_info=True)

    return payload


async def get_golf(
    db: AsyncSession = Depends(get_db),
):
    """Get golf tournament futures with aggregated odds across sources."""
    now = datetime.now(timezone.utc)

    # Fixed predicates let PostgreSQL use the partial golf indexes even if a
    # prepared statement switches to a generic plan.
    golf_query = (
        select(FuturesMarket)
        .options(selectinload(FuturesMarket.outcomes))
        .where(
            or_(
                FuturesMarket.external_id.ilike(literal("golf_%", literal_execute=True)),
                FuturesMarket.llm_sport_category == literal("golf", literal_execute=True),
            ),
        )
    )
    query = golf_query.where(FuturesMarket.status == "open")
    result = await db.execute(query)
    markets_by_id = {market.id: market for market in result.scalars().unique().all()}
    graded_query = golf_query.where(
        FuturesMarket.status == "resolved",
        FuturesMarket.mutually_exclusive.is_(True),
        FuturesMarket.outcomes.any(FuturesOutcome.is_winner.is_(True)),
    )
    recent = now - timedelta(days=7)
    # Keep both graded reads separate from the open listing. A dated grade can
    # use the settlement index. An undated grade uses the existing golf identity
    # indexes, then checks the venue close and the stored winner.
    dated_grade_query = graded_query.where(FuturesMarket.settled_at >= recent)
    undated_grade_query = graded_query.where(
        FuturesMarket.settled_at.is_(None),
        FuturesMarket.resolution_date.between(recent, now + _GOLF_WINNER_CLOSE_GRACE),
    )
    # A market can settle after the open read. Prefer the freshly graded row.
    for grade_query in (dated_grade_query, undated_grade_query):
        graded = await db.execute(grade_query.execution_options(populate_existing=True))
        markets_by_id.update((market.id, market) for market in graded.scalars().unique().all())
    markets_all = [market for market in markets_by_id.values() if _is_golf_market(market)]
    # UX-P168. The name-side gate above cannot see a market whose title is
    # domain-neutral and whose FIELD is another sport — "Asia Masters 2026 Winner"
    # was served as a PGA Tour golf tournament over four League of Legends teams.
    # This is the only golf path that eager-loads `outcomes` (the `selectinload`
    # above), so it is the only one that can ask.
    markets_all = drop_foreign_field_markets(markets_all)

    # Split H2H matchups from winner markets
    h2h_markets_raw: list = []
    markets: list = []
    for m in markets_all:
        if getattr(m, "status", "open") == "open" and _is_h2h_matchup(m):
            h2h_markets_raw.append(m)
        else:
            markets.append(m)
    logger.info(
        "Golf endpoint: %d markets after filtering (%d h2h matchups)",
        len(markets), len(h2h_markets_raw),
    )

    # 24h movement snapshots
    all_outcome_ids = []
    for market in markets:
        if getattr(market, "status", "open") != "open":
            continue
        for outcome in market.outcomes:
            if outcome.current_probability is not None:
                all_outcome_ids.append(outcome.id)
    prob_24h_ago = await _fetch_24h_snapshots(db, all_outcome_ids, now)
    logger.info("Golf endpoint: found 24h-ago snapshots for %d/%d outcomes",
                len(prob_24h_ago), len(all_outcome_ids))

    # DataGolf schedule
    schedule = await _get_golf_schedule()
    schedule_by_key: dict[str, dict] = {}
    for s_event in schedule:
        key = s_event.get("key", "other")
        if key != "other" and key not in schedule_by_key:
            schedule_by_key[key] = s_event

    # Group markets by tournament
    tournament_markets: dict[str, list] = defaultdict(list)
    for market in markets:
        tournament_key = _normalize_tournament(market.name, schedule, market.external_id)
        if tournament_key == "other":
            tournament_markets[f"other_{market.id}"].append(market)
        else:
            if _WOMENS_RE.search(market.name):
                tournament_key = tournament_key + "_womens"
            tournament_markets[tournament_key].append(market)
    tournament_markets, folded_key_aliases = _fold_sponsor_split_tournaments(tournament_markets)

    # Build tournament entries with cross-source aggregation
    tournaments = []
    for tourn_key, tourn_markets in tournament_markets.items():
        sched_entry = _schedule_for_tournament(tourn_key, schedule_by_key)
        if any(
            getattr(m, "status", None) == "resolved"
            and _tournament_market_type(getattr(m, "name", "") or "")[0] == "winner"
            and getattr(m, "outcomes", None)
            for m in tourn_markets
        ):
            tourn_markets = await _reconcile_finished_winner_markets_from_readings(
                tourn_markets,
                db,
                start_date=sched_entry.get("start_date"),
                end_date=sched_entry.get("end_date"),
            )
        entry = _build_graded_tournament(tourn_key, tourn_markets, sched_entry)
        if entry is None:
            open_markets = [m for m in tourn_markets if getattr(m, "status", "open") == "open"]
            if open_markets:
                entry = _build_one_tournament(tourn_key, open_markets, prob_24h_ago)
        if entry:
            tournaments.append(entry)

    # Route H2H matchups to tournaments
    golfer_to_tournaments: dict[str, set[str]] = defaultdict(set)
    for t in tournaments:
        for g in t.get("_all_golfers", t.get("golfers", [])):
            k = _match_key(g["name"])
            if k:
                golfer_to_tournaments[k].add(t["key"])

    tourn_by_commence: list[tuple[datetime, str]] = []
    for t in tournaments:
        ct_str = t.get("commence_time")
        if ct_str:
            try:
                tourn_by_commence.append((datetime.fromisoformat(ct_str), t["key"]))
            except (ValueError, TypeError):
                pass

    h2h_by_tournament: dict[str, list[dict]] = defaultdict(list)
    h2h_unrouted = 0
    for market in h2h_markets_raw:
        tourn_key = _route_h2h_to_tournament(
            market, golfer_to_tournaments, tourn_by_commence, schedule,
        )
        tourn_key = folded_key_aliases.get(tourn_key, tourn_key)
        if not tourn_key:
            h2h_unrouted += 1
            continue
        h2h_by_tournament[tourn_key].append(_build_h2h_entry(market, tourn_key))

    if h2h_unrouted:
        logger.info("Golf h2h: %d matchups unrouted (no matching tournament)", h2h_unrouted)

    # Attach and dedupe H2H matchups
    for t in tournaments:
        if t.get("winner_market_id"):
            t["h2h_matchups"] = []
            continue
        raw_matchups = h2h_by_tournament.get(t["key"], [])
        seen_pairs: set[tuple[str, str]] = set()
        deduped: list[dict] = []
        for m in raw_matchups:
            key = tuple(sorted([
                _match_key(m["golfer_a"]["name"]) or m["golfer_a"]["name"].lower(),
                _match_key(m["golfer_b"]["name"]) or m["golfer_b"]["name"].lower(),
            ]))
            if key in seen_pairs:
                continue
            seen_pairs.add(key)
            deduped.append(m)
        deduped.sort(key=lambda m: abs(m["golfer_a"]["probability"] - m["golfer_b"]["probability"]))
        t["h2h_matchups"] = deduped

    # #7985: the team pair reaches the card contract here — h2h matchups are
    # attached just above, and the drop below must see the card it leads.
    _promote_team_matchup_to_card(tournaments)

    # #7985: the other half of keeping an empty team match-play card alive.
    tournaments = _drop_contentless_team_cards(tournaments)

    # Sort and clean up
    tournaments.sort(key=lambda t: (t["order"], t.get("sort_date") or "9999"))
    for t in tournaments:
        del t["order"]
        t.pop("sort_date", None)

    # Enrich + filter
    _enrich_with_schedule(tournaments, schedule_by_key)
    tournaments = _filter_stale_tournaments(tournaments, now)
    # #8139 — AFTER the filter, never before: see property 2 in the docstring.
    # A calendar date is allowed to tell a surviving row when it is, and is not
    # allowed to be the reason a finished row survives.
    _fill_dates_from_calendar(tournaments, now)
    # #8591 — same point, same reason: ESPN dates the LPGA cards DataGolf cannot.
    if any(
        (t.get("is_womens") or t.get("tour") == "lpga") and not (t.get("start_date") or t.get("end_date"))
        for t in tournaments
    ):
        try:
            _fill_dates_from_espn_lpga_calendar(tournaments, await _get_espn_lpga_calendar(), now)
        except Exception as e:  # noqa: BLE001 — a dark ESPN must never cost the listing
            logger.warning("ESPN LPGA calendar fill failed: %s", e)

    # #12740 — "Pregame": each golfer's chance as of the first tee. After the
    # date fills above, because the fallback cutoff is the start date.
    try:
        await _attach_pregame(db, tournaments, tournament_markets, now)
    except Exception as e:  # noqa: BLE001 — Pregame must never cost the listing
        logger.warning("Golf pregame (#12740) failed: %s", e)

    # Biggest movers
    all_movers = []
    for tourn in tournaments:
        for g in tourn["golfers"]:
            if g["movement_24h"] is not None and abs(g["movement_24h"]) >= 0.005:
                all_movers.append({
                    "name": g["name"],
                    "tournament_key": tourn["key"],
                    "tournament_name": tourn["name"],
                    "movement_24h": g["movement_24h"],
                    "probability": g["probability"],
                    "source_mark": g.get("source_mark")
                    or no_source_mark("source_evidence_incomplete"),
                })
    all_movers.sort(key=lambda m: abs(m["movement_24h"]), reverse=True)
    biggest_movers = all_movers[:5]

    # Upcoming tournaments — the DataGolf schedule, not the `events` table.
    # See `_upcoming_from_schedule` for why the old source could never work.
    upcoming_events = _upcoming_from_schedule(schedule, now)

    current_event = _find_current_event(tournaments, schedule_by_key, now)

    return {
        "tournaments": tournaments,
        "biggest_movers": biggest_movers,
        "upcoming_events": upcoming_events,
        "current_event": current_event,
        "total_tournaments": len(tournaments),
        "total_golfers": sum(len(t["golfers"]) for t in tournaments),
        "pga_schedule": schedule if schedule else None,
    }


def _tournament_importance(key: str) -> int:
    """Return importance tier for a tournament key. Higher = more important."""
    if key in MAJOR_TOURNAMENTS:
        return 3
    if key in _SIGNATURE_EVENTS:
        return 2
    # Safety net: strip sponsor suffixes that may remain in the key
    # e.g. "arnold_palmer_invitational_presented_by_mastercard" -> check without suffix
    clean_key = re.sub(r"_(?:presented|sponsored|hosted|powered)_by_.*$", "", key)
    if clean_key != key and clean_key in _SIGNATURE_EVENTS:
        return 2
    return 1


def _find_current_event(
    tournaments: list[dict],
    schedule_by_key: dict[str, dict],
    now: datetime,
) -> dict | None:
    """Find the current tour event using DataGolf dates with fallback heuristics.

    Priority order:
    1. DataGolf schedule: event whose start_date <= now <= end_date (prefer most important)
    2. DataGolf schedule: nearest upcoming event (start_date > now, within 7 days, prefer most important)
    3. Fallback: tour event closest to now, weighted by importance + activity
    """
    # Majors are NOT flagged is_tour_event (they sit in TOURNAMENT_ORDER), yet they
    # must be eligible for the marquee slot so an imminent/in-progress major wins the
    # current_event over minor qualifiers (e.g. The Open Championship over "The Open
    # Last Chance Qualifier"). Schedule-date priority (Phase 1) and the >6-days-ago
    # commence filter (Phase 2) still keep a finished major from displacing the true
    # current event, and _tournament_importance ranks a live major above any tour
    # event when both qualify. (#1075)
    tour_events = [
        t for t in tournaments
        if (t.get("is_tour_event") or t.get("is_major")) and not t.get("winner_market_id")
    ]
    if not tour_events:
        return None

    now_str = now.isoformat()

    # Phase 1: Use DataGolf schedule dates if available
    if schedule_by_key:
        # Find events currently in progress — collect all, pick most important
        in_progress = []
        for t in tour_events:
            sched = schedule_by_key.get(t["key"])
            if not sched:
                continue
            start = sched.get("start_date")
            end = sched.get("end_date")
            if start and end and start <= now_str <= end:
                in_progress.append(t)

        if in_progress:
            in_progress.sort(key=lambda t: -_tournament_importance(t["key"]))
            return _build_current_event(in_progress[0])

        # Find nearest upcoming events — collect all in nearest date, pick most important
        upcoming_by_start: dict[str, list[dict]] = defaultdict(list)
        for t in tour_events:
            sched = schedule_by_key.get(t["key"])
            if not sched:
                continue
            start = sched.get("start_date")
            if start and start > now_str:
                try:
                    start_dt = datetime.fromisoformat(start)
                    if (start_dt - now).days <= 7:
                        upcoming_by_start[start].append(t)
                except (ValueError, TypeError):
                    continue

        if upcoming_by_start:
            # Get the nearest start date group
            nearest_start = min(upcoming_by_start.keys())
            nearest_group = upcoming_by_start[nearest_start]
            nearest_group.sort(key=lambda t: -_tournament_importance(t["key"]))
            return _build_current_event(nearest_group[0])

    # Phase 2: Fallback — pick the tour event closest to "right now".
    # Primary signal: commence_time proximity to now (nearest current/upcoming wins).
    # Secondary: odds movement (active events have more movement).
    # Tertiary: source count as tiebreaker.
    candidates = []
    for t in tour_events:
        # Use commence_time to determine relevance
        commence_str = t.get("commence_time")
        resolution_str = t.get("resolution_date")

        # Need at least one date signal
        if not commence_str and not resolution_str:
            continue

        # Filter out events that ended >7 days ago based on commence_time
        # (resolution_date can be misleading — Kalshi markets resolve weeks after
        # tournaments end, so a finished tournament might have a far-future resolution_date)
        if commence_str:
            try:
                commence_dt = datetime.fromisoformat(commence_str)
                # Golf tournaments are ~4 days. Skip if commenced >6 days ago.
                if commence_dt < now - timedelta(days=6):
                    continue
            except (ValueError, TypeError):
                pass

        # Compute proximity to now (lower = better)
        proximity_days = 999.0
        if commence_str:
            try:
                commence_dt = datetime.fromisoformat(commence_str)
                proximity_days = abs((now - commence_dt).total_seconds()) / 86400
            except (ValueError, TypeError):
                pass

        # Movement signals: how many golfers moved + total movement magnitude
        movers = sum(
            1 for g in t["golfers"]
            if g.get("movement_24h") is not None and abs(g["movement_24h"]) >= 0.005
        )
        total_movement = sum(
            abs(g["movement_24h"]) for g in t["golfers"]
            if g.get("movement_24h") is not None
        )
        total_sources = sum(len(g.get("sources", {})) for g in t["golfers"])
        importance = _tournament_importance(t["key"])
        candidates.append((t, importance, movers, total_movement, total_sources, proximity_days))

    if candidates:
        # Sort by: importance desc, proximity asc, movers desc, total_movement desc, sources desc
        candidates.sort(key=lambda c: (-c[1], c[5], -c[2], -c[3], -c[4]))
        return _build_current_event(candidates[0][0])

    return None


def _build_current_event(t: dict) -> dict:
    """Build the current_event response dict from a tournament.

    Sorts market_ids so DataGolf Winner markets appear first, then other Winner
    markets, then remaining. DataGolf markets give best progression results
    (exact prefix-based sibling discovery via Method 1).
    """
    raw_ids = t.get("market_ids", [])
    raw_names = t.get("market_names", [])
    raw_sources = t.get("market_sources", [])

    # Build triples: (id, name, source)
    if len(raw_ids) == len(raw_names) == len(raw_sources):
        triples = list(zip(raw_ids, raw_names, raw_sources))
    elif len(raw_ids) == len(raw_names):
        triples = [(mid, nm, "") for mid, nm in zip(raw_ids, raw_names)]
    else:
        triples = [(mid, "", "") for mid in raw_ids]

    def _sort_key(triple):
        _id, name, source = triple
        name_lower = name.lower()
        is_winner = "winner" in name_lower and "round" not in name_lower
        is_datagolf = source == "datagolf"
        # DataGolf Winner = 0, Other Winner = 1, DataGolf Non-Winner = 2, Rest = 3
        if is_winner and is_datagolf:
            return (0, _id)
        elif is_winner:
            return (1, _id)
        elif is_datagolf:
            return (2, _id)
        return (3, _id)

    triples.sort(key=_sort_key)
    sorted_ids = [t[0] for t in triples]
    sorted_names = [t[1] for t in triples]
    leader = t["golfers"][0] if t["golfers"] else None

    return {
        "key": t["key"],
        "name": t["name"],
        "slug": _clean_slug(t["name"]),
        "resolution_date": t.get("resolution_date"),
        "start_date": t.get("start_date"),
        "end_date": t.get("end_date"),
        "venue": t.get("venue"),
        "golfer_count": len(t["golfers"]),
        "leader": leader["name"] if leader else None,
        "leader_probability": leader["probability"] if leader else None,
        "source_mark": (
            leader.get("source_mark") or no_source_mark("source_evidence_incomplete")
            if leader
            else no_source_mark("no_probability")
        ),
        "top_golfers": t["golfers"][:5],
        "market_ids": sorted_ids,
        "market_names": sorted_names,
    }


# ============================================================================
# Tournament detail page
# ============================================================================

# Market type detection patterns for sub-grouping.
# ORDER MATTERS — checked top-to-bottom, first match wins.
_MARKET_TYPE_PATTERNS = [
    (re.compile(r"\b(?:Winner|Champion)\b(?!.*Round)", re.I), "winner", "Winner"),
    # #951: "Round N Top M Finishers" must be caught BEFORE the bare Top-N
    # patterns — otherwise "Round 2 Top 5 Finishers" classifies as tournament
    # "top_5" and gets AVERAGED into the tournament Top-5 grid column
    # (data corruption). Round-specific Top-N is its own type, excluded from the
    # tournament placement columns (a dedicated rounds panel is a follow-up).
    (re.compile(r"\bRound\s+\d+\s+Top\s+\d+\b", re.I), "round_top", "Round Top N"),
    (re.compile(r"\bTop\s+5\b", re.I), "top_5", "Top 5"),
    (re.compile(r"\bTop\s+10\b", re.I), "top_10", "Top 10"),
    (re.compile(r"\bTop\s+20\b", re.I), "top_20", "Top 20"),
    # Alex's ruling (The Open 2026): every per-golfer placement market becomes a
    # column in the ONE golfer grid — "Top 40 Finishers" (Kalshi, 150+ outcomes)
    # was classifying "other" and rendering as a wall of numbers in Related
    # Futures instead of a fused per-golfer column.
    (re.compile(r"\bTop\s+40\b", re.I), "top_40", "Top 40"),
    (re.compile(r"\bMa[dk]e\s+(?:the\s+)?Cut\b", re.I), "make_cut", "Make Cut"),
    (re.compile(r"\bRound\s+\d+\s+Leader\b", re.I), "round_leader", "Round Leader"),
]


def _detect_market_type(market_name: str) -> tuple[str, str]:
    """Detect the market type from a market name. Returns (type_key, label)."""
    for pattern, type_key, label in _MARKET_TYPE_PATTERNS:
        if pattern.search(market_name):
            return type_key, label
    return "other", "Other"


# L2-89: "Winner"-named markets that are NOT the tournament's golfer winner field.
# "The Open: Last-Chance Qualifier Winner" is a separate qualifying field (15
# golfers who never make the main grid); nationality/continent/etc. props are
# caught by _NON_CONTENDER_WINNER_RE. Both classify as type "winner" (they contain
# "Winner") but must not pollute the winner group/evolution chart.
_QUALIFIER_WINNER_RE = re.compile(r"\bqualif(?:y|ier|ying|ication|iers)\b", re.I)


def _tournament_market_type(market_name: str) -> tuple[str, str]:
    """Market type for the tournament DETAIL grouping.

    Wraps _detect_market_type but DOWN-CLASSIFIES a "winner" market that is not the
    real golfer winner field — nationality/continent/country-of-winner props (#955)
    and last-chance *qualifier* fields (L2-89) — into "other" so they surface in
    Related Futures instead of vanishing. Previously they were filtered out of the
    golfer grid + evolution chart (#955) but never routed anywhere, so the whole
    family was invisible on the event page.
    """
    type_key, label = _detect_market_type(market_name or "")
    if type_key == "winner" and (
        _NON_CONTENDER_WINNER_RE.search(market_name or "")
        or _QUALIFIER_WINNER_RE.search(market_name or "")
    ):
        return "other", "Other"
    return type_key, label


_PLAYOFF_RE = re.compile(r"\bplayoff\b", re.I)

# Source preference when collapsing cross-source duplicate "other" markets into
# one card (#956): DataGolf model first, then the deepest liquidity.
_RELATED_SOURCE_PRIORITY = {"datagolf": 0, "polymarket": 1, "kalshi": 2, "odds_api": 3}


def _related_dedup_key(market_name: str) -> str:
    """Group key for collapsing cross-source duplicate 'other' markets (#956).

    Two source markets asking the same real-world question render as two stacked
    cards with conflicting probabilities (Polymarket "Will there be a playoff..."
    27% vs Kalshi "U.S. Open: Playoff" 22%). Their normalized question text does
    NOT match, so a tournament playoff is keyed explicitly; everything else falls
    back to the normalized question (collapses only exact cross-source dupes, not
    the distinct multi-winner family — that stays a separate work item).
    """
    from app.utils.cross_source_matching import normalize_question

    if _PLAYOFF_RE.search(market_name or ""):
        return "playoff"
    return normalize_question(market_name or "")


def _prefer_datagolf_merge(
    existing: float | None,
    existing_is_dg: bool,
    incoming: float,
    incoming_is_dg: bool,
) -> tuple[float, bool]:
    """Combine two probabilities for the same (golfer, placement type), preferring
    DataGolf over one-sided Polymarket/Kalshi placeholders (#954).

    DataGolf is the authoritative in-play model. A blind cross-source average
    blended DataGolf's well-differentiated make_cut (Scheffler 0.85, Puig 0.40)
    with the compressed ~0.5 "To Make the Cut" placeholder markets, flattening
    Bubble Watch to ~50% for everyone. Rules: DataGolf wins over non-DataGolf;
    two same-class values average (preserving prior behavior).

    Returns (value, is_datagolf).
    """
    if existing is None:
        return incoming, incoming_is_dg
    if existing_is_dg and not incoming_is_dg:
        return existing, True              # keep DataGolf, drop placeholder
    if incoming_is_dg and not existing_is_dg:
        return incoming, True              # DataGolf overrides placeholder
    return (existing + incoming) / 2, existing_is_dg  # same source class → average


def _settled_outcome_signal(outcome) -> float | None:
    """Best pre-settlement probability for ordering a settled winner field: live
    price → closing (calibration) line → opening line. Settled winner markets
    carry current_probability=None (gotcha #33), so the closing/opening line is
    the only surviving ordering signal."""
    for v in (
        outcome.current_probability,
        getattr(outcome, "calibration_probability", None),
        outcome.opening_probability,
    ):
        if v is not None:
            return float(v)
    return None


def _golf_opening_probability(value: Decimal | float | str | None) -> float | None:
    if value is None:
        return None
    try:
        probability = float(value)
    except (TypeError, ValueError):
        return None
    return round(probability, 4) if 0.0 <= probability <= 1.0 else None


def _assemble_completed_winner_field(
    tournament_markets: list,
) -> tuple[list[dict], list[int], list[str], list[str]]:
    """Assemble the winner field for a SETTLED tournament (#225 Items 1 & 2).

    Returns (golfers, market_ids, market_names, market_sources). Pure over a list
    of market objects (each with .id/.name/.source/.outcomes; each outcome with
    .name/.current_probability/.calibration_probability/.opening_probability/
    .current_american_odds/.is_winner) so it is unit-testable without a DB.

    The prior settled builder pooled EVERY market type — winner, make-cut, top-N,
    round-leader — into one name-keyed map (first-market-wins) using raw
    current_probability. Settled placement markets resolve YES≈0.99 for the whole
    made-cut field (gotcha #33: Kalshi stays status='open' with stale prices), so
    the winner field read as a wall of 0.990000 and the champion could never be
    named (the "R2: Åberg under 69.5" hero Alex flagged). Fixes:
      * FIELD from winner-type markets only (never placement/round/props, never
        nationality/first-time/qualifier props down-classified to "other");
      * champion crowned from is_winner (settled-means-settled — authoritative even
        when the price is stale/None), ordered first;
      * restrict to the authoritative DataGolf field so speculative Kalshi-only
        names for players who never entered (the Tiger-Woods class) drop out.
    """
    return _assemble_completed_winner_field_with_membership(tournament_markets)[:4]


def _assemble_completed_winner_field_with_membership(
    tournament_markets: list,
) -> tuple[list[dict], list[int], list[str], list[str], bool]:
    """Like ``_assemble_completed_winner_field`` plus the pre-drop >=20 round-filter decision."""
    market_ids: list[int] = []
    market_names: list[str] = []
    market_sources: list[str] = []
    for market in tournament_markets:
        market_ids.append(market.id)
        market_names.append(market.name or "")
        src = market.source or "sportsbook"
        if src not in market_sources:
            market_sources.append(src)

    def _collect(winner_only: bool) -> tuple[dict[str, dict], set[str], set[str]]:
        gmap: dict[str, dict] = {}
        dg_pre_drop_names: set[str] = set()
        pre_drop_names: set[str] = set()
        for market in tournament_markets:
            src = market.source or "sportsbook"
            # #1625: a market naming a non-golf domain never contributes a golfer,
            # however well its title overlaps the tournament name. "Norway Chess
            # Masters" and "PBA Basketball Masters" both matched `masters`.
            if is_foreign_domain(market.name):
                continue
            if winner_only and _tournament_market_type(market.name or "")[0] != "winner":
                continue
            # #11656: When DataGolf drops a prior-field or withdrawn golfer, the poll
            # sets current_probability=None while preserving opening/calibration lines
            # (tasks/datagolf.py). If this market still carries active current prices,
            # those None rows are absent from the final field and must not fall back to
            # stale openings/closings or enter dg_field. Legacy all-None settled markets
            # keep the existing opening/calibration fallback.
            dg_drop_unpriced = src == "datagolf" and any(
                o.current_probability is not None for o in market.outcomes
            )
            for outcome in market.outcomes:
                if not outcome.name:
                    continue
                name = outcome.name.strip()
                # #1625: the old guard listed only yes/no/over/under/draw, so a
                # tour or a country could be crowned CHAMPION — the observed
                # "The Masters winner: PGA Tour". `is_prop_outcome` is the same
                # set the membership corpus grades against.
                if is_prop_outcome(name) or is_foreign_domain(name):
                    continue
                prob = _settled_outcome_signal(outcome)
                if not winner_only and prob is None:
                    continue  # legacy fallback keeps the old "has a price" guard
                pre_drop_names.add(name)
                if src == "datagolf" and prob is not None:
                    dg_pre_drop_names.add(name)
                if (
                    dg_drop_unpriced
                    and outcome.current_probability is None
                    and futures_outcome_source_mark(
                        market, outcome, {}, served_settled=True
                    )["state"]
                    != "settled"
                ):
                    continue
                if name not in gmap:
                    gmap[name] = {
                        "name": name,
                        "probability": prob,
                        "american_odds": outcome.current_american_odds,
                        "movement_24h": None,
                        "opening_probability": _golf_opening_probability(
                            outcome.opening_probability
                        ),
                        "rank": 0,
                        "sources": {},
                        "won": False,
                    }
                elif gmap[name]["probability"] is None and prob is not None:
                    gmap[name]["probability"] = prob
                if prob is not None:
                    gmap[name]["sources"][src] = prob
                if outcome.is_winner:
                    gmap[name]["won"] = True
                    gmap[name]["is_winner"] = True
        return gmap, dg_pre_drop_names, pre_drop_names

    golfer_map, dg_pre_drop_names, pre_drop_names = _collect(winner_only=True)
    # Never regress to an empty field: an odd tournament with only placement
    # markets still open falls back to the legacy all-market behavior.
    if not golfer_map:
        golfer_map, dg_pre_drop_names, pre_drop_names = _collect(winner_only=False)

    # Restrict to the authoritative DataGolf field when present (mirrors the live
    # invitee filter).
    #
    # #1625 — THE GRADE NO LONGER BYPASSES THE FIELD. This read
    # `if k in dg_field or v.get("won")`, so a graded winner was kept even when it
    # sat outside the authoritative field. That is the inversion the membership
    # corpus names `GRADE_CANNOT_OVERRIDE_MEMBERSHIP`: `is_winner` says who won a
    # market, never that the market belongs to this tournament, so it cannot clear
    # a membership failure. A champion outside the field means the field or the
    # linkage is wrong, and crowning them hides exactly that.
    dg_field = {k for k, v in golfer_map.items() if "datagolf" in v.get("sources", {})}
    authoritative_dg_applied = bool(
        dg_field and (len(dg_field) >= 20 or len(dg_pre_drop_names) >= 20)
    )
    if authoritative_dg_applied:
        golfer_map = {k: v for k, v in golfer_map.items() if k in dg_field}
    # Preserve the pre-drop round-market membership cutoff (golf.py:5788) across
    # both DataGolf-only (19+1 -> 19) and combined-roster (18+1+1 -> 19) drops.
    pre_drop_roster_names = (
        dg_pre_drop_names if len(dg_pre_drop_names) >= 20 else pre_drop_names
    )
    pre_drop_field_keys = {
        k for k in (_match_key(n) for n in pre_drop_roster_names) if k
    }
    round_field_filter_applied = len(pre_drop_field_keys) >= 20

    # Champion(s) first, then pre-settlement probability desc, then name — a
    # longshot winner is crowned above the field's higher-priced favorites. The
    # sort runs on the PRE-settlement price so the runner-up favorites still order
    # near the top; only the displayed number is frozen below.
    golfers = sorted(
        golfer_map.values(),
        key=lambda g: (0 if g.get("won") else 1, -(g.get("probability") or 0.0), g["name"]),
    )

    # Settled-means-settled (#229): once a champion is graded, FREEZE the displayed
    # field — champion 1.0, everyone else 0.0. Kalshi settled winner markets stay
    # status='open' (gotcha #33), so the winner-market polling keeps re-polluting
    # FuturesOutcome.current_probability; without this freeze the crowned champion
    # displays a stale live longshot price BELOW the field (Ryan Fox 0.004 vs the
    # field's 0.089 — the settled-concept sentinel check-A RED, #228/#229) and the
    # evolution history re-anchors to it (_reconcile_history_to_blend). The freeze
    # only fires when a champion is known — during the settle-in-reality →
    # settle-in-DB window (is_winner not yet graded) the live pre-settlement prices
    # stand, since there is nothing better to show. Matches the soccer/WC settled
    # field (event_soccer._apply_settled_crown: champion 1.0, eliminated 0.0).
    if any(g.get("won") for g in golfers):
        for g in golfers:
            g["probability"] = 1.0 if g.get("won") else 0.0

    for i, g in enumerate(golfers):
        g["rank"] = i + 1
    return golfers, market_ids, market_names, market_sources, round_field_filter_applied


_FINISHED_WINNER_PROBE_SQL = text(
    """
    SELECT o.outcome_id,
           in_win.captured_at AS in_win_ts,
           CAST(in_win.probability AS double precision) AS in_win_prob,
           latest.captured_at AS last_ts,
           CAST(latest.probability AS double precision) AS last_prob
      FROM unnest(CAST(:outcome_ids AS integer[])) AS o(outcome_id)
      LEFT JOIN LATERAL (
            SELECT s.captured_at, s.probability
              FROM futures_odds_snapshots s
             WHERE s.outcome_id = o.outcome_id
               AND s.bookmaker = CAST(:bookmaker AS character varying)
               AND s.captured_at <= CAST(:end_window AS timestamptz)
             ORDER BY s.captured_at DESC
             LIMIT 1
           ) AS in_win ON TRUE
      LEFT JOIN LATERAL (
            SELECT s.captured_at, s.probability
              FROM futures_odds_snapshots s
             WHERE s.outcome_id = o.outcome_id
               AND s.bookmaker = CAST(:bookmaker AS character varying)
               AND s.captured_at IS NOT NULL
             ORDER BY s.captured_at DESC
             LIMIT 1
           ) AS latest ON TRUE
    """
)

_FINISHED_FIELD_PRE_END_SQL = text(
    """
    SELECT o.outcome_id,
           pre_snap.captured_at AS pre_ts,
           CAST(pre_snap.probability AS double precision) AS pre_prob
      FROM unnest(CAST(:outcome_ids AS integer[])) AS o(outcome_id)
      CROSS JOIN LATERAL (
            SELECT s.captured_at, s.probability
              FROM futures_odds_snapshots s
             WHERE s.outcome_id = o.outcome_id
               AND s.bookmaker = CAST(:bookmaker AS character varying)
               AND s.captured_at <= CAST(:end_window AS timestamptz)
             ORDER BY s.captured_at DESC
             LIMIT 1
           ) AS pre_snap
    """
)


async def _fetch_winner_snapshot_probes(
    db: AsyncSession,
    outcome_ids: list[int],
    bookmaker: str,
    end_window: datetime,
) -> dict[int, tuple[datetime | None, float | None, datetime | None, float | None]]:
    """Fetch per-winner-outcome latest in-window and overall snapshots."""
    probes: dict[int, tuple[datetime | None, float | None, datetime | None, float | None]] = {}
    if not outcome_ids:
        return probes
    if _is_postgresql_session(db):
        rows = (
            await db.execute(
                _FINISHED_WINNER_PROBE_SQL,
                {
                    "outcome_ids": [int(oid) for oid in outcome_ids],
                    "bookmaker": bookmaker,
                    "end_window": end_window,
                },
            )
        ).all()
        for row in rows:
            oid = int(row.outcome_id)
            in_ts, _ = parse_golf_window_dt(row.in_win_ts)
            last_ts, _ = parse_golf_window_dt(row.last_ts)
            in_prob = float(row.in_win_prob) if row.in_win_prob is not None else None
            last_prob = float(row.last_prob) if row.last_prob is not None else None
            probes[oid] = (in_ts, in_prob, last_ts, last_prob)
        return probes

    rows = (
        await db.execute(
            select(
                FuturesOddsSnapshot.outcome_id,
                FuturesOddsSnapshot.captured_at,
                FuturesOddsSnapshot.probability,
            )
            .where(
                FuturesOddsSnapshot.outcome_id.in_([int(oid) for oid in outcome_ids]),
                FuturesOddsSnapshot.bookmaker == bookmaker,
                FuturesOddsSnapshot.captured_at.isnot(None),
            )
            .order_by(FuturesOddsSnapshot.captured_at.asc())
        )
    ).all()
    for row in rows:
        oid = int(row[0])
        ts, _ = parse_golf_window_dt(row[1])
        prob = float(row[2]) if row[2] is not None else None
        if ts is None or prob is None:
            continue
        prev_in_ts, prev_in_p, prev_l_ts, prev_l_p = probes.get(
            oid, (None, None, None, None)
        )
        if ts <= end_window and (prev_in_ts is None or ts >= prev_in_ts):
            prev_in_ts, prev_in_p = ts, prob
        if prev_l_ts is None or ts >= prev_l_ts:
            prev_l_ts, prev_l_p = ts, prob
        probes[oid] = (prev_in_ts, prev_in_p, prev_l_ts, prev_l_p)
    return probes


async def _fetch_pre_end_readings(
    db: AsyncSession,
    outcome_ids: list[int],
    bookmaker: str,
    end_window: datetime,
) -> dict[int, tuple[datetime, float]]:
    """Fetch each outcome's latest snapshot at or before ``end_window``."""
    readings: dict[int, tuple[datetime, float]] = {}
    if not outcome_ids:
        return readings
    if _is_postgresql_session(db):
        rows = (
            await db.execute(
                _FINISHED_FIELD_PRE_END_SQL,
                {
                    "outcome_ids": [int(oid) for oid in outcome_ids],
                    "bookmaker": bookmaker,
                    "end_window": end_window,
                },
            )
        ).all()
        for row in rows:
            ts, _ = parse_golf_window_dt(row.pre_ts)
            if ts is not None and row.pre_prob is not None:
                readings[int(row.outcome_id)] = (ts, float(row.pre_prob))
        return readings

    rows = (
        await db.execute(
            select(
                FuturesOddsSnapshot.outcome_id,
                FuturesOddsSnapshot.captured_at,
                FuturesOddsSnapshot.probability,
            )
            .where(
                FuturesOddsSnapshot.outcome_id.in_([int(oid) for oid in outcome_ids]),
                FuturesOddsSnapshot.bookmaker == bookmaker,
                FuturesOddsSnapshot.captured_at.isnot(None),
                FuturesOddsSnapshot.captured_at <= end_window,
            )
            .order_by(FuturesOddsSnapshot.captured_at.desc())
        )
    ).all()
    for row in rows:
        oid = int(row[0])
        if oid in readings:
            continue
        ts, _ = parse_golf_window_dt(row[1])
        if ts is not None and row[2] is not None:
            readings[oid] = (ts, float(row[2]))
    return readings


async def _reconcile_finished_winner_markets_from_readings(
    markets: list,
    db: AsyncSession,
    *,
    start_date: Any = None,
    end_date: Any = None,
) -> list:
    """Recover detached winner views from in-window snapshots when stored rows were overwritten.

    Leaves ORM rows untouched in the database and runs zero field queries on
    uncontaminated markets.
    """
    reconciled: list = []
    for market in markets:
        outcomes = list(getattr(market, "outcomes", None) or ())
        if (
            not outcomes
            or is_foreign_domain(getattr(market, "name", None))
            or _tournament_market_type(getattr(market, "name", "") or "")[0] != "winner"
        ):
            reconciled.append(market)
            continue

        bookmaker = snapshot_bookmaker_for_market(getattr(market, "source", None))
        winner_ids = [
            int(o.id)
            for o in outcomes
            if getattr(o, "is_winner", None) is True
            and isinstance(getattr(o, "id", None), int)
        ]
        if not bookmaker or not winner_ids:
            reconciled.append(market)
            continue

        start_floor, end_window = resolve_finished_winner_window(
            market, start_date=start_date, end_date=end_date
        )
        if end_window is None:
            reconciled.append(market)
            continue

        try:
            probes = await _fetch_winner_snapshot_probes(
                db, winner_ids, bookmaker, end_window
            )
            if not stored_winner_is_post_end_contaminated(
                probes,
                start_floor=start_floor,
                end_window=end_window,
                lb_updated_at=leaderboard_updated_at(market),
            ):
                reconciled.append(market)
                continue

            all_oids = [
                int(o.id)
                for o in outcomes
                if isinstance(getattr(o, "id", None), int)
            ]
            pre_readings = await _fetch_pre_end_readings(
                db, all_oids, bookmaker, end_window
            )
            reconciled.append(
                build_detached_market_from_readings(
                    market,
                    pre_readings,
                    start_floor=start_floor,
                    end_window=end_window,
                )
            )
        except Exception:
            logger.warning(
                "Golf finished-winner reconciliation skipped for market_id=%s",
                getattr(market, "id", None),
                exc_info=True,
            )
            reconciled.append(market)
    return reconciled


def _market_matches_golf_edition(market: FuturesMarket, start: date, end: date) -> bool:
    close = _as_utc_date(market.resolution_date) or _as_utc_date(market.settled_at)
    return close is not None and start <= close <= end + _GOLF_WINNER_CLOSE_GRACE


def _one_edition(markets: list, start_date: Any = None) -> list:
    """The markets of ONE year, for a finished page whose winner is not graded yet (#13985).

    The page finds its markets by the tournament's name, which is the same every year.
    Once the tournament has come back, that name also brings last year's field and last
    year's champion, and pooled together they crowned the old winner on the new page.
    A DataGolf row begins on the tournament's first day, so those rows say which years
    are here: keep the one the schedule names, else (nothing stored for it yet) the
    latest. With one year stored, which is every tournament until it comes back,
    nothing is dropped.
    """
    first_days = sorted(
        parse_golf_window_dt(m.commence_time)[0]
        for m in markets
        if m.source == "datagolf" and m.commence_time
    )
    if not first_days or first_days[-1] - first_days[0] <= EDITION_DATE_MATCH_WINDOW:
        return markets
    for first_day in (parse_golf_window_dt(start_date)[0], first_days[-1]):
        kept = first_day and [
            m
            for m in markets
            if pick_edition([(first_day, True)], m.commence_time, m.resolution_date)
        ]
        if kept:
            return kept
    return markets


def _build_graded_tournament(
    key: str, markets: list[FuturesMarket], schedule: dict
) -> dict | None:
    """Use a graded outright field for this scheduled edition on both readers."""
    start = _as_utc_date(schedule.get("start_date"))
    end = _as_utc_date(schedule.get("end_date"))
    if start is None or end is None or start > end or is_team_match_play_key(key):
        return None

    graded = []
    for market in markets:
        if (
            getattr(market, "status", None) != "resolved"
            or not market.mutually_exclusive
            or market.market_type not in (None, "field")
            or _tournament_market_type(market.name)[0] != "winner"
            or not _market_matches_golf_edition(market, start, end)
        ):
            continue
        winners = [outcome for outcome in market.outcomes if outcome.is_winner is True]
        if len(winners) != 1:
            continue
        winner = winners[0]
        mark = futures_outcome_source_mark(market, winner, {}, served_settled=True)
        if mark["state"] == "settled" and not (
            is_prop_outcome(winner.name) or is_foreign_domain(winner.name)
        ):
            graded.append((market, winner))

    if len({_match_key(winner.name) for _, winner in graded}) != 1:
        return None
    market, winner = max(
        graded,
        key=lambda pair: (
            sum(outcome.is_winner is not None for outcome in pair[0].outcomes),
            -pair[0].id,
        ),
    )
    (
        golfers,
        market_ids,
        names,
        sources,
        authoritative_field_applied,
    ) = _assemble_completed_winner_field_with_membership([market])
    outcomes_by_name = {outcome.name.strip(): outcome for outcome in market.outcomes}
    outcomes_by_name[winner.name.strip()] = winner
    for golfer in golfers:
        outcome = outcomes_by_name[golfer["name"]]
        golfer.update(
            is_winner=outcome.is_winner,
            resolution_source=outcome.resolution_source,
            source_mark=futures_outcome_source_mark(
                market, outcome, {}, served_settled=True
            ),
            sources={},
            american_odds=None,
        )
    return {
        **_tournament_metadata(key, [market], market.commence_time, market.resolution_date),
        "schedule_status": "completed",
        "champion": winner.name.strip(),
        "winner_market_id": market.id,
        **(
            {"settled_at": _ensure_utc(market.settled_at).isoformat()}
            if getattr(market, "settled_at", None) is not None
            else {}
        ),
        "market_ids": market_ids,
        "market_names": names,
        "market_sources": sources,
        "golfers": golfers[:_MAX_GOLFERS],
        "_all_golfers": golfers,
        "_authoritative_field_applied": authoritative_field_applied,
        "prop_markets": [],
        "h2h_matchups": [],
        "settled_winner_sibling_ids": [
            candidate.id
            for candidate in markets
            if candidate.id != market.id
            and _tournament_market_type(candidate.name)[0] == "winner"
            and _market_matches_golf_edition(candidate, start, end)
        ],
    }


async def _build_completed_tournament(
    slug: str,
    db: AsyncSession,
    golf_data: dict | None = None,
) -> dict | None:
    """Build tournament data from closed/resolved markets for completed tournaments.

    Called when the main golf listing doesn't include the tournament (markets closed).
    Returns a tournament dict compatible with get_golf_tournament's expectations, or None.

    ``golf_data`` is the golf listing the CALLER already holds. It is used for one
    thing — reading ``pga_schedule`` — and passing it in is what stops this function
    from rebuilding that entire listing a second time inside the same request
    (LAT-P186). It stays optional so the function is still usable, and testable,
    on its own; when it is omitted the cached listing is fetched here instead.
    """
    # LAT-P014/#1107: match on a NARROW projection, then hydrate only the matches.
    #
    # This used to be `select(FuturesMarket).options(selectinload(outcomes))` with
    # no status, date or row bound — i.e. it loaded EVERY golf market that has ever
    # existed, with every outcome eager-loaded (`futures_outcomes` is 3.2M rows and
    # a golf winner market carries the entire field), and then matched the slug in
    # Python. It runs on every miss of the live listing and its result is never
    # cached, so each request paid the whole corpus.
    #
    # MEASURED in production 2026-08-09, paired against an `event:ufc:26aug12`
    # control on the same route 4-5s away. All four golf majors resolve through
    # this function, and all four were failing:
    #     event:golf:the-open-championship   503 @ 30,286 / 30,268 / 30,279 ms
    #     event:golf:pga-championship        503 @ 30,263 ms
    #     event:golf:u-s-open                503 @ 30,269 ms
    #     event:golf:the-masters             200 @ 17,598 ms, then 503 @ 30,279 ms
    #     control                            290-1,783 ms throughout
    # 30.3s is Heroku's H12 boundary, not a coincidence. Search offers these pages
    # (`/api/events/search?q=the open` returns the concept key) and #1063 documents
    # golf majors as "guaranteed never-dead", so this was a live broken promise.
    #
    # Isolation, via an internal control on the same route: a bad CYCLING key 404s
    # in 290ms because `CyclingEventAdapter` proves absence with an in-memory config
    # parse, while a bad GOLF key took 6,931-14,518ms. Same route, same outcome —
    # the difference is only how much work runs before giving up.
    #
    # Phase 1 selects exactly the columns the match reads (`_is_golf_market` uses
    # source/external_id/name; the slug test uses name) and NO outcomes. Phase 2
    # re-selects the matched ids WITH outcomes. Set-identical by construction: the
    # same rows are chosen by the same Python predicate, and phase 2 is a subset
    # keyed by id.
    #
    # LAT-P058/#1866: phase 1 WAS the database's #1 physical-read consumer (533.7
    # GB/day, 19% of all reads) because the `OR` had no index to use. Two partial
    # indexes fixed that — 516.7 -> 2.395 MB per call, ~2,900 -> ~18 ms warm. The
    # `UNION` rewrite that was going to fix it instead measured 4.79x SLOWER and was
    # refused and deleted (ruling 076, #1917). See `golf_identity_select`'s module
    # comment. Phase 2, not this line, is what remains of this route's cost.
    ident_rows = (await db.execute(golf_identity_select())).all()

    # Group by normalized tournament key using existing logic
    matched_ids: list[int] = []
    matched_key = None
    for m in ident_rows:
        if not _is_golf_market(m):
            continue
        market_name = m.name or ""
        key = _normalize_tournament(market_name, None, getattr(m, "external_id", None))
        # Check slug against both the display name and the raw key
        display = TOURNAMENT_DISPLAY_NAMES.get(key, key.replace("_", " ").title())
        display_slug = _clean_slug(display)
        key_slug = _clean_slug(key.replace("_", " "))
        if display_slug == slug or key_slug == slug:
            matched_ids.append(m.id)
            if not matched_key:
                matched_key = key

    if not matched_ids:
        return None

    hydrated = {
        m.id: m
        for m in (
            await db.execute(
                select(FuturesMarket)
                .options(selectinload(FuturesMarket.outcomes))
                .where(FuturesMarket.id.in_(matched_ids))
            )
        ).scalars().unique().all()
    }
    # Preserve the order phase 1 matched in, so `_assemble_completed_winner_field`
    # sees exactly the sequence the single-query version handed it. Neither query
    # carries an ORDER BY, so re-ordering by the id list is the only way the two
    # phases are guaranteed to agree.
    tournament_markets: list[FuturesMarket] = [
        hydrated[i] for i in matched_ids if i in hydrated
    ]

    if not tournament_markets:
        return None

    # Derive display name from the tournament key
    display_name = TOURNAMENT_DISPLAY_NAMES.get(matched_key or "", (matched_key or slug).replace("_", " ").title())
    key = matched_key or slug

    # Try to find schedule data from the golf listing. LAT-P186: this comment said
    # "already cached" and then called the UNCACHED `get_golf()`, so a completed
    # tournament paid the full listing rebuild TWICE per request — once in
    # `get_golf_tournament` to discover the slug was absent, and again here to read
    # a single key off the result. The caller now hands its copy down.
    #
    # The direct-call fallback stays on the LIVE builder for the same reason the
    # caller does: see the CERT-686 note at the `get_golf` call in
    # `get_golf_tournament`. Reading the hourly cache here would reintroduce the
    # stale-winner-field regression through the side door.
    start_date = None
    end_date = None
    venue = None
    schedule_status = None
    winner_close_dates = [
        d
        for m in tournament_markets
        if _tournament_market_type(getattr(m, "name", "") or "")[0] == "winner"
        for d in (_as_utc_date(getattr(m, "resolution_date", None) or getattr(m, "settled_at", None)),)
        if d is not None
    ]
    try:
        if golf_data is None:
            golf_data = await get_golf(db=db)
        schedule = golf_data.get("pga_schedule", [])
        for event in schedule:
            # Match by multiple strategies: display name slug, key slug, or
            # normalized tournament key matching
            event_name = event.get("name", "")
            event_key = event.get("key", "")
            event_name_slug = _clean_slug(event_name)
            event_key_slug = _clean_slug(event_key.replace("_", " "))
            norm_key = _normalize_tournament(event_name)
            norm_display = TOURNAMENT_DISPLAY_NAMES.get(norm_key, "")
            norm_slug = _clean_slug(norm_display) if norm_display else ""

            if slug in (event_name_slug, event_key_slug, norm_slug):
                sched_end_d = _as_utc_date(event.get("end_date"))
                if (
                    winner_close_dates
                    and sched_end_d is not None
                    and all(abs((sched_end_d - wd).days) > 21 for wd in winner_close_dates)
                ):
                    # Next season's schedule row (e.g. 2027 Masters) cannot override
                    # a completed 2026 edition's dates or status.
                    continue
                start_date = event.get("start_date")
                end_date = event.get("end_date")
                venue = event.get("venue") or event.get("course")
                schedule_status = event.get("status")
                break
    except Exception:
        pass

    tournament_markets = await _reconcile_finished_winner_markets_from_readings(
        tournament_markets,
        db,
        start_date=start_date,
        end_date=end_date,
    )

    # Build the settled WINNER FIELD (#225 Items 1 & 2). Pure assembly extracted to
    # _assemble_completed_winner_field so the champion-crown + field-purge logic is
    # unit-tested independently of the DB.
    (
        golfers,
        market_ids,
        market_names,
        market_sources,
        authoritative_field_applied,
    ) = _assemble_completed_winner_field_with_membership(
        _one_edition(tournament_markets, start_date)
    )

    graded_start = start_date
    graded_end = end_date
    if graded_start is None or graded_end is None:
        resolved_winners = [
            m
            for m in tournament_markets
            if getattr(m, "status", None) == "resolved"
            and getattr(m, "mutually_exclusive", None)
            and getattr(m, "market_type", None) in (None, "field")
            and _tournament_market_type(getattr(m, "name", "") or "")[0] == "winner"
            and _as_utc_date(getattr(m, "commence_time", None)) is not None
            and _as_utc_date(getattr(m, "resolution_date", None) or getattr(m, "settled_at", None))
            is not None
        ]
        if resolved_winners:
            latest_m = max(
                resolved_winners,
                key=lambda m: _as_utc_date(
                    getattr(m, "resolution_date", None) or getattr(m, "settled_at", None)
                ),
            )
            graded_start = _as_utc_date(latest_m.commence_time)
            graded_end = _as_utc_date(latest_m.resolution_date or latest_m.settled_at)

    completed_live_meta = extract_live_metadata_from_markets(tournament_markets)
    edition_markets = _one_edition(tournament_markets, start_date)
    edition_winner_res_dates = [
        m.resolution_date
        for m in edition_markets
        if _tournament_market_type(getattr(m, "name", "") or "")[0] == "winner"
        and getattr(m, "resolution_date", None) is not None
    ]
    edition_all_res_dates = [
        m.resolution_date
        for m in edition_markets
        if getattr(m, "resolution_date", None) is not None
    ]
    fallback_actual_res = (
        max(edition_winner_res_dates).isoformat()
        if edition_winner_res_dates
        else (max(edition_all_res_dates).isoformat() if edition_all_res_dates else None)
    )
    edition_winner_comm_dates = [
        m.commence_time
        for m in edition_markets
        if _tournament_market_type(getattr(m, "name", "") or "")[0] == "winner"
        and getattr(m, "commence_time", None) is not None
    ]
    fallback_commence_time = (
        min(edition_winner_comm_dates).isoformat()
        if edition_winner_comm_dates
        else start_date
    )
    verified_settled_times: list[datetime] = []
    for m in edition_markets:
        if _tournament_market_type(getattr(m, "name", "") or "")[0] != "winner":
            continue
        m_settled_at = getattr(m, "settled_at", None)
        if m_settled_at is None:
            continue
        m_winners = [o for o in getattr(m, "outcomes", ()) if getattr(o, "is_winner", None) is True]
        if len(m_winners) != 1:
            continue
        if futures_outcome_source_mark(m, m_winners[0], {}, served_settled=True)["state"] == "settled":
            verified_settled_times.append(_ensure_utc(m_settled_at))
    fallback_settled_at = (
        min(verified_settled_times).isoformat() if verified_settled_times else None
    )
    graded = _build_graded_tournament(
        key, tournament_markets, {"start_date": graded_start, "end_date": graded_end}
    )
    if graded:
        actual_res = graded.get("resolution_date") or fallback_actual_res
        graded_settled_at = graded.get("settled_at") or fallback_settled_at
        result = {
            **graded,
            "slug": slug,
            "start_date": start_date or graded.get("start_date"),
            "end_date": end_date or graded.get("end_date"),
            "venue": venue,
            **({"actual_resolution_date": actual_res} if actual_res else {}),
            **({"settled_at": graded_settled_at} if graded_settled_at else {}),
            "resolution_date": end_date or graded.get("resolution_date"),
            **({"_live_metadata": completed_live_meta} if completed_live_meta else {}),
        }
    else:
        result = {
            "name": display_name,
            "slug": slug,
            "key": key,
            # A key is a major only when it IS one — `"masters" in key` also said yes to
            # `husqvarna_british_masters_...`, the same substring bug as the fold key.
            "is_major": key.removesuffix("_womens") in MAJOR_TOURNAMENTS,
            "is_womens": bool(_WOMENS_RE.search(display_name)),
            "start_date": start_date,
            "end_date": end_date,
            "venue": venue,
            "location": None,
            "schedule_status": schedule_status,
            "commence_time": fallback_commence_time,
            **({"actual_resolution_date": fallback_actual_res} if fallback_actual_res else {}),
            **({"settled_at": fallback_settled_at} if fallback_settled_at else {}),
            "resolution_date": end_date or fallback_actual_res,
            "golfers": golfers,
            "market_ids": market_ids,
            "market_names": market_names,
            # #225 Item 2: carry the settled tournament's sources so the round-leader
            # field-membership filter (apply_field_filter) activates — otherwise it
            # defaults off and Kalshi's speculative round-leader roster (Tiger Woods
            # et al., who never entered) surfaces on completed rounds.
            "market_sources": market_sources,
            "_all_golfers": golfers,
            "_authoritative_field_applied": authoritative_field_applied,
            **({"_live_metadata": completed_live_meta} if completed_live_meta else {}),
        }

    # #12740 / Checker #8188294973: preserve the recorded first-tee cutoff on
    # reopened completed recaps so _load_golf_expectation_context matches the listing.
    try:
        await _attach_pregame(
            db, [result], {key: edition_markets}, datetime.now(timezone.utc)
        )
    except Exception as e:  # noqa: BLE001 — Pregame must never cost the completed recap
        logger.warning("Golf completed pregame (#12740) failed: %s", e)

    return result


async def _bg_build_golf_tournament(slug: str) -> dict:
    from app.services.database import async_session_maker

    async with async_session_maker() as bg_db:
        return await get_golf_tournament(slug=slug, db=bg_db)


async def get_golf_tournament_cached_payload(
    slug: str,
    db: AsyncSession,
    *,
    fresh: bool = False,
) -> tuple[dict, str]:
    """Serve ``/tournaments/{slug}`` via SWR + last-good cache + singleflight (#13436).

    Never reads the hourly ``bainluck:category:golf`` key (``get_golf_cached``):
    CERT-686's freshness contract is preserved via a dedicated 90s-live /
    300s-idle envelope kept warm by the in-play DataGolf poll and settlement
    hooks, with singleflight coalescing cold misses onto one build.
    """
    payload, state = await golf_tournament_cache.get_or_build(
        slug,
        builder=lambda: get_golf_tournament(slug=slug, db=db),
        bg_builder=lambda: _bg_build_golf_tournament(slug),
        fresh=fresh,
    )
    # The previous cache writer serialized Decimal readings as strings.
    for golfer in payload.get("golfers") or ():
        opening = golfer.get("opening_probability")
        if isinstance(opening, str):
            golfer["opening_probability"] = _golf_opening_probability(opening)
    return payload, state


async def warm_golf_tournament_pages(
    db: AsyncSession,
    golf_data: dict | None = None,
    *,
    only_live: bool = False,
    extra_slugs: tuple[str, ...] = (),
    max_slugs: int = 5,
    redis_client: object | None = None,
) -> list[str]:
    """Pre-build active/featured golf tournament detail payloads (#13436).

    Reuses ONE ``get_golf(db)`` call across all warmed slugs and publishes each
    into Redis + L0 so no live-round reader waits on a cold build.
    """
    if golf_data is None:
        golf_data = await get_golf(db=db)

    tournaments = golf_data.get("tournaments", []) or []
    candidate_slugs: list[str] = []
    seen: set[str] = set()

    def _add_slug(raw_slug: str | None) -> None:
        s = (raw_slug or "").strip()
        if not s or s in seen:
            return
        seen.add(s)
        candidate_slugs.append(s)

    for s in extra_slugs:
        _add_slug(s)

    for t in tournaments:
        if not isinstance(t, dict) or not t.get("name"):
            continue
        is_live = str(t.get("schedule_status") or "").strip().lower() == "in-progress"
        if only_live and not is_live:
            continue
        t_slug = t.get("slug") or _clean_slug(t["name"])
        if is_live:
            _add_slug(t_slug)

    current_ev = golf_data.get("current_event")
    if isinstance(current_ev, dict) and current_ev.get("slug"):
        if not only_live or current_ev.get("schedule_status") == "in-progress" or not candidate_slugs:
            _add_slug(current_ev.get("slug"))

    if not only_live:
        for t in tournaments:
            if not isinstance(t, dict) or not t.get("name"):
                continue
            if t.get("is_tour_event") or t.get("is_major"):
                _add_slug(t.get("slug") or _clean_slug(t["name"]))

        completed_schedule = [
            e
            for e in (golf_data.get("pga_schedule") or [])
            if isinstance(e, dict)
            and e.get("name")
            and str(e.get("status") or "").strip().lower() == "completed"
        ]
        completed_schedule.sort(
            key=lambda e: str(e.get("end_date") or e.get("start_date") or ""),
            reverse=True,
        )
        for e in completed_schedule:
            _add_slug(_clean_slug(e["name"]))

    warmed: list[str] = []
    for s in candidate_slugs[:max_slugs]:
        try:
            payload = await get_golf_tournament(slug=s, db=db, golf_data=golf_data)
            if redis_client is not None:
                golf_tournament_cache.publish_tournament_payload_sync(
                    s, payload, redis_client=redis_client
                )
            else:
                await golf_tournament_cache.publish_tournament_payload_async(s, payload)
            warmed.append(s)
        except Exception:
            logger.debug("Golf tournament warm failed for slug=%s", s, exc_info=True)
    return warmed


@router.get("/tournaments/{slug}")
async def get_golf_tournament_cached(
    slug: str,
    response: Response,
    fresh: bool = Query(False),
    db: AsyncSession = Depends(get_db),
):
    payload, cache_state = await get_golf_tournament_cached_payload(
        slug=slug, db=db, fresh=fresh
    )
    response.headers["X-Feed-Cache"] = cache_state
    return payload


async def get_golf_tournament(
    slug: str,
    db: AsyncSession = Depends(get_db),
    golf_data: dict | None = None,
):
    """Get detailed tournament data for a specific golf tournament."""
    # LAT-P186/#1107: the comment that used to sit here said "Reuse get_golf() for
    # its caching and aggregation" — and `get_golf()` has NO caching. The caching is
    # `get_golf_cached()`, its sibling thirty lines up, which is what `GET /api/golf`
    # is wired to. `_build_completed_tournament` carried the same wrong belief in its
    # own comment ("already cached") and called `get_golf()` a SECOND time in the same
    # request to read one field off the result, so a completed tournament paid the
    # entire listing rebuild TWICE.
    #
    # MEASURED on production 2026-09-01, `x-timing-split`, median of 5:
    #     /api/golf/tournaments/us-open       2,076 ms wall   1,556 ms app   q=19
    #     /api/golf/tournaments/the-masters   1,795 ms wall   1,391 ms app   q=18
    #     /api/golf            (cached)          45 ms wall       0 ms db    q=0
    # `app` dominates every slug: the rebuild is mostly Python over every open golf
    # market's eagerly-loaded outcomes, plus up to three DataGolf schedule fetches.
    #
    # 🔴 THIS CALL DELIBERATELY STAYS ON THE LIVE `get_golf()`. DO NOT "OPTIMISE" IT TO
    # `get_golf_cached()`. That was tried and CERT-686 BLOCKED it, correctly:
    #   - during play the DataGolf task writes `FuturesOutcome.current_probability`
    #     every 90 SECONDS, while `bainluck:category:golf` is produced hourly with a
    #     7,200 s TTL. Sourcing the winner field from it makes the headline "who wins?"
    #     number lag by up to an hour, and up to two after a missed precompute. An
    #     exact-SHA probe held a cached 18% against a live 61% leaderboard row.
    #   - `fuse_golf_live()` overlays position/score/thru/round ONLY. It never replaces
    #     `probability`, so nothing downstream repairs the staleness.
    #   - a cached still-open entry is also found BEFORE the completed-market fallback
    #     below, which keeps pre-settlement probabilities on screen after the database
    #     already has a winner.
    # The freshness evidence that argued for the cache measured `futures_odds_snapshots`
    # cadence on UPCOMING tournaments and mistook it for the freshness of the live
    # field. Wrong table, wrong state. A cached read here needs a live-winner overlay
    # and a settlement bypass first — it is not a one-word swap.
    #
    # What this queue DOES remove is the DUPLICATE: the listing is built ONCE per
    # request and handed to `_build_completed_tournament` instead of rebuilt there.
    if golf_data is None:
        golf_data = await get_golf(db=db)

    tournaments = golf_data.get("tournaments", [])

    # Find matching tournament by slug
    tournament = None
    for t in tournaments:
        t_slug = t.get("slug") or _clean_slug(t["name"])
        if t_slug == slug:
            tournament = t
            break

    if not tournament:
        # Fallback: tournament may have completed and its markets closed.
        # Query closed/resolved markets directly to serve completed tournament data.
        tournament = await _build_completed_tournament(slug, db, golf_data=golf_data)
        if not tournament:
            raise HTTPException(status_code=404, detail=f"Tournament '{slug}' not found")

    # Sub-group markets by type (winner, top_5, top_10, etc.)
    market_ids = tournament.get("market_ids", [])
    market_names = tournament.get("market_names", [])

    # Build market_id -> market_name mapping
    id_to_name: dict[int, str] = {}
    if len(market_ids) == len(market_names):
        id_to_name = dict(zip(market_ids, market_names))

    # Group by type
    market_groups: dict[str, dict] = {}
    for mid in market_ids:
        mname = id_to_name.get(mid, "")
        type_key, label = _tournament_market_type(mname)
        if type_key not in market_groups:
            market_groups[type_key] = {
                "type": type_key,
                "label": label,
                "market_ids": [],
                "market_names": [],
            }
        market_groups[type_key]["market_ids"].append(mid)
        market_groups[type_key]["market_names"].append(mname)

    # Order: winner first, then top_5/10/20/40, make_cut, round_leader, other
    type_order = ["winner", "top_5", "top_10", "top_20", "top_40", "make_cut", "round_leader", "other"]
    sorted_groups = sorted(
        market_groups.values(),
        key=lambda g: type_order.index(g["type"]) if g["type"] in type_order else 99
    )

    # LAT-P192/#2012: market_id -> source, fetched AT MOST ONCE per request.
    #
    # (#1107, cited by the notes above and by two cycles of golf-latency work, has
    # been CLOSED-as-completed since 2026-08-10 on its own production proof. The
    # open issue for this page's latency is #2012.)
    #
    # Three blocks below each used to issue their own
    # `SELECT id, source FROM futures_markets WHERE id IN (...)` — the placement
    # grid (#954), the round markets, and the related-futures cards (#956/#957).
    # Every one of those id sets is drawn from `sorted_groups`, hence a subset of
    # this tournament's `market_ids`, and two of them genuinely OVERLAP: a
    # `round_leader` market is claimed by the placement block AND by
    # `round_market_kinds`, so its source row was read twice.
    #
    # Set-equivalent at every read site by construction: all three maps are only
    # ever consulted as `.get(<mid>)` keyed by an id from that block's own group,
    # never iterated, sized or `.values()`-ed, so a whole-tournament map cannot
    # change an answer — only the number of round trips. A guard pins that read
    # shape so a future edit cannot quietly make the superset observable.
    #
    # Sized honestly: `app` dominates `db` on this route (2,076 ms wall /
    # 1,556 ms app / q=19 on `us-open`, production 2026-09-01, median of 5), so
    # this is two of nineteen queries, not the headline. It is committed because
    # it is free, not because it is large.
    #
    # Lazy on purpose. Hoisting the query unconditionally would ADD a round trip
    # to every tournament that has none of the three groups; those requests issue
    # zero today and must keep doing so.
    _source_by_market_id: dict[int, str] = {}
    _source_map_loaded = False

    async def _market_source_map() -> dict[int, str]:
        nonlocal _source_map_loaded
        if not _source_map_loaded:
            _source_map_loaded = True
            if market_ids:
                _src_rows = await db.execute(
                    select(FuturesMarket.id, FuturesMarket.source).where(
                        FuturesMarket.id.in_(market_ids)
                    )
                )
                _source_by_market_id.update({row[0]: row[1] for row in _src_rows.all()})
        return _source_by_market_id

    # Find the winner market for the evolution chart. The RANKING is policy and
    # lives in `app.utils.golf_evolution_market` (pure, no session — ruling 005);
    # what stays here is fetching the three facts it ranks on.
    evolution_market_id = tournament.get("winner_market_id")
    # #8381: a cup never enters the golfer ranking below — its chart is the two
    # teams or nothing (see `select_team_match_play_evolution_market`). The
    # outcome read only runs for a cup whose h2h list does not already name the
    # team market, i.e. a completed cup.
    team_match_play = is_team_match_play_key(tournament.get("key"))
    if team_match_play:
        cup_outcome_names: dict[int, list[str]] = {}
        if market_ids and not select_team_side_matchup(tournament.get("h2h_matchups")):
            cup_outcome_rows = (
                await db.execute(
                    select(FuturesOutcome.market_id, FuturesOutcome.name).where(
                        FuturesOutcome.market_id.in_(market_ids)
                    )
                )
            ).all()
            for mid, oname in cup_outcome_rows:
                cup_outcome_names.setdefault(mid, []).append(oname)
        evolution_market_id = select_team_match_play_evolution_market(
            tournament.get("h2h_matchups"), market_ids, cup_outcome_names
        )
    for g in sorted_groups:
        if evolution_market_id is not None:
            break
        if not team_match_play and g["type"] == "winner" and g["market_ids"]:
            # LAT-P020/#1107: this ranking used to issue THREE queries PER candidate
            # market from inside the loop — an outcome count, a snapshot count, and a
            # graded-winner lookup. Two of the three are semi-joins against
            # `futures_odds_snapshots`, so the cost scaled with the number of winner
            # markets a major carries, and majors carry the most.
            #
            # MEASURED in production 2026-08-09 by diffing `pg_stat_statements` around
            # a single cold request (`event:golf:pga-championship`, 18.77s wall, 200):
            #     count(futures_odds_snapshots) semi-join   6,951 ms / 7 calls  <- here
            #     futures_markets golf scan (phase 1)       4,839 ms / 1 call
            #     futures_markets full-column selects       3,926 ms / 2 calls
            #
            # TWO separate defects hide in that 6,951 ms, and batching alone fixes
            # only the smaller one. Timing the two shapes against each other on real
            # market ids showed the per-market cost is NOT evenly spread: five Open
            # winner markets cost 4,803 ms cold, of which 4,721 ms was ONE market
            # (datagolf, 193,981 snapshot rows). Collapsing N round trips into one
            # grouped query does not avoid that scan — both shapes read the same rows.
            #
            # What avoids it is ORDER. See the note below the outcome-count fetch:
            # the count only breaks ties among UNGRADED markets, and every completed
            # major is graded, so the expensive input was being computed and then
            # discarded. Batching is kept because it removes the per-market scaling
            # (a guard asserts it), but the laziness is the part that pays.
            #
            # Set-identical by construction: the same candidates are filtered by the
            # same predicates in the same order, and the ranking itself is untouched —
            # it moved to `app.utils.golf_evolution_market` and now reads its facts
            # from dicts. Ties still resolve as before (`>` keeps the FIRST richest,
            # `>=` lets the LAST qualifying resolve win), and an equivalence test pins
            # the split policy against a transcription of the loop it replaced.
            candidate_ids = contender_candidates(g["market_ids"], id_to_name)

            # Outcome counts filter out non-golfer markets ("League of Winner" with 3
            # outcomes, Yes/No binaries, etc.) before the snapshot work is paid for.
            outcome_counts: dict[int, int] = {}
            if candidate_ids:
                outcome_counts = {
                    mid: n
                    for mid, n in (
                        await db.execute(
                            select(
                                FuturesOutcome.market_id,
                                sqlfunc.count(FuturesOutcome.id),
                            )
                            .where(FuturesOutcome.market_id.in_(candidate_ids))
                            .group_by(FuturesOutcome.market_id)
                        )
                    ).all()
                }
            eligible_ids = eligible_candidates(candidate_ids, outcome_counts)

            # ORDER MATTERS, and it is the second half of the fix. Resolution
            # DECIDES whenever it produces an answer, and its input is one price per
            # market; richness only breaks a tie among ungraded markets, and its
            # input is a count over every snapshot of every outcome. Measured in
            # production 2026-08-09 on the same eleven golf winner markets:
            #     graded-winner last price, all 11 markets   613 ms   (one query)
            #     snapshot count, ONE fat market             4,721 ms (cold)
            # `futures_odds_snapshots` holds 193,981 rows for a single long-lived
            # golf winner market, and both majors' markets grade at 0.895-0.9995 —
            # so the old code paid the 4.7s count on every completed major and then
            # threw the answer away, because `resolved_best_id or best_id` had
            # already been decided by the cheap half.
            winner_last: dict[int, object] = {}
            if eligible_ids:
                # DISTINCT ON is the batched form of the old per-market
                # `ORDER BY captured_at DESC LIMIT 1`, and it keeps the same
                # "latest snapshot across the market's winner outcomes" semantics.
                winner_last = {
                    mid: prob
                    for mid, prob in (
                        await db.execute(
                            select(
                                FuturesOutcome.market_id,
                                FuturesOddsSnapshot.probability,
                            )
                            .select_from(FuturesOutcome)
                            .join(
                                FuturesOddsSnapshot,
                                FuturesOddsSnapshot.outcome_id == FuturesOutcome.id,
                            )
                            .where(
                                FuturesOutcome.market_id.in_(eligible_ids),
                                FuturesOutcome.is_winner.is_(True),
                            )
                            .order_by(
                                FuturesOutcome.market_id,
                                FuturesOddsSnapshot.captured_at.desc(),
                            )
                            .distinct(FuturesOutcome.market_id)
                        )
                    ).all()
                }

            evolution_market_id = select_by_settled_resolution(
                eligible_ids, winner_last
            )
            if evolution_market_id is None and eligible_ids:
                # Nothing is graded — a live or upcoming tournament.
                # Avoid a full-market COUNT(FuturesOddsSnapshot.id) heap scan (20-58s on
                # live final-round golf tournaments, #13436): single-candidate markets
                # need zero snapshot count, recent picks are memoized 300s, and fallback
                # counts top-10 contenders via index-only COUNT(*) (~0.29s on RSM).
                if len(eligible_ids) == 1:
                    evolution_market_id = eligible_ids[0]
                else:
                    found_pick, cached_pick = golf_tournament_cache.get_cached_richness_pick(
                        eligible_ids
                    )
                    if found_pick:
                        evolution_market_id = cached_pick
                    else:
                        ranked_outcomes = (
                            select(
                                FuturesOutcome.id.label("outcome_id"),
                                FuturesOutcome.market_id.label("market_id"),
                                sqlfunc.row_number()
                                .over(
                                    partition_by=FuturesOutcome.market_id,
                                    order_by=(
                                        FuturesOutcome.current_probability.desc().nulls_last(),
                                        FuturesOutcome.id.asc(),
                                    ),
                                )
                                .label("rn"),
                            )
                            .where(FuturesOutcome.market_id.in_(eligible_ids))
                            .subquery()
                        )
                        snap_counts = {
                            mid: n
                            for mid, n in (
                                await db.execute(
                                    select(
                                        ranked_outcomes.c.market_id,
                                        sqlfunc.count(),
                                    )
                                    .select_from(ranked_outcomes)
                                    .join(
                                        FuturesOddsSnapshot,
                                        FuturesOddsSnapshot.outcome_id
                                        == ranked_outcomes.c.outcome_id,
                                    )
                                    .where(ranked_outcomes.c.rn <= 10)
                                    .group_by(ranked_outcomes.c.market_id)
                                )
                            ).all()
                        }
                        evolution_market_id = select_by_snapshot_richness(
                            eligible_ids, snap_counts
                        )
                        golf_tournament_cache.set_cached_richness_pick(
                            eligible_ids, evolution_market_id
                        )
            break
    if not evolution_market_id and market_ids and not team_match_play:
        evolution_market_id = market_ids[0]

    # Filter movers for this tournament
    all_movers = golf_data.get("biggest_movers", [])
    tournament_movers = [
        m for m in all_movers
        if m.get("tournament_key") == tournament.get("key")
    ]

    # ------------------------------------------------------------------
    # Enrich golfers with Top 5/10/20/Make Cut probabilities from
    # non-winner markets so the grid shows placement odds pre-tournament.
    # ------------------------------------------------------------------
    # Copy golfer dicts so placement enrichment never mutates a caller-shared `golf_data`
    golfers = [dict(g) for g in tournament.get("_all_golfers", tournament.get("golfers", []))]

    placement_market_ids: dict[str, list[int]] = {}  # type_key -> [market_ids]
    for g in sorted_groups:
        if g["type"] in ("top_5", "top_10", "top_20", "top_40", "make_cut", "round_leader"):
            placement_market_ids[g["type"]] = g["market_ids"]

    placement_sources: dict[str, dict[str, dict[str, float]]] = defaultdict(lambda: defaultdict(dict))
    # Checker 8137338395: which base names belong to two players is decided from
    # EVERY identity this page knows, not only from the placement rows that carry
    # a price on this poll. A namesake whose four placement readings were all left
    # out has no priced placement row, and the scan used to stop seeing him: the
    # other man's rows then fell back to the shared name key and both rows read
    # them. The page's own golfer rows name both men by DataGolf id whether or not
    # either has a placement reading.
    def _pl_base_player_key(name: str | None) -> str:
        return _base_player_key(name)

    placement_colliding_bases: set[str] = set()
    _pl_dg_by_base: dict[str, set[int]] = defaultdict(set)
    _pl_dg_by_canon: dict[str, set[int]] = defaultdict(set)
    _pl_canon_by_base: dict[str, set[str]] = defaultdict(set)
    _pl_has_suffix_base: set[str] = set()

    def _note_placement_identity(name: str | None, dg_id) -> None:
        base = _match_key(name or "")
        if not base:
            return
        canon = _canonical_player_key(name or "")
        base_canon = _pl_base_player_key(name or "")
        if canon:
            _pl_canon_by_base[base].add(canon)
            if base_canon and canon != base_canon:
                _pl_has_suffix_base.add(base)
        if isinstance(dg_id, int) and not isinstance(dg_id, bool):
            _pl_dg_by_base[base].add(dg_id)
            if canon:
                _pl_dg_by_canon[canon].add(dg_id)

    def _settle_placement_collisions() -> None:
        for base in set(_pl_canon_by_base) | set(_pl_dg_by_base):
            if len(_pl_dg_by_base.get(base, ())) > 1 or (
                base in _pl_has_suffix_base and len(_pl_canon_by_base.get(base, ())) > 1
            ):
                placement_colliding_bases.add(base)

    def _golfer_placement_key(g: dict, keyed: dict) -> str:
        """The key in `keyed` holding THIS golfer's placement readings, or "".

        On a base name two players share, a row that says who it is (a DataGolf
        id) reads only what is filed under that id: with nothing there his
        readings are missing, and no name can fetch him another man's. A row with
        no id reads its exact spelling, unless two ids share that spelling too.
        """
        g_dg = g.get("dg_id")
        has_id = isinstance(g_dg, int) and not isinstance(g_dg, bool)
        if has_id and f"dg:{g_dg}" in keyed:
            return f"dg:{g_dg}"
        base = _match_key(g.get("name") or "")
        if base and base in placement_colliding_bases:
            canon = _canonical_player_key(g.get("name") or "")
            if has_id or len(_pl_dg_by_canon.get(canon, ())) > 1:
                return ""
            return canon if canon in keyed else ""
        return base if base in keyed else ""

    for g in golfers:
        _note_placement_identity(g.get("name"), g.get("dg_id"))

    if placement_market_ids:
        # Collect all placement market IDs
        all_placement_ids = []
        for ids in placement_market_ids.values():
            all_placement_ids.extend(ids)

        # Query outcomes for these markets in one batch
        placement_result = await db.execute(
            select(FuturesOutcome)
            .where(
                FuturesOutcome.market_id.in_(all_placement_ids),
                FuturesOutcome.current_probability.isnot(None),
            )
        )
        placement_outcomes = placement_result.scalars().all()

        # Build market_id -> type_key lookup
        mid_to_type: dict[int, str] = {}
        for type_key, mids in placement_market_ids.items():
            for mid in mids:
                mid_to_type[mid] = type_key

        # market_id -> source, so placement probs can prefer DataGolf (#954).
        # Shared with the round-market and related-futures blocks below — see
        # `_market_source_map` (LAT-P192). Read only by `.get(o.market_id)`,
        # where `market_id` is one of `all_placement_ids`.
        mid_to_source: dict[int, str] = await _market_source_map()

        # Build match_key -> {type_key: probability} from placement outcomes.
        # DataGolf is the authoritative in-play model; a blind cross-source
        # average blended its well-differentiated make_cut (Scheffler 0.85,
        # Puig 0.40) with the one-sided Polymarket/Kalshi "To Make the Cut"
        # placeholders (compressed ~0.5), flattening Bubble Watch to ~50% for
        # everyone (#954). Prefer DataGolf when present; otherwise keep the
        # prior pairwise-average behavior across non-DataGolf sources.
        placement_probs: dict[str, dict[str, float]] = defaultdict(dict)
        _from_datagolf: dict[str, dict[str, bool]] = defaultdict(dict)
        for o in placement_outcomes:
            _note_placement_identity(
                o.name, parse_datagolf_player_id(getattr(o, "external_id", None))
            )
        _settle_placement_collisions()

        def _placement_lookup_key(name: str | None, dg_id: int | None) -> str:
            base = _match_key(name or "")
            if base and base in placement_colliding_bases:
                if dg_id is not None:
                    return f"dg:{dg_id}"
                return _canonical_player_key(name or "") or base
            return base

        for o in placement_outcomes:
            type_key = mid_to_type.get(o.market_id)
            if not type_key:
                continue
            src_key = mid_to_source.get(o.market_id) or "unknown"
            is_dg = src_key == "datagolf"
            o_dg = parse_datagolf_player_id(getattr(o, "external_id", None)) if is_dg else None
            key = _placement_lookup_key(o.name, o_dg)
            if not key:
                continue
            prob = float(o.current_probability)
            was_dg = _from_datagolf[key].get(type_key, False)
            val, val_dg = _prefer_datagolf_merge(
                placement_probs[key].get(type_key),
                was_dg,
                prob,
                is_dg,
            )
            placement_probs[key][type_key] = val
            _from_datagolf[key][type_key] = val_dg
            if is_dg:
                placement_sources[key][type_key] = {"datagolf": prob}
            elif not was_dg and src_key != "unknown":
                placement_sources[key][type_key][src_key] = prob

        # Merge into golfers (dg_id first, then canonical key for colliding bases)
        def _resolve_golfer_placement_key(g: dict) -> str:
            return _golfer_placement_key(g, placement_probs)

        for g in golfers:
            key = _resolve_golfer_placement_key(g)
            if key and key in placement_probs:
                probs = placement_probs[key]
                g["top_5_prob"] = round(probs["top_5"] * 100, 1) if "top_5" in probs else None
                g["top_10_prob"] = round(probs["top_10"] * 100, 1) if "top_10" in probs else None
                g["top_20_prob"] = round(probs["top_20"] * 100, 1) if "top_20" in probs else None
                g["top_40_prob"] = round(probs["top_40"] * 100, 1) if "top_40" in probs else None
                g["make_cut_prob"] = round(probs["make_cut"] * 100, 1) if "make_cut" in probs else None
                g["round_leader_prob"] = round(probs["round_leader"] * 100, 1) if "round_leader" in probs else None
                # Enforce cross-column monotonicity: Win <= Top5 <= Top10 <= Top20 <= Top40 <= MakeCut
                win = (
                    g["win_prob"]
                    if g.get("win_prob") is not None
                    else (
                        round(float(g["probability"]) * 100, 1)
                        if g.get("probability") is not None
                        else 0
                    )
                )
                for col in ["top_5_prob", "top_10_prob", "top_20_prob", "top_40_prob", "make_cut_prob"]:
                    if g.get(col) is not None and g[col] < win:
                        g[col] = win
                    if g.get(col) is not None:
                        win = g[col]

    # ------------------------------------------------------------------
    # Round-scoped groups (#951 round_top + L2-89 round_leader).
    #   * "Round N Top M Finishers" (DataGolf projections, kind="top")
    #   * "End of Round N Leader" (first/second/third-round leader fields, kind="leader")
    # Both are excluded from the tournament placement grid (round-specific numbers
    # would corrupt the whole-tournament Top-N columns). round_top previously
    # surfaced only as bare ids; round_leader was collapsed into a single averaged
    # phantom `round_leader_prob` that NO surface renders (L2-89 gap). Expose both
    # per-market (round + kind + per-golfer outcomes) so the frontend renders a
    # dedicated per-round panel. Disambiguated by (round, kind, top_n) — no
    # grid-key collision.
    # ------------------------------------------------------------------
    round_top_groups: list[dict] = []
    # Last completed round (0 = none). Computed inside the round block from the
    # graded leaders; hoisted here so the related-futures build below can settle
    # round-scoped scoring props ("Round 1 Scores", "Round 2 Lowest Score") too.
    max_completed_round = 0
    rt_group = next((g for g in sorted_groups if g["type"] == "round_top"), None)
    rl_group = next((g for g in sorted_groups if g["type"] == "round_leader"), None)
    round_market_kinds: dict[int, str] = {}
    for mid in (rt_group or {}).get("market_ids", []):
        round_market_kinds[mid] = "top"
    for mid in (rl_group or {}).get("market_ids", []):
        round_market_kinds[mid] = "leader"
    if round_market_kinds:
        # ------------------------------------------------------------------
        # Field-membership guard (The Open 2026 p0 — the "Tiger Woods" bug).
        # Kalshi "End of Round N Leader" markets carry a ~165-name speculative
        # candidate roster that includes players who are NOT in the field —
        # past champions and celebrities (Tiger Woods, Phil Mickelson, John
        # Daly, Ernie Els) — each floated at a phantom ~0.30 with no opening.
        # The WINNER grid is already protected by the DataGolf invitee filter
        # (`_build_tournament_entry`, has_datagolf branch); the round groups
        # were NOT, so out-of-field names rendered as live round-leader
        # outcomes. `golfers` (== `_all_golfers`) is that same invitee-filtered
        # field, so its `_match_key` set is the authoritative roster. Only
        # trust the filter when DataGolf actually supplied the field (otherwise
        # `golfers` IS the padded source list and filtering is a safe no-op)
        # and the set is non-trivially sized. `_match_key` is the SAME name key
        # the placement-grid merge already uses to line Kalshi outcomes up with
        # DataGolf golfers, so field members key-match reliably.
        # ------------------------------------------------------------------
        has_authoritative_field = "datagolf" in (tournament.get("market_sources") or [])
        field_keys: set[str] = set()
        if has_authoritative_field:
            field_keys = {k for k in (_match_key(g.get("name", "")) for g in golfers) if k}
        apply_field_filter = has_authoritative_field and bool(
            field_keys
            and (
                len(field_keys) >= 20
                or tournament.get("_authoritative_field_applied") is True
            )
        )

        rt_ids = list(round_market_kinds.keys())
        rt_out_result = await db.execute(
            select(FuturesOutcome).where(
                FuturesOutcome.market_id.in_(rt_ids),
                FuturesOutcome.current_probability.isnot(None),
            )
        )
        rt_by_market: dict[int, list] = defaultdict(list)
        for o in rt_out_result.scalars().all():
            rt_by_market[o.market_id].append(o)
        # Shared source map (LAT-P192). `rt_ids` overlaps the placement block's
        # ids — every `round_leader` market is in both — so this was the round
        # trip that most obviously duplicated another. Read only by `.get(mid)`
        # for `mid` in `rt_ids`.
        rt_src = await _market_source_map()

        # Which rounds are OVER — derived from the data itself, no live call.
        # The highest graded-leader round is the last completed round; every
        # round <= it is over. Top-N projection markets carry NO is_winner, so
        # they can only be settled by this cross-market inference, not their own
        # grade. Round leaders self-settle via their own is_winner below.
        def _round_of(_mid: int) -> int | None:
            _m = re.search(r"Round\s+(\d+)", id_to_name.get(_mid, ""), re.I)
            return int(_m.group(1)) if _m else None

        # #1803's terminal case. `_golf_status` is THE assigned-status authority
        # for a tournament dict and already decides the banner the reader sees, so
        # it is imported rather than re-derived here — a status rule living in two
        # places is two rules the moment one is tuned (#1620, filed twelve times by
        # this lane). Lazy import mirrors the existing golf<->event_concept idiom
        # and keeps the cycle safe: event_concept imports golf only inside
        # functions.
        # Top-level import from `golf_status_helpers` (zero-dependency leaf) avoids cycles.

        tournament_settled = _golf_status(tournament) == "settled"

        max_completed_round = _completed_round_ceiling(
            [
                (
                    round_market_kinds.get(_mid, ""),
                    _round_of(_mid),
                    any(bool(_o.is_winner) for _o in _outs),
                )
                for _mid, _outs in rt_by_market.items()
            ],
            tournament_settled=tournament_settled,
        )

        for mid in rt_ids:
            outs = rt_by_market.get(mid)
            if not outs:
                continue  # false-positive-safe: never surface an empty group
            # Settled-means-settled. A round is done when it carries its own
            # graded winner (leader markets) OR its number is <= the last
            # completed round (Top-N projection markets, which never grade
            # themselves — inferred complete from the leaders). A done round must
            # never show live odds on an in-progress tournament: leaders render
            # WHAT HIT (the graded leader); Top-N projections have no single
            # gradeable winner, so the props body suppresses them.
            #
            # #1803: on a CONCLUDED tournament `max_completed_round` is terminal,
            # so every round-scoped market settles here regardless of whether its
            # own leader ever graded. The ungraded ones then render settled with
            # NO winner, which is the honest-empty state (ruling 025) — deliberately
            # not back-filled from probabilities, because a graded winner is a fact
            # and the 80% favourite is a guess.
            _mid_name = id_to_name.get(mid, "")
            _mid_round = _round_of(mid)
            graded_winner = next((o.name for o in outs if o.is_winner), None)
            round_is_over = _mid_round is not None and _mid_round <= max_completed_round
            settled = bool(graded_winner) or round_is_over
            # Drop out-of-field candidates (never the graded winner, which is
            # authoritative even if a name key somehow misses the roster).
            field_outs = [
                o for o in outs
                if _round_outcome_in_field(
                    o.name, bool(o.is_winner), field_keys, apply_field_filter
                )
            ]
            if not field_outs:
                continue  # whole group was out-of-field noise — surface nothing
            name = _mid_name
            kind = round_market_kinds[mid]
            rnd = _mid_round
            if kind == "top":
                tn_m = re.search(r"Top\s+(\d+)", name, re.I)
                top_n = int(tn_m.group(1)) if tn_m else None
                label = f"Top {top_n} Finishers" if top_n else "Top Finishers"
            else:
                top_n = None
                label = "Round Leader"
            outcomes = sorted(
                (
                    {
                        "name": o.name,
                        "probability": round(float(o.current_probability), 3),
                        # L2-121: opening probability = the pregame mark the concept
                        # page's PropsSection renders as THE SCRIPT (opening → current
                        # divergence). Already loaded on the ORM row (zero new query);
                        # None where the polling pipeline never captured an opening.
                        "opening_probability": (
                            round(float(o.opening_probability), 4)
                            if o.opening_probability is not None
                            else None
                        ),
                    }
                    for o in field_outs
                ),
                key=lambda x: x["probability"],
                reverse=True,
            )[:10]
            round_top_groups.append(
                {
                    "market_id": mid,
                    "market_name": name,
                    "round": rnd,
                    "top_n": top_n,
                    "kind": kind,
                    "label": label,
                    "source": "datagolf_model" if rt_src.get(mid) == "datagolf" else rt_src.get(mid, ""),
                    "outcomes": outcomes,
                    "settled": settled,
                    "graded_winner": graded_winner,
                }
            )
        # Within a round: leader field first, then Top-N ascending.
        round_top_groups.sort(
            key=lambda g: (
                g["round"] or 99,
                0 if g["kind"] == "leader" else 1,
                g["top_n"] or 99,
            )
        )

    # ------------------------------------------------------------------
    # Build "Related Futures" — tournament-specific markets NOT in the grid.
    # These are H2H matchups, nationality props, hole-in-one, bogey-free, etc.
    # ------------------------------------------------------------------
    other_group = next((g for g in sorted_groups if g["type"] == "other"), None)
    related_futures = []
    if other_group and other_group["market_ids"]:
        other_outcomes_result = await db.execute(
            select(FuturesOutcome)
            .options(selectinload(FuturesOutcome.market))
            .where(
                FuturesOutcome.market_id.in_(other_group["market_ids"]),
                FuturesOutcome.current_probability.isnot(None),
            )
            .order_by(FuturesOutcome.current_probability.desc())
        )
        other_outcomes = other_outcomes_result.scalars().all()

        # Group outcomes by market
        from collections import defaultdict as _defaultdict
        outcomes_by_market: dict[int, list] = _defaultdict(list)
        for o in other_outcomes:
            outcomes_by_market[o.market_id].append({
                "name": o.name,
                "probability": round(float(o.current_probability), 4) if o.current_probability is not None else None,
                "american_odds": o.current_american_odds,
                # #16771: carry explicit settlement proof so settled prop cards never
                # mistake an ungraded 0.999/0.001 prediction for a final result.
                "is_winner": o.is_winner if isinstance(getattr(o, "is_winner", None), bool) else None,
                # #10248 D5 — `reader_change_24h`.
                "probability_change_24h": (
                    round(float(chg), 4)
                    if (chg := reader_change_24h(
                        o.market, o.id, o.current_probability, o.probability_change_24h
                    ))
                    else None
                ),
                # L2-121: pregame mark for the concept page PropsSection (see round
                # groups above). Free — the ORM row is already loaded.
                "opening_probability": (
                    round(float(o.opening_probability), 4)
                    if o.opening_probability is not None
                    else None
                ),
            })

        # market_id -> source for cross-source dedup + per-card attribution (#956/#957).
        # Shared source map (LAT-P192); read only by `.get(mid, "unknown")` for
        # `mid` in `other_group["market_ids"]`.
        other_mid_to_source: dict[int, str] = await _market_source_map()

        def _lead_prob(outcomes: list) -> float | None:
            """Representative probability for a card — the 'Yes' side of a binary
            question, else the top outcome (used for the cross-source comparison)."""
            for o in outcomes:
                if (o.get("name") or "").strip().lower() == "yes":
                    return o.get("probability")
            return outcomes[0]["probability"] if outcomes else None

        # #956: collapse cross-source duplicates (e.g. the two playoff cards) into
        # ONE card. Keep the highest-priority source's outcomes; expose every
        # source's probability under `sources` so the card can show "Poly 27% /
        # Kalshi 22%" instead of two stacked, disagreeing cards.
        grouped_related: dict[str, dict] = {}
        for mid in other_group["market_ids"]:
            if mid not in outcomes_by_market:
                continue
            mname = id_to_name.get(mid, "")
            # Settled-means-settled: a round-scoped scoring prop ("Round 1
            # Scores", "Round 2 Lowest Score") for a round that is already over
            # must not keep showing live odds. These are multi-winner fields /
            # ladders with no single gradeable result, so drop them entirely
            # (they'd otherwise render live in Props and Scoring & Records). The
            # live/future round ("End of Round 4 …") and tournament-wide records
            # ("Lowest Round Score") carry no completed-round match and survive.
            if _round_scoped_market_complete(mname, max_completed_round):
                continue
            src = other_mid_to_source.get(mid, "unknown")
            key = _related_dedup_key(mname)
            entry = {
                "market_id": mid,
                "market_name": mname,
                "source": src,
                "outcomes": outcomes_by_market[mid],
            }
            source_row = {
                "source": src,
                "market_id": mid,
                "probability": _lead_prob(outcomes_by_market[mid]),
            }
            existing = grouped_related.get(key)
            if existing is None:
                entry["sources"] = [source_row]
                grouped_related[key] = entry
            else:
                existing["sources"].append(source_row)
                # Keep the higher-priority source's card as the primary.
                cur_pri = _RELATED_SOURCE_PRIORITY.get(existing["source"], 99)
                new_pri = _RELATED_SOURCE_PRIORITY.get(src, 99)
                if new_pri < cur_pri:
                    sources = existing["sources"]
                    entry["sources"] = sources
                    grouped_related[key] = entry
        for entry in grouped_related.values():
            # Drop the single-source `sources` list when there's nothing to compare.
            if len(entry.get("sources", [])) <= 1:
                entry.pop("sources", None)
            related_futures.append(entry)

    # #16769: enrich golfers with live scoring, cut line, multi-finish marks,
    # verified headshots, and 1-hour movement from the blended timeline when live.
    live_meta = tournament.get("_live_metadata") or {}
    live_state_preview = resolve_golf_tournament_state(tournament, live_meta)
    recent_timeline_points: list[dict] | None = None
    if live_state_preview in ("in_play", "delayed") and market_ids and golfers:
        recent_timeline_points = await _load_recent_golf_timeline_points(
            tourn_key=tournament.get("key") or slug,
            tournament=tournament,
            golfers=golfers,
            market_ids=market_ids,
            live_meta=live_meta,
            db=db,
        )
    # Pass placement_sources keyed by dg_id, canonical name, and norm name
    # so colliding base names never borrow another golfer's placement marks.
    # `_norm_lb_name` imported at top level from `golf_status_helpers`.

    norm_placement_sources: dict[str, dict] = {}
    for g in golfers:
        g_name = g.get("name")
        if not g_name:
            continue
        g_dg = g.get("dg_id")
        if isinstance(g_dg, int) and not isinstance(g_dg, bool) and f"dg:{g_dg}" in placement_sources:
            norm_placement_sources[f"dg:{g_dg}"] = dict(placement_sources[f"dg:{g_dg}"])
        else:
            canon = _canonical_player_key(g_name)
            if canon and canon in placement_sources:
                norm_placement_sources[canon] = dict(placement_sources[canon])
            else:
                norm_placement_sources[_norm_lb_name(g_name)] = dict(
                    placement_sources.get(_match_key(g_name), {})
                )
    win_market_ids = [
        mid
        for grp in sorted_groups
        if grp.get("type") in ("winner", "win")
        for mid in (grp.get("market_ids") or ())
    ]
    pre_tournament_baselines, champion_lowest_in_play_prob = (
        await _load_golf_expectation_context(
            tournament=tournament,
            live_state=live_state_preview,
            live_meta=live_meta,
            winner_market_ids=win_market_ids,
            db=db,
        )
    )
    live_summary = enrich_tournament_live_payload(
        tournament,
        golfers,
        live_meta=live_meta,
        placement_sources=norm_placement_sources,
        timeline_points=recent_timeline_points,
        pre_tournament_baselines=pre_tournament_baselines,
        champion_lowest_in_play_prob=champion_lowest_in_play_prob,
    )

    return {
        "tournament": {
            "name": tournament["name"],
            "slug": slug,
            "key": tournament.get("key"),
            "is_major": tournament.get("is_major", False),
            "is_womens": tournament.get("is_womens", False),
            "start_date": tournament.get("start_date"),
            "end_date": tournament.get("end_date"),
            "venue": tournament.get("venue"),
            "location": tournament.get("location"),
            "schedule_status": tournament.get("schedule_status"),
            "champion": tournament.get("champion"),
            "commence_time": tournament.get("commence_time"),
            "resolution_date": tournament.get("resolution_date"),
            "live_state": live_summary["live_state"],
            "current_round": live_summary["current_round"],
            "cut_line": live_summary["cut_line"],
            "leaderboard_updated_at": live_summary["leaderboard_updated_at"],
            "play_status": live_summary["play_status"],
            "delay_reason": live_summary["delay_reason"],
            "champion_recap": live_summary["champion_recap"],
        },
        "golfers": golfers,
        "markets": sorted_groups,
        **({"overflow_outcomes": tournament["overflow_outcomes"]} if tournament.get("overflow_outcomes") else {}),
        "related_futures": related_futures,
        "evolution_market_id": evolution_market_id,
        "biggest_movers": tournament_movers,
        "movers_1h": live_summary["movers_1h"],
        "h2h_matchups": tournament.get("h2h_matchups", []),
        "round_top_groups": round_top_groups,
    }


async def _load_golf_expectation_context(
    *,
    tournament: dict,
    live_state: str,
    live_meta: dict,
    winner_market_ids: list[int],
    db: AsyncSession,
) -> tuple[dict[str, float], float | None]:
    """Load pre-tee-off win baselines and settled champion in-play low (#16771).

    Reads only winner-market snapshots; skips snapshot SQL on live tournaments
    without live leaderboard rows (matching ``_load_recent_golf_timeline_points``
    and #13436). Returns ``({}, None)`` gracefully when snapshot history is
    absent so callers fall back cleanly to ``opening_probability`` or explicit
    ``None`` (never fabricating ``0.0``).

    Baselines are keyed by normalized name, except for a name that two DataGolf
    ids share: those players are keyed ``dg:<id>`` and the shared name is no key.
    The settled champion is known by name only, so a champion whose name two ids
    share has no in-play low either.
    """
    if not winner_market_ids:
        return {}, None
    from app.utils.event_concept import (
        _golf_leaderboard_has_live_rows,
        _norm_player_name as _norm_lb_name,
    )

    def _parse_dt(raw: Any) -> datetime | None:
        if isinstance(raw, datetime):
            return _ensure_utc(raw)
        if isinstance(raw, str) and raw.strip():
            try:
                return _ensure_utc(datetime.fromisoformat(raw.strip().replace("Z", "+00:00")))
            except ValueError:
                return None
        return None

    def _is_non_midnight(dt: datetime | None) -> bool:
        return dt is not None and (
            dt.hour != 0 or dt.minute != 0 or dt.second != 0 or dt.microsecond != 0
        )

    pregame_dt = _parse_dt(tournament.get("pregame_as_of"))
    pregame_basis = str(tournament.get("pregame_cutoff_basis") or "").strip().lower() or None
    raw_comm_dt = _parse_dt(tournament.get("commence_time"))
    raw_start_dt = _parse_dt(tournament.get("start_date"))
    has_recorded_first_play = (
        pregame_dt is not None
        and pregame_basis != "start_date"
        and (pregame_basis is not None or _is_non_midnight(pregame_dt))
    )
    # Checker #8188802635 / Coordinator #8192160724 / Checker #8198598144:
    # - Keep the documented Pregame midnight-UTC date fallback separate from
    #   evidence that play had started.
    # - When neither a recorded first-play instant nor a matching schedule
    #   start_date exists, raw market commence_time may be a listing or closing
    #   time: withhold snapshot-based Pregame (falling back to opening_probability)
    #   and withhold Lowest Live Win % (None).
    if has_recorded_first_play or raw_start_dt is not None:
        commence_dt = _resolve_golf_timeline_commence_dt(
            tournament,
            now=datetime.now(timezone.utc),
            is_completed=(live_state == "settled"),
        )
    else:
        commence_dt = None
    live_start_dt: datetime | None = None
    if has_recorded_first_play:
        live_start_dt = pregame_dt
    elif (
        raw_start_dt is not None
        and _is_non_midnight(raw_comm_dt)
        and raw_comm_dt.date() == raw_start_dt.date()
    ):
        live_start_dt = raw_comm_dt
    actual_end_dt = _parse_dt(tournament.get("actual_resolution_date"))
    end_dt = _parse_dt(tournament.get("resolution_date"))
    if end_dt is None and tournament.get("end_date"):
        end_dt = _parse_dt(f"{str(tournament['end_date'])[:10]}T23:59:59.999999+00:00")
    if actual_end_dt is not None and (
        actual_end_dt.hour != 0
        or actual_end_dt.minute != 0
        or actual_end_dt.second != 0
        or actual_end_dt.microsecond != 0
    ):
        end_dt = actual_end_dt
    elif end_dt is not None and (
        end_dt.hour == 0
        and end_dt.minute == 0
        and end_dt.second == 0
        and end_dt.microsecond == 0
    ):
        # Scheduled end_date is stored as midnight UTC at the START of the final day;
        # extend through the end of that day so final-round readings are included.
        end_dt = end_dt.replace(hour=23, minute=59, second=59, microsecond=999999)
    # A verified settlement timestamp is an exact upper bound (even at 00:00:00 UTC —
    # never expand a real settled_at to 23:59:59.999999).
    settled_dt = _parse_dt(tournament.get("settled_at"))
    if settled_dt is not None:
        end_dt = min(end_dt, settled_dt) if end_dt is not None else settled_dt

    try:
        outcome_rows = (
            await db.execute(
                select(
                    FuturesOutcome.id,
                    FuturesOutcome.name,
                    FuturesOutcome.opening_probability,
                    FuturesOutcome.external_id,
                ).where(FuturesOutcome.market_id.in_(winner_market_ids))
            )
        ).all()
        if not outcome_rows:
            return {}, None

        # Checker 8137574349: two DataGolf ids can carry one spelling (DataGolf's
        # names are accent-folded on the way in, and two players can simply share
        # a name). Filing both under the name averaged a 10% and a 50% opening
        # into 30% for each of them. A name that two ids share is therefore not a
        # key at all: each DataGolf row is filed under its own id (`dg:<id>`),
        # and a row with no id under that name (a venue's) could be either man,
        # so it is filed nowhere and that baseline stays missing.
        dg_ids_by_norm: dict[str, set[int]] = {}
        for _oid, oname, _open_p, ext_id in outcome_rows:
            row_dg = parse_datagolf_player_id(ext_id)
            if oname and row_dg is not None:
                dg_ids_by_norm.setdefault(_norm_lb_name(str(oname)), set()).add(row_dg)
        shared_norms = {norm for norm, ids in dg_ids_by_norm.items() if len(ids) > 1}

        oid_to_norm: dict[int, str] = {}
        opening_by_norm: dict[str, list[float]] = {}
        for oid, oname, open_p, ext_id in outcome_rows:
            if oid is None or not oname:
                continue
            norm = _norm_lb_name(str(oname))
            if not norm:
                continue
            if norm in shared_norms:
                row_dg = parse_datagolf_player_id(ext_id)
                if row_dg is None:
                    continue
                norm = f"dg:{row_dg}"
            oid_to_norm[int(oid)] = norm
            if open_p is not None:
                try:
                    val = float(open_p)
                    if 0.0 <= val <= 1.0:
                        opening_by_norm.setdefault(norm, []).append(val)
                except (TypeError, ValueError):
                    # Skip malformed opening probabilities so unavailable baselines remain None.
                    logger.debug(
                        "Skipping non-numeric opening_probability %r for outcome %s",
                        open_p,
                        oid,
                    )

        if not oid_to_norm:
            return {}, None

        baselines: dict[str, float] = {}
        can_query_snapshots = live_state in ("pre_tournament", "settled") or (
            _golf_leaderboard_has_live_rows(live_meta.get("leaderboard"))
        )
        if commence_dt is not None and can_query_snapshots:
            pre_snaps = (
                await db.execute(
                    select(
                        FuturesOddsSnapshot.outcome_id,
                        FuturesOddsSnapshot.captured_at,
                        FuturesOddsSnapshot.probability,
                    )
                    .where(
                        FuturesOddsSnapshot.outcome_id.in_(list(oid_to_norm.keys())),
                        FuturesOddsSnapshot.captured_at <= commence_dt,
                        FuturesOddsSnapshot.probability.isnot(None),
                    )
                    .order_by(FuturesOddsSnapshot.captured_at.desc())
                    .limit(GOLF_TIMELINE_MAX_SQL_ROWS)
                )
            ).all()
            latest_pre_by_oid: dict[int, float] = {}
            for oid, _cap, prob in pre_snaps:
                oid_int = int(oid)
                if oid_int in latest_pre_by_oid or prob is None:
                    continue
                val = float(prob)
                if 0.0 <= val <= 1.0:
                    latest_pre_by_oid[oid_int] = val
            pre_vals_by_norm: dict[str, list[float]] = {}
            for oid_int, val in latest_pre_by_oid.items():
                pre_vals_by_norm.setdefault(oid_to_norm[oid_int], []).append(val)
            for norm, vals in pre_vals_by_norm.items():
                baselines[norm] = round(sum(vals) / len(vals), 4)

        for norm, vals in opening_by_norm.items():
            if norm not in baselines and vals:
                baselines[norm] = round(sum(vals) / len(vals), 4)

        champ_low: float | None = None
        champion = str(tournament.get("champion") or "").strip()
        if live_state == "settled" and champion and live_start_dt is not None:
            champ_norm = _norm_lb_name(champion)
            champ_oids = [oid for oid, n in oid_to_norm.items() if n == champ_norm]
            if champ_oids:
                if settled_dt is None:
                    m_rows = (
                        await db.execute(
                            select(
                                FuturesMarket.id,
                                FuturesMarket.settled_at,
                                FuturesMarket.source,
                                FuturesMarket.status,
                            ).where(
                                FuturesMarket.id.in_(winner_market_ids),
                                FuturesMarket.status == "resolved",
                                FuturesMarket.settled_at.isnot(None),
                            )
                        )
                    ).all()
                    if m_rows:
                        w_rows = (
                            await db.execute(
                                select(
                                    FuturesOutcome.market_id,
                                    FuturesOutcome.is_winner,
                                    FuturesOutcome.resolution_source,
                                ).where(FuturesOutcome.market_id.in_([r[0] for r in m_rows]))
                            )
                        ).all()
                        by_mid: dict[int, list[tuple[bool | None, str | None]]] = {}
                        for wmid, w_is_win, w_src in w_rows:
                            by_mid.setdefault(int(wmid), []).append((w_is_win, w_src))
                        verified_times: list[datetime] = []
                        for mid, m_settled, m_source, m_status in m_rows:
                            winners = [o for o in by_mid.get(int(mid), []) if o[0] is True]
                            if len(winners) != 1:
                                continue
                            win_stub = SimpleNamespace(
                                is_winner=winners[0][0],
                                resolution_source=winners[0][1],
                                current_probability=1.0,
                            )
                            mkt_stub = SimpleNamespace(source=m_source, status=m_status)
                            if (
                                futures_outcome_source_mark(
                                    mkt_stub, win_stub, {}, served_settled=True
                                )["state"]
                                == "settled"
                            ):
                                parsed_s = _parse_dt(m_settled)
                                if parsed_s is not None:
                                    verified_times.append(parsed_s)
                        if verified_times:
                            settled_dt = min(verified_times)
                            end_dt = min(end_dt, settled_dt) if end_dt is not None else settled_dt
                clauses = [
                    FuturesOddsSnapshot.outcome_id.in_(champ_oids),
                    FuturesOddsSnapshot.captured_at >= live_start_dt,
                    FuturesOddsSnapshot.probability.isnot(None),
                    FuturesOddsSnapshot.probability > 0.0,
                    FuturesOddsSnapshot.probability < 1.0,
                ]
                if end_dt is not None:
                    clauses.append(FuturesOddsSnapshot.captured_at <= end_dt)
                min_val = (
                    await db.execute(
                        select(sqlfunc.min(FuturesOddsSnapshot.probability)).where(*clauses)
                    )
                ).scalar_one_or_none()
                if min_val is not None and 0.0 < float(min_val) < 1.0:
                    champ_low = float(min_val)

        return baselines, champ_low
    except Exception:
        logger.debug("Golf expectation baseline load skipped", exc_info=True)
        return {}, None


async def _load_recent_golf_timeline_points(
    *,
    tourn_key: str,
    tournament: dict,
    golfers: list[dict],
    market_ids: list[int],
    live_meta: dict,
    db: AsyncSession,
) -> list[dict] | None:
    """Build bounded 2-hour blended timeline points for 1-hour live movers (#16769)."""
    # `_golf_leaderboard_has_live_rows` imported at top level from `golf_status_helpers`.

    if not _golf_leaderboard_has_live_rows(live_meta.get("leaderboard")):
        return None
    try:
        loaded_mkts = (
            await db.execute(
                select(FuturesMarket)
                .options(selectinload(FuturesMarket.outcomes))
                .where(FuturesMarket.id.in_(market_ids))
            )
        ).scalars().unique().all()
        detached = [detach_winner_market(m) for m in loaded_mkts if m is not None]
        active_mkts = _active_timeline_markets(tourn_key, detached)
        outcome_ids = [
            int(o.id)
            for m in active_mkts
            for o in (getattr(m, "outcomes", None) or ())
            if getattr(o, "id", None) is not None
        ]
        if not outcome_ids:
            return None
        now = datetime.now(timezone.utc)
        floor = now - timedelta(hours=2)
        snap_rows = (
            await db.execute(
                select(
                    FuturesOddsSnapshot.outcome_id,
                    FuturesOddsSnapshot.captured_at,
                    FuturesOddsSnapshot.valid_until,
                    FuturesOddsSnapshot.probability,
                    FuturesOddsSnapshot.yes_bid,
                    FuturesOddsSnapshot.yes_ask,
                )
                .where(
                    FuturesOddsSnapshot.outcome_id.in_(outcome_ids),
                    or_(
                        FuturesOddsSnapshot.captured_at >= floor,
                        FuturesOddsSnapshot.valid_until >= floor,
                    ),
                )
                .order_by(FuturesOddsSnapshot.captured_at.asc())
                .limit(GOLF_TIMELINE_MAX_SQL_ROWS)
            )
        ).all()
        if not snap_rows:
            return None
        readings = [
            SnapshotReading(
                outcome_id=int(r[0]),
                captured_at=_ensure_utc(r[1]),
                valid_until=_ensure_utc(r[2]) if r[2] is not None else None,
                probability=float(r[3]) if r[3] is not None else None,
                yes_bid=float(r[4]) if r[4] is not None else None,
                yes_ask=float(r[5]) if r[5] is not None else None,
            )
            for r in snap_rows
            if r[1] is not None and (r[3] is not None or (r[4] is not None and r[5] is not None))
        ]
        if len(readings) < 2:
            return None
        plain_entry = {
            "key": tourn_key,
            "name": tournament.get("name") or tourn_key,
            "market_ids": list(market_ids),
            "market_sources": list(tournament.get("market_sources") or []),
            "golfers": [dict(g) for g in golfers],
            "_all_golfers": [dict(g) for g in golfers],
        }
        evaluator = prepare_golf_timeline_evaluator(tourn_key, detached)
        timeline_payload = build_golf_blended_timeline(
            tourn_key,
            detached,
            plain_entry,
            readings,
            evaluate_bucket=evaluator,
            match_key_fn=_match_key,
            top=min(20, max(10, len(golfers))),
            hours=2,
            full_range=False,
            is_live=True,
            now=now,
        )
        return timeline_payload.get("timeline") or []
    except Exception:
        logger.debug("golf live 1h timeline movers unavailable for %s", tourn_key, exc_info=True)
        return None


def _parse_golf_dt(raw) -> datetime | None:
    if isinstance(raw, datetime):
        return raw if raw.tzinfo else raw.replace(tzinfo=timezone.utc)
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = datetime.fromisoformat(raw.strip())
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
        except ValueError:
            return None
    return None


# Notice `futures_odds_snapshots.probability` is NOT NULL in production DDL
# (`models.py:1268`), whereas PG14/PG15 planners still visit heap pages when an
# index-only probe carries `AND s.probability IS NOT NULL`. Keeping Phase 1 of
# `_TIMELINE_PROBE_BUCKETS_SQL` (and `_TIMELINE_LATEST*` / `_TIMELINE_FIRST`)
# free of `probability IS NOT NULL` guarantees `Index Only Scan` / `Index Only
# Scan Backward using idx_fos_outcome_captured` (`Heap Fetches: 0`) across all
# table sizes, while Phase 2 fetches deduped heap rows in `(captured_at, outcome_id)`
# order and `_TIMELINE_RANGE_PLAY_SQL` scans `idx_fos_outcome_captured` over play.
_TIMELINE_LATEST_SQL = text(
    """
    SELECT MAX(latest.captured_at) AS max_ts
      FROM unnest(CAST(:outcome_ids AS integer[])) AS o(outcome_id)
      CROSS JOIN LATERAL (
            SELECT s.captured_at
              FROM futures_odds_snapshots s
             WHERE s.outcome_id = o.outcome_id
               AND s.captured_at IS NOT NULL
             ORDER BY s.outcome_id DESC, s.captured_at DESC
             LIMIT 1
           ) AS latest
    """
)

_TIMELINE_LATEST_CAPPED_SQL = text(
    """
    SELECT MAX(latest.captured_at) AS max_ts
      FROM unnest(CAST(:outcome_ids AS integer[])) AS o(outcome_id)
      CROSS JOIN LATERAL (
            SELECT s.captured_at
              FROM futures_odds_snapshots s
             WHERE s.outcome_id = o.outcome_id
               AND s.captured_at IS NOT NULL
               AND s.captured_at <= :end_cap
             ORDER BY s.outcome_id DESC, s.captured_at DESC
             LIMIT 1
           ) AS latest
    """
)

_TIMELINE_FIRST_SQL = text(
    """
    SELECT MIN(first_snap.captured_at) AS min_ts
      FROM unnest(CAST(:outcome_ids AS integer[])) AS o(outcome_id)
      CROSS JOIN LATERAL (
            SELECT s.captured_at
              FROM futures_odds_snapshots s
             WHERE s.outcome_id = o.outcome_id
               AND s.captured_at >= :window_floor
               AND s.captured_at <= :read_anchor
             ORDER BY s.outcome_id ASC, s.captured_at ASC
             LIMIT 1
           ) AS first_snap
    """
)

_TIMELINE_PROBE_BUCKETS_SQL = text(
    """
    WITH probed AS MATERIALIZED (
        SELECT DISTINCT o.outcome_id, p.captured_at
          FROM unnest(CAST(:outcome_ids AS integer[])) AS o(outcome_id)
          CROSS JOIN unnest(CAST(:eval_ats AS timestamptz[])) AS b(eval_at)
          CROSS JOIN LATERAL (
                SELECT s.captured_at
                  FROM futures_odds_snapshots s
                 WHERE s.outcome_id = o.outcome_id
                   AND s.captured_at < b.eval_at
                 ORDER BY s.outcome_id DESC, s.captured_at DESC
                 LIMIT 1
               ) AS p
         ORDER BY p.captured_at, o.outcome_id
    )
    SELECT p.outcome_id,
           s.captured_at,
           s.valid_until,
           CAST(s.probability AS double precision) AS probability,
           CAST(s.yes_bid AS double precision) AS yes_bid,
           CAST(s.yes_ask AS double precision) AS yes_ask
      FROM probed p
      CROSS JOIN LATERAL (
            SELECT s.captured_at,
                   s.valid_until,
                   s.probability,
                   s.yes_bid,
                   s.yes_ask
              FROM futures_odds_snapshots s
             WHERE s.outcome_id = p.outcome_id
               AND s.captured_at = p.captured_at
               AND s.probability IS NOT NULL
               AND COALESCE(s.valid_until, s.captured_at) >= :min_fresh_floor
             LIMIT 1
           ) AS s
     ORDER BY p.outcome_id, s.captured_at
     LIMIT :max_rows
    """
)

_TIMELINE_RANGE_PLAY_SQL = text(
    """
    WITH picked AS MATERIALIZED (
        SELECT o.outcome_id,
               MAX(r.captured_at) AS captured_at
          FROM unnest(CAST(:outcome_ids AS integer[])) AS o(outcome_id)
          CROSS JOIN LATERAL (
                SELECT s.captured_at,
                       (floor(extract(epoch from s.captured_at) / CAST(:step_s AS double precision)))::bigint AS bkt
                  FROM futures_odds_snapshots s
                 WHERE s.outcome_id = o.outcome_id
                   AND s.captured_at >= :range_start
                   AND s.captured_at <= :range_end
               ) AS r
         GROUP BY o.outcome_id, r.bkt
         ORDER BY MAX(r.captured_at), o.outcome_id
    )
    SELECT p.outcome_id,
           s.captured_at,
           s.valid_until,
           CAST(s.probability AS double precision) AS probability,
           CAST(s.yes_bid AS double precision) AS yes_bid,
           CAST(s.yes_ask AS double precision) AS yes_ask
      FROM picked p
      CROSS JOIN LATERAL (
            SELECT s.captured_at,
                   s.valid_until,
                   s.probability,
                   s.yes_bid,
                   s.yes_ask
              FROM futures_odds_snapshots s
             WHERE s.outcome_id = p.outcome_id
               AND s.captured_at = p.captured_at
               AND s.probability IS NOT NULL
             LIMIT 1
           ) AS s
     ORDER BY p.outcome_id, s.captured_at
     LIMIT :max_rows
    """
)


def _is_postgresql_session(db: AsyncSession) -> bool:
    get_bind = getattr(db, "get_bind", None)
    if not callable(get_bind) or inspect.iscoroutinefunction(get_bind):
        return False
    try:
        bind = get_bind()
    except Exception:
        return False
    if inspect.iscoroutine(bind):
        bind.close()
        return False
    return getattr(getattr(bind, "dialect", None), "name", None) == "postgresql"


def _is_placeholder_tuple(
    prob: float,
    bid: float | None,
    ask: float | None,
    source: str | None,
) -> bool:
    """Fast tuple form of ``_is_placeholder_price`` for timeline evaluation."""
    if _kalshi_untraded_mid(source, prob):
        return True
    if ask is not None and abs(prob - ask) < _PRICE_IS_ASK_TOLERANCE:
        if bid is None or bid <= 0:
            return True
    if bid is not None and ask is not None:
        return bid <= EMPTY_BOOK_BID and ask >= EMPTY_BOOK_ASK
    return False


def _field_prob_valid(value: object) -> float | None:
    import math

    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        fval = float(value)
    else:
        return None
    return fval if math.isfinite(fval) and 0.0 <= fval <= 1.0 else None


def _resolve_golf_timeline_commence_dt(
    tournament: Mapping[str, Any],
    *,
    now: datetime,
    is_completed: bool,
) -> datetime | None:
    """Resolve tournament play-start instant without mistaking old market listing dates for tee-off."""
    pregame_dt = _parse_golf_dt(tournament.get("pregame_as_of"))
    if pregame_dt is not None:
        return pregame_dt

    start_dt = _parse_golf_dt(tournament.get("start_date"))
    comm_dt = _parse_golf_dt(tournament.get("commence_time"))
    sched_l = str(tournament.get("schedule_status") or "").strip().lower()

    if sched_l == "upcoming" and not is_completed:
        if start_dt is not None and start_dt > now:
            if comm_dt is not None and comm_dt.date() == start_dt.date():
                return comm_dt
            return start_dt
        if comm_dt is not None and comm_dt <= now:
            return None

    if start_dt is not None:
        if comm_dt is not None and comm_dt.date() == start_dt.date():
            return comm_dt
        return start_dt
    return comm_dt


def _resolve_golf_timeline_end_cap(
    tournament: Mapping[str, Any],
    tourn_markets: Sequence[object],
    *,
    commence_dt: datetime | None,
    is_completed: bool,
) -> tuple[datetime | None, datetime | None]:
    """Return ``(end_cap, end_day_start)`` aligned to ``resolve_finished_winner_window`` (#13426).

    Covers Sunday's final round and late-Monday/Tuesday settlement writes
    (+77h date-only / +53h timestamp) while cutting off Thursday next-week
    tournaments and guarding against cross-season (>21d) schedule rows.
    """
    if not is_completed:
        return None, None

    start_date = tournament.get("start_date")
    end_date = tournament.get("end_date")
    res_date = tournament.get("resolution_date")
    tourn_comm = tournament.get("commence_time")
    fallback_comm = tourn_comm if tourn_comm is not None else commence_dt
    fallback_res = res_date if res_date is not None else end_date

    candidates = (
        list(tourn_markets)
        if tourn_markets
        else [SimpleNamespace(commence_time=fallback_comm, resolution_date=fallback_res)]
    )

    windows: list[tuple[datetime, datetime]] = []
    for market in candidates:
        mkt_comm = getattr(market, "commence_time", None)
        mkt_res = getattr(market, "resolution_date", None)
        eff_res = mkt_res if mkt_res is not None else res_date
        eff_comm = mkt_comm if mkt_comm is not None else fallback_comm
        comm_utc, _ = parse_golf_window_dt(eff_comm)
        res_utc, _ = parse_golf_window_dt(eff_res)
        if (
            commence_dt is not None
            and comm_utc is not None
            and res_utc is not None
            and comm_utc > res_utc
            and _ensure_utc(commence_dt) <= res_utc
        ):
            eff_comm = commence_dt
        if eff_comm is mkt_comm and eff_res is mkt_res:
            m_for_win = market
        else:
            m_for_win = SimpleNamespace(commence_time=eff_comm, resolution_date=eff_res)
        end_w, end_day = resolve_finished_winner_end_cap(
            m_for_win, start_date=start_date, end_date=end_date
        )
        if end_w is not None and end_day is not None:
            windows.append((end_w, end_day))

    if not windows:
        return None, None

    end_cap, end_day_start = min(windows, key=lambda pair: pair[0])
    if commence_dt is not None and end_cap < _ensure_utc(commence_dt):
        return None, None
    return end_cap, end_day_start


def _active_timeline_markets(tourn_key: str, tourn_markets: Sequence[object]) -> list[object]:
    """Filter candidate tournament markets down to active winner fields only.

    Drops withheld individual markets, non-winner props, yes/no binaries, and —
    for team match-play events like Ryder Cup — non-3-way side markets (such as
    team captain props) BEFORE any snapshot SQL runs.
    """
    eligible: list[object] = []
    for market in tourn_markets:
        src = getattr(market, "source", None) or "unknown"
        if withhold_individual_market(tourn_key, src, getattr(market, "external_id", None)):
            continue
        m_name = getattr(market, "name", "") or ""
        if _NON_WINNER_MARKET_RE.search(m_name):
            continue
        outcomes = list(getattr(market, "outcomes", None) or ())
        if len(outcomes) <= 2:
            names = {o.name.strip().lower() for o in outcomes if getattr(o, "name", None)}
            if names & {"yes", "no"}:
                continue
        eligible.append(market)

    team_winner_ids = {m.id for m in eligible if _is_three_way_team_winner(m)}
    if team_winner_ids:
        eligible = [m for m in eligible if m.id in team_winner_ids]
    return eligible


@dataclass(frozen=True, slots=True)
class _TimelineAnchorSummary:
    """Full-field overround & tail statistics captured at one anchor instant."""

    eval_at: datetime
    has_data: bool
    mkt_total: dict[int, tuple[int, float, float, bool]]
    total_raw_mass: float
    total_divisor_mass: float
    rest_has_floor: bool
    rest_valid: bool
    rest_golfer_count: int
    rest_complete: bool


def _build_timeline_market_specs(
    tourn_key: str,
    tourn_markets: Sequence[object],
) -> tuple[list[tuple], bool, bool]:
    """Compile static market/outcome metadata shared across full-field & anchor eval."""
    market_list = list(tourn_markets)
    team_winner_ids = {m.id for m in market_list if _is_three_way_team_winner(m)}
    has_datagolf = any((getattr(m, "source", None) or "unknown") == "datagolf" for m in market_list)
    colliding_base_keys, colliding_canonical_keys = _colliding_player_keys_for_markets(market_list)

    market_specs: list[tuple] = []
    has_abbreviated_key = False

    for market in market_list:
        source = getattr(market, "source", None) or "unknown"
        if withhold_individual_market(tourn_key, source, getattr(market, "external_id", None)):
            continue
        m_name = getattr(market, "name", "") or ""
        if _NON_WINNER_MARKET_RE.search(m_name):
            continue

        outcomes = list(getattr(market, "outcomes", None) or ())
        if len(outcomes) <= 2:
            outcome_names = {o.name.strip().lower() for o in outcomes if o.name}
            if outcome_names & {"yes", "no"}:
                outcome_specs = tuple(
                    (
                        int(o.id),
                        o.name.strip().lower() not in ("tie", "field", "other", "the field")
                        and not _PROP_OUTCOME_RE.search(o.name.strip()),
                    )
                    for o in outcomes
                )
                market_specs.append((
                    int(market.id),
                    source,
                    "datagolf_model" if source == "datagolf" else source,
                    True,
                    bool(team_winner_ids and market.id not in team_winner_ids),
                    m_name,
                    getattr(market, "mutually_exclusive", None),
                    len(outcomes),
                    (),
                    outcome_specs,
                ))
                continue

        is_datagolf = source == "datagolf"
        source_label = "datagolf_model" if is_datagolf else source
        team_match_play = _is_three_way_team_winner(market)
        include_overflow = getattr(market, "mutually_exclusive", None) is True
        team_withheld = bool(team_winner_ids and market.id not in team_winner_ids)

        outcome_specs = []
        dedup_specs = []
        for o in outcomes:
            oid = int(o.id)
            raw_name = (getattr(o, "name", "") or "").strip()
            low = raw_name.lower()
            is_overflow = low in ("tie", "field", "other", "the field")
            is_prop = bool(_PROP_OUTCOME_RE.search(raw_name))
            counts_for_dedup = (not is_overflow) and (not is_prop)
            dedup_specs.append((oid, counts_for_dedup))

            team_side = team_match_play and is_team_side_name(raw_name)
            counts_for_completeness = (not is_prop) or team_side
            skip_agg = False
            agg_key: str | None = None
            display_name = ""
            out_match_key = ""
            name_rank = (False, 0, ())

            is_colliding = False
            if (is_overflow and not include_overflow) or (is_prop and not team_side):
                skip_agg = True
            else:
                if is_overflow or team_side:
                    display_name = raw_name
                    if is_overflow:
                        agg_key = sys.intern(f"overflow:{raw_name.casefold()}")
                    else:
                        agg_key = sys.intern(f"team:{canonical_team_side_name(raw_name)}")
                else:
                    mk = _match_key(raw_name)
                    if not mk:
                        skip_agg = True
                    elif mk in colliding_base_keys:
                        is_colliding = True
                        display_name = normalize_golfer_display_name_with_suffix(raw_name)
                        canon_key = _canonical_player_key(raw_name) or mk
                        outcome_dg_id = (
                            parse_datagolf_player_id(getattr(o, "external_id", None))
                            if is_datagolf
                            else None
                        )
                        if canon_key in colliding_canonical_keys and outcome_dg_id is not None:
                            agg_key = sys.intern(f"{canon_key}::dg:{outcome_dg_id}")
                        else:
                            agg_key = sys.intern(canon_key)
                        out_match_key = agg_key
                    else:
                        display_name = _normalize_golfer_name(raw_name)
                        agg_key = sys.intern(mk)
                        parts = agg_key.split()
                        first = " ".join(parts[:-1])
                        if first and len(first) == 1 and first.isalpha():
                            has_abbreviated_key = True
                if not skip_agg:
                    if not is_overflow and not is_colliding:
                        out_match_key = sys.intern(_match_key(display_name))
                    name_rank = (is_datagolf, len(display_name), tuple(-ord(c) for c in display_name))

            outcome_specs.append((
                oid,
                counts_for_completeness,
                skip_agg,
                is_overflow,
                agg_key,
                display_name,
                out_match_key,
                is_datagolf,
                name_rank,
            ))

        market_specs.append((
            int(market.id),
            source,
            source_label,
            False,
            team_withheld,
            m_name,
            getattr(market, "mutually_exclusive", None),
            len(outcomes),
            tuple(outcome_specs),
            tuple(dedup_specs),
        ))

    return market_specs, has_datagolf, has_abbreviated_key


def _evaluate_golfer_rows(
    market_specs: list[tuple],
    has_datagolf: bool,
    has_abbreviated_key: bool,
    snaps_as_of: Mapping[int, tuple[float | None, float | None, float | None]],
    *,
    drawn_oid_set: set[int] | None = None,
    interp_mkt_total: Mapping[int, tuple[int, float, float, bool]] | None = None,
) -> tuple[list[dict], bool, bool, dict[int, tuple[int, float, float, bool]]]:
    """Assemble blended pre-normalization rows for one bucket or anchor instant."""
    source_groups: dict[str, list[tuple[int, int]]] = defaultdict(list)
    for (
        mid,
        source,
        _source_label,
        _is_yes_no,
        team_withheld,
        _m_name,
        _mut_excl,
        _n_outcomes,
        _outcome_specs,
        dedup_specs,
    ) in market_specs:
        if team_withheld:
            continue
        g_count = 0
        for oid, counts_for_dedup in dedup_specs:
            if counts_for_dedup:
                snap = snaps_as_of.get(oid)
                if snap is not None and snap[0] is not None:
                    g_count += 1
        if interp_mkt_total is not None and mid in interp_mkt_total:
            g_count += interp_mkt_total[mid][0]
        source_groups[source].append((mid, g_count))

    source_best: dict[str, int] = {}
    for src, candidates in source_groups.items():
        best_id, _ = max(candidates, key=lambda x: x[1])
        source_best[src] = best_id

    golfer_data: dict[str, dict] = {}
    winner_field_exclusive = True
    winner_field_complete = True
    mkt_total_out: dict[int, tuple[int, float, float, bool]] = {}

    for (
        mid,
        source,
        source_label,
        is_yes_no,
        _team_withheld,
        m_name,
        mut_excl,
        n_outcomes,
        outcome_specs,
        _dedup_specs,
    ) in market_specs:
        if is_yes_no or mid != source_best.get(source):
            continue

        outcome_prob_sum = 0.0
        aggregated_prob_sum = 0.0
        market_complete = True
        rest_g_count = 0
        rest_complete = True
        priced_items: list[tuple[tuple, float, bool]] = []

        for ospec in outcome_specs:
            oid = ospec[0]
            in_drawn = drawn_oid_set is not None and oid in drawn_oid_set
            if interp_mkt_total is not None and drawn_oid_set is not None and not in_drawn:
                continue
            snap = snaps_as_of.get(oid)
            if snap is None or snap[0] is None:
                market_complete = False
                if drawn_oid_set is not None and interp_mkt_total is None and not in_drawn:
                    rest_complete = False
                continue
            raw_p = float(snap[0])
            outcome_prob_sum += raw_p
            ph = _is_placeholder_tuple(raw_p, snap[1], snap[2], source)
            if not ph:
                aggregated_prob_sum += raw_p
            else:
                market_complete = False
            if not ospec[1]:
                market_complete = False
            if drawn_oid_set is not None and interp_mkt_total is None and not in_drawn:
                if not ospec[3] and not ospec[2]:
                    rest_g_count += 1
                if ph or not ospec[1]:
                    rest_complete = False
            priced_items.append((ospec, raw_p, ph))

        if drawn_oid_set is not None and interp_mkt_total is None:
            mkt_total_out[mid] = (
                rest_g_count,
                outcome_prob_sum,
                aggregated_prob_sum,
                rest_complete,
            )

        if interp_mkt_total is not None and mid in interp_mkt_total:
            _rg, anchor_total_raw, anchor_total_traded, extra_complete = interp_mkt_total[mid]
            outcome_prob_sum = max(outcome_prob_sum, anchor_total_raw)
            aggregated_prob_sum = max(aggregated_prob_sum, anchor_total_traded)
            market_complete &= extra_complete

        renorm_factor = _golf_winner_renorm_factor(
            m_name,
            n_outcomes,
            outcome_prob_sum,
            mutually_exclusive=mut_excl,
        )
        if renorm_factor is None:
            continue
        if renorm_factor < 1.0:
            traded_factor = _golf_winner_renorm_factor(
                m_name,
                n_outcomes,
                aggregated_prob_sum,
                mutually_exclusive=mut_excl,
            )
            if traded_factor is not None:
                renorm_factor = min(1.0, max(renorm_factor, traded_factor))

        winner_field_exclusive &= mut_excl is True
        winner_field_complete &= market_complete

        for ospec, raw_p, ph in priced_items:
            if ph or ospec[2]:
                continue
            (
                oid,
                _comp,
                _skip,
                is_overflow,
                agg_key,
                display_name,
                out_match_key,
                is_datagolf,
                name_rank,
            ) = ospec
            if interp_mkt_total is not None and drawn_oid_set is not None and oid not in drawn_oid_set:
                continue
            prob = raw_p * renorm_factor
            is_drawn_item = drawn_oid_set is not None and oid in drawn_oid_set
            entry = golfer_data.get(agg_key)
            if entry is None:
                golfer_data[agg_key] = {
                    "name": display_name,
                    "_out_key": out_match_key,
                    "is_field": is_overflow,
                    "name_from_datagolf": is_datagolf,
                    "_has_drawn": is_drawn_item,
                    "_rank": name_rank,
                    "sources": {source_label: prob},
                    "dated_deltas": {},
                    "undated_change": None,
                    "opening_probability": None,
                }
            else:
                if name_rank > entry["_rank"]:
                    entry["name"] = display_name
                    entry["_out_key"] = out_match_key
                    entry["name_from_datagolf"] = is_datagolf
                    entry["_rank"] = name_rank
                entry["_has_drawn"] |= is_drawn_item
                entry["sources"][source_label] = prob

    if has_abbreviated_key and golfer_data:
        golfer_data = _merge_abbreviated_golfers(golfer_data)

    if has_datagolf:
        datagolf_keys = {k for k, v in golfer_data.items() if "datagolf_model" in v["sources"]}
        if datagolf_keys:
            golfer_data = {
                k: v
                for k, v in golfer_data.items()
                if k in datagolf_keys or v.get("is_field")
            }

    rows: list[dict] = []
    for agg_key, d in golfer_data.items():
        vals = d["sources"].values()
        avg_prob = sum(vals) / len(vals) if vals else 0.0
        out_key = (
            d["_out_key"]
            if ("::dg:" in agg_key or d.get("_out_key") == agg_key)
            else (
                _match_key(d["name"])
                if has_abbreviated_key
                else (d.get("_out_key") or _match_key(d["name"]))
            )
        )
        rows.append({
            "_key": agg_key,
            "_out_key": out_key,
            "_has_drawn": bool(d.get("_has_drawn")),
            "name": d["name"],
            "is_field": bool(d.get("is_field")),
            "probability": avg_prob,
        })

    return rows, winner_field_exclusive, winner_field_complete, mkt_total_out


def compute_golf_anchor_summaries(
    tourn_key: str,
    tourn_markets: Sequence[object],
    anchor_eval_ats: Sequence[datetime],
    drawn_readings: Sequence[SnapshotReading],
    anchor_rest_readings: Sequence[SnapshotReading],
    drawn_outcome_ids: Sequence[int],
    *,
    max_reading_age: timedelta,
    peak_probs_out: dict[str, float] | None = None,
    peak_floor: datetime | None = None,
    commence_time: datetime | None = None,
) -> list[_TimelineAnchorSummary]:
    """Compute full-field overround & tail summaries across anchor instants."""
    from app.utils.outcome_display import _FIELD_SUM_MAX, display_divisor_mass, is_venue_floor_price

    if not anchor_eval_ats:
        return []

    market_specs, has_datagolf, has_abbreviated_key = _build_timeline_market_specs(
        tourn_key, tourn_markets
    )
    drawn_oid_set = {int(oid) for oid in drawn_outcome_ids}
    peak_floor_utc = _ensure_utc(peak_floor) if peak_floor is not None else None
    peak_in_win: dict[str, float] = {}
    peak_all: dict[str, float] = {}

    merged_snaps = sorted(
        [*drawn_readings, *anchor_rest_readings],
        key=lambda s: _ensure_utc(s.captured_at),
    )
    merged_snaps = filter_datagolf_pre_tournament_overwrites(
        tourn_markets,
        merged_snaps,
        commence_time=commence_time,
        max_reading_age=max_reading_age,
    )
    ordered_anchors = sorted({_ensure_utc(dt) for dt in anchor_eval_ats})

    summaries: list[_TimelineAnchorSummary] = []
    active: dict[int, tuple[tuple[float | None, float | None, float | None], datetime]] = {}
    idx = 0
    total = len(merged_snaps)

    for anchor_dt in ordered_anchors:
        while idx < total and _ensure_utc(merged_snaps[idx].captured_at) < anchor_dt:
            s = merged_snaps[idx]
            fresh_until = _ensure_utc(s.valid_until or s.captured_at)
            active[s.outcome_id] = (
                (s.probability, s.yes_bid, s.yes_ask),
                fresh_until,
            )
            idx += 1

        floor_at = anchor_dt - max_reading_age
        snaps_as_of = {
            oid: tup
            for oid, (tup, fresh_until) in active.items()
            if fresh_until >= floor_at
        }
        if not snaps_as_of:
            summaries.append(
                _TimelineAnchorSummary(
                    eval_at=anchor_dt,
                    has_data=False,
                    mkt_total={},
                    total_raw_mass=0.0,
                    total_divisor_mass=0.0,
                    rest_has_floor=False,
                    rest_valid=True,
                    rest_golfer_count=0,
                    rest_complete=True,
                )
            )
            continue

        rows, _excl, _comp, mkt_total_out = _evaluate_golfer_rows(
            market_specs,
            has_datagolf,
            has_abbreviated_key,
            snaps_as_of,
            drawn_oid_set=drawn_oid_set,
        )
        all_probs = [float(r["probability"]) for r in rows]
        total_raw_mass = math.fsum(all_probs)
        total_div_mass = display_divisor_mass(all_probs) if rows else 0.0
        if peak_probs_out is not None and rows:
            use_div = total_div_mass > 0 and total_raw_mass <= _FIELD_SUM_MAX
            in_win = peak_floor_utc is None or anchor_dt >= peak_floor_utc
            for r in rows:
                if r["is_field"]:
                    continue
                ok = r.get("_out_key") or ""
                if not ok:
                    continue
                raw_v = float(r["probability"])
                norm_p = min(1.0, raw_v / total_div_mass) if use_div else raw_v
                if norm_p > peak_all.get(ok, 0.0):
                    peak_all[ok] = norm_p
                if in_win and norm_p > peak_in_win.get(ok, 0.0):
                    peak_in_win[ok] = norm_p
        rest_rows = [r for r in rows if (not r["is_field"]) and (not r["_has_drawn"])]
        rest_probs = [float(r["probability"]) for r in rest_rows]
        rest_valid = all(_field_prob_valid(r["probability"]) is not None for r in rest_rows)
        rest_has_floor = any(is_venue_floor_price(p) for p in rest_probs)
        rest_complete = (
            all(vals[3] for vals in mkt_total_out.values()) if mkt_total_out else True
        )
        summaries.append(
            _TimelineAnchorSummary(
                eval_at=anchor_dt,
                has_data=bool(rows),
                mkt_total=mkt_total_out,
                total_raw_mass=total_raw_mass,
                total_divisor_mass=total_div_mass,
                rest_has_floor=rest_has_floor,
                rest_valid=rest_valid,
                rest_golfer_count=len(rest_rows),
                rest_complete=rest_complete,
            )
        )

    if peak_probs_out is not None:
        peak_probs_out.update(peak_in_win or peak_all)

    return [s for s in summaries if s.has_data]


def _rank_golfers_by_peak(
    golfers: Sequence[Mapping[str, Any]],
    peak_probs: Mapping[str, float],
) -> list[dict]:
    """Order golfers by peak tournament win probability, breaking ties by settled/open odds."""
    return [
        dict(g)
        for g in sorted(
            golfers,
            key=lambda g: (
                -peak_probs.get(_match_key(str(g.get("name") or "")), 0.0),
                -(float(g["probability"]) if g.get("probability") is not None else 0.0),
                -(
                    float(g["opening_probability"])
                    if g.get("opening_probability") is not None
                    else 0.0
                ),
                str(g.get("name") or ""),
            ),
        )
    ]


def _interpolate_anchor_summary(
    active_anchors: Sequence[_TimelineAnchorSummary],
    eval_at: datetime,
) -> tuple[
    dict[int, tuple[int, float, float, bool]],
    float,
    float,
    bool,
    bool,
    int,
    bool,
]:
    """Linearly interpolate full-field overround & tail metadata across anchors."""
    eval_utc = _ensure_utc(eval_at)
    if eval_utc <= active_anchors[0].eval_at or len(active_anchors) == 1:
        a = active_anchors[0]
        return (
            a.mkt_total,
            a.total_raw_mass,
            a.total_divisor_mass,
            a.rest_has_floor,
            a.rest_valid,
            a.rest_golfer_count,
            a.rest_complete,
        )
    if eval_utc >= active_anchors[-1].eval_at:
        a = active_anchors[-1]
        return (
            a.mkt_total,
            a.total_raw_mass,
            a.total_divisor_mass,
            a.rest_has_floor,
            a.rest_valid,
            a.rest_golfer_count,
            a.rest_complete,
        )

    left = active_anchors[0]
    right = active_anchors[-1]
    for idx in range(len(active_anchors) - 1):
        cand_l = active_anchors[idx]
        cand_r = active_anchors[idx + 1]
        if cand_l.eval_at <= eval_utc <= cand_r.eval_at:
            left = cand_l
            right = cand_r
            break

    if eval_utc == left.eval_at or right.eval_at <= left.eval_at:
        return (
            left.mkt_total,
            left.total_raw_mass,
            left.total_divisor_mass,
            left.rest_has_floor,
            left.rest_valid,
            left.rest_golfer_count,
            left.rest_complete,
        )
    if eval_utc == right.eval_at:
        return (
            right.mkt_total,
            right.total_raw_mass,
            right.total_divisor_mass,
            right.rest_has_floor,
            right.rest_valid,
            right.rest_golfer_count,
            right.rest_complete,
        )

    w = (eval_utc - left.eval_at).total_seconds() / (
        right.eval_at - left.eval_at
    ).total_seconds()
    inv_w = 1.0 - w

    mkt_keys = set(left.mkt_total) | set(right.mkt_total)
    interp_mkt: dict[int, tuple[int, float, float, bool]] = {}
    for mid in mkt_keys:
        l_v = left.mkt_total.get(mid)
        r_v = right.mkt_total.get(mid)
        if l_v is not None and r_v is not None:
            interp_mkt[mid] = (
                round(inv_w * l_v[0] + w * r_v[0]),
                inv_w * l_v[1] + w * r_v[1],
                inv_w * l_v[2] + w * r_v[2],
                l_v[3] and r_v[3],
            )
        else:
            src = l_v if l_v is not None else r_v
            assert src is not None
            interp_mkt[mid] = src

    return (
        interp_mkt,
        inv_w * left.total_raw_mass + w * right.total_raw_mass,
        inv_w * left.total_divisor_mass + w * right.total_divisor_mass,
        left.rest_has_floor or right.rest_has_floor,
        left.rest_valid and right.rest_valid,
        round(inv_w * left.rest_golfer_count + w * right.rest_golfer_count),
        left.rest_complete and right.rest_complete,
    )


def prepare_golf_timeline_evaluator(
    tourn_key: str,
    tourn_markets: Sequence[object],
    *,
    anchor_summaries: Sequence[_TimelineAnchorSummary] | None = None,
    drawn_outcome_ids: Sequence[int] | None = None,
):
    """Precompute static per-market and per-outcome metadata once per timeline build.

    Eliminates per-bucket regex/name-normalization/mark work inside
    ``build_golf_blended_timeline`` while matching ``_build_one_tournament`` +
    ``_build_tournament_entry`` + ``_extract_bucket_pairs`` bit-for-bit.
    When ``anchor_summaries`` and ``drawn_outcome_ids`` are provided, evaluates
    only drawn golfers with interpolated full-field divisors anchored to exact
    multi-point measurements across the window.
    """
    from app.utils.futures_market_snapshot import SPECIALTY_FIELD_MASS_MIN
    from app.utils.outcome_display import (
        _FIELD_SUM_MAX,
        display_divisor_mass,
        is_venue_floor_price,
        normalize_display_probs,
    )

    market_specs, has_datagolf, has_abbreviated_key = _build_timeline_market_specs(
        tourn_key, tourn_markets
    )
    active_anchors = [a for a in (anchor_summaries or ()) if a.has_data]
    drawn_oid_set = (
        {int(oid) for oid in drawn_outcome_ids}
        if drawn_outcome_ids is not None and active_anchors
        else None
    )

    def _eval_bucket(
        snaps_as_of: dict[int, tuple[float | None, float | None, float | None]],
        current_normalized: bool,
        eval_at: datetime | None = None,
    ) -> tuple[tuple[tuple[str, float], ...] | None, float, int]:
        if drawn_oid_set is not None and active_anchors:
            anchor_dt = eval_at if eval_at is not None else active_anchors[-1].eval_at
            (
                interp_mkt,
                interp_total_raw,
                interp_total_divisor,
                rest_has_floor,
                rest_valid,
                rest_golfer_count,
                rest_complete,
            ) = _interpolate_anchor_summary(active_anchors, anchor_dt)
            rows, winner_field_exclusive, winner_field_complete, _ = _evaluate_golfer_rows(
                market_specs,
                has_datagolf,
                has_abbreviated_key,
                snaps_as_of,
                drawn_oid_set=drawn_oid_set,
                interp_mkt_total=interp_mkt,
            )
            winner_field_complete &= rest_complete
            drawn_probs = [float(r["probability"]) for r in rows]
            raw_drawn = math.fsum(drawn_probs)
            div_drawn = display_divisor_mass(drawn_probs)
            total_raw_mass = max(raw_drawn, interp_total_raw)
            total_divisor_mass = max(div_drawn, interp_total_divisor)
            rest_raw_eff = max(0.0, total_raw_mass - raw_drawn)
            rest_prob_out = rest_raw_eff

            if winner_field_exclusive is True and (rows or rest_golfer_count > 0):
                current_vals = [_field_prob_valid(r["probability"]) for r in rows]
                total_count = len(rows) + rest_golfer_count
                fc = (
                    winner_field_complete
                    and rest_valid
                    and all(p is not None for p in current_vals)
                    and total_raw_mass >= SPECIALTY_FIELD_MASS_MIN
                    and total_count >= 2
                )
                any_floor = rest_has_floor or any(
                    is_venue_floor_price(p) for p in drawn_probs
                )
                if (
                    fc
                    and total_raw_mass <= _FIELD_SUM_MAX
                    and total_divisor_mass > 0
                    and not (total_divisor_mass < 1 and any_floor)
                ):
                    for r in rows:
                        p = float(r["probability"])
                        val = round(p / total_divisor_mass, 8)
                        r["probability"] = (
                            min(val, math.nextafter(0.01, 0.0))
                            if is_venue_floor_price(p)
                            else val
                        )
                        r["rendered_percent"] = 0
                    rest_prob_out = min(1.0, rest_raw_eff / total_divisor_mass)

            overflow_sum = rest_prob_out
            named_pairs: list[tuple[str, float]] = []
            all_named_normalized = True
            for r in rows:
                if r["is_field"]:
                    overflow_sum += float(r["probability"])
                else:
                    if "rendered_percent" not in r:
                        all_named_normalized = False
                        prob_out = float(round(r["probability"], 3))
                    else:
                        prob_out = float(r["probability"])
                    named_pairs.append((r["_out_key"], prob_out))

            if not named_pairs:
                if not is_team_match_play_key(tourn_key):
                    return None, 0.0, 0
                return (), 0.0, 0

            hist_normalized = bool(named_pairs) and all_named_normalized
            if current_normalized and not hist_normalized:
                return None, 0.0, 0

            return (
                tuple(named_pairs),
                overflow_sum,
                len(named_pairs) + rest_golfer_count,
            )

        rows, winner_field_exclusive, winner_field_complete, _ = _evaluate_golfer_rows(
            market_specs,
            has_datagolf,
            has_abbreviated_key,
            snaps_as_of,
        )
        if winner_field_exclusive is True and rows:
            current_vals = [_field_prob_valid(r["probability"]) for r in rows]
            fc = (
                winner_field_complete
                and all(p is not None for p in current_vals)
                and (sum(p for p in current_vals if p is not None) >= SPECIALTY_FIELD_MASS_MIN)
            )
            normalize_display_probs(rows, mutually_exclusive=True, field_complete=fc)

        overflow_sum = 0.0
        named_pairs = []
        all_named_normalized = True
        for r in rows:
            if r["is_field"]:
                overflow_sum += float(r["probability"])
            else:
                has_rp = "rendered_percent" in r
                if not has_rp:
                    all_named_normalized = False
                    prob_out = float(round(r["probability"], 3))
                else:
                    prob_out = float(r["probability"])
                named_pairs.append((r["_out_key"], prob_out))

        if not named_pairs:
            if not is_team_match_play_key(tourn_key):
                return None, 0.0, 0
            return (), 0.0, 0

        hist_normalized = bool(named_pairs) and all_named_normalized
        if current_normalized and not hist_normalized:
            return None, 0.0, 0

        return tuple(named_pairs), overflow_sum, len(named_pairs)

    return _eval_bucket


def _format_stmt_log(
    stmt_log: Sequence[tuple[str, int | str, float]],
    active_stmt: Mapping[str, Any] | None = None,
    *,
    fallback_stmt: str | None = None,
) -> tuple[str, str]:
    """Format recorded ``(name, rows, ms)`` telemetry into CodeQL-safe log fields."""
    parts = [
        f"{name}:{rows}/{elapsed_ms:.1f}ms"
        for name, rows, elapsed_ms in stmt_log
    ]
    current_name = fallback_stmt or "none"
    if active_stmt and active_stmt.get("name"):
        current_name = str(active_stmt["name"])
        t0 = active_stmt.get("t0")
        cur_ms = (time.perf_counter() - float(t0)) * 1000.0 if t0 is not None else 0.0
        parts.append(f"{current_name}:ERR/{cur_ms:.1f}ms")
    return current_name, (",".join(parts) if parts else "none")


def _is_phase1_winner_candidate(m_name: str, open_key: str, plain_key: str) -> bool:
    """True when an indexed Phase-1 market row can feed the timeline winner field."""
    if is_foreign_domain(m_name):
        return False
    if _NON_WINNER_MARKET_RE.search(m_name):
        return False
    if _tournament_market_type(m_name)[0] == "winner":
        return True
    if (
        _WINNER_MARKET_RE.search(m_name)
        and not _NON_CONTENDER_WINNER_RE.search(m_name)
        and not _QUALIFIER_WINNER_RE.search(m_name)
    ):
        return True
    return is_team_match_play_key(open_key) or is_team_match_play_key(plain_key)


def _schedule_display_slugs(
    key: str,
    schedule_by_key: Mapping[str, Mapping[str, Any]],
) -> tuple[str, ...]:
    open_key = key
    base_key = key.removesuffix("_womens")
    candidates: list[str] = []
    for k in (open_key, base_key):
        display = TOURNAMENT_DISPLAY_NAMES.get(k, k.replace("_", " ").title())
        s1 = _clean_slug(display)
        s2 = _clean_slug(k.replace("_", " "))
        if s1:
            candidates.append(s1)
        if s2:
            candidates.append(s2)
        sched = _schedule_for_tournament(k, dict(schedule_by_key))
        if sched and sched.get("name"):
            s3 = _clean_slug(str(sched["name"]))
            if s3:
                candidates.append(s3)
    return tuple(dict.fromkeys(candidates))


_DEFAULT_GET_GOLF_SCHEDULE_REF = _get_golf_schedule

_TIMELINE_SLUG_STOP_WORDS = frozenset({
    "the",
    "open",
    "cup",
    "golf",
    "pga",
    "tour",
    "classic",
    "championship",
    "invitational",
    "tournament",
    "womens",
    "women",
    "pro",
    "am",
    "and",
    "for",
    "at",
    "in",
    "of",
    "by",
    "presented",
    "sponsored",
    "fedex",
    "world",
    "challenge",
})

_TIMELINE_EXPLICIT_SLUG_PATTERNS: dict[str, tuple[str, ...]] = {
    "the-open": ("%open championship%", "%british open%", "%the open%"),
    "the-open-championship": ("%open championship%", "%british open%", "%the open%"),
    "open-championship": ("%open championship%", "%british open%", "%the open%"),
    "british-open": ("%open championship%", "%british open%", "%the open%"),
    "us-open": ("%u.s. open%", "%us open%", "%uptspt%"),
    "u-s-open": ("%u.s. open%", "%us open%", "%uptspt%"),
    "the-players": ("%players%",),
    "players-championship": ("%players%",),
    "the-players-championship": ("%players%",),
    "pga-championship": ("%pga championship%",),
    "tour-championship": ("%tour championship%",),
    "fedex-st-jude-championship": ("%st. jude%", "%st jude%"),
    "st-jude-championship": ("%st. jude%", "%st jude%"),
    "bmw-championship": ("%bmw%",),
    "hero-world-challenge": ("%hero%",),
    "memorial-tournament": ("%memorial%",),
    "presidents-cup": ("%president%",),
    "the-presidents-cup": ("%president%",),
    "tgl": ("%tgl%", "%tomorrow%golf%league%"),
    "aig-womens-open": ("%aig%", "%women%open%", "%british open%"),
    "the-open-womens": ("%aig%", "%women%open%", "%british open%"),
    "kpmg-womens-pga-championship": ("%kpmg%", "%women%pga%"),
    "pga-championship-womens": ("%kpmg%", "%women%pga%"),
    "us-womens-open": ("%u.s. women%", "%us women%", "%women%open%"),
    "u-s-womens-open": ("%u.s. women%", "%us women%", "%women%open%"),
    "the-american-express": ("%american express%", "%amex%"),
    "american-express": ("%american express%", "%amex%"),
}


def _timeline_slug_name_patterns(
    slug: str,
    schedule_by_key: Mapping[str, Mapping[str, Any]],
) -> list[str]:
    """Return selective SQL ``ILIKE`` patterns so phase-1 lookup hits ``ix_futures_markets_name_trgm``."""
    slug_l = slug.strip().lower()
    if slug_l in _TIMELINE_EXPLICIT_SLUG_PATTERNS:
        return list(_TIMELINE_EXPLICIT_SLUG_PATTERNS[slug_l])

    candidates: list[str] = [slug_l.replace("-", " ")]
    for key in set(TOURNAMENT_DISPLAY_NAMES) | set(schedule_by_key):
        if slug_l in _schedule_display_slugs(key, schedule_by_key):
            disp = TOURNAMENT_DISPLAY_NAMES.get(key)
            if disp:
                candidates.append(disp)
            sched = schedule_by_key.get(key)
            if sched and sched.get("name"):
                candidates.append(str(sched["name"]))

    patterns: list[str] = []
    seen: set[str] = set()
    for cand in candidates:
        cleaned = re.sub(r"[^a-z0-9\s]+", " ", cand.lower()).strip()
        for tok in cleaned.split():
            if len(tok) >= 3 and tok not in _TIMELINE_SLUG_STOP_WORDS:
                pat = f"%{tok}%"
                if pat not in seen:
                    seen.add(pat)
                    patterns.append(pat)
    return patterns


async def _get_timeline_golf_schedule(slug: str, now: datetime) -> list[dict]:
    """Fetch schedule for one timeline slug, skipping cold ESPN HTTP when inactive."""
    if _get_golf_schedule is not _DEFAULT_GET_GOLF_SCHEDULE_REF:
        return await _get_golf_schedule()

    if (
        _espn_golf_cache.get("data") is not None
        and (time.time() - float(_espn_golf_cache.get("ts") or 0)) < _ESPN_GOLF_TTL
    ):
        return await _get_golf_schedule()

    dg_schedule = await _get_datagolf_schedule()
    if not dg_schedule:
        return dg_schedule

    today = _ensure_utc(now).date()
    matched_entries: list[dict] = []
    for entry in dg_schedule:
        ekey = str(entry.get("key") or "other")
        cand_slugs = (
            _schedule_display_slugs(ekey, {ekey: entry})
            if ekey != "other"
            else (_clean_slug(str(entry.get("name") or "")),)
        )
        if slug in cand_slugs:
            matched_entries.append(entry)

    # ESPN only overlays events within +/-1d of [start_date, end_date] that already
    # exist in dg_schedule; historical/distant/unscheduled slugs gain nothing from
    # waiting on 3 cold external scoreboard fetches.
    if not matched_entries:
        return dg_schedule

    for entry in matched_entries:
        try:
            start_d = date.fromisoformat(str(entry.get("start_date") or "")[:10])
            end_d = date.fromisoformat(str(entry.get("end_date") or "")[:10])
        except ValueError:
            return await _get_golf_schedule()
        if start_d - timedelta(days=2) <= today <= end_d + timedelta(days=2):
            return await _get_golf_schedule()

    return dg_schedule


async def _resolve_timeline_tournament_fast(
    slug: str,
    db: AsyncSession,
    *,
    now: datetime,
    deadline_mono: float,
    is_disconnected,
    stmt_log: list[tuple[str, int | str, float]],
    active_stmt: dict[str, Any],
) -> tuple[dict | None, dict[int, FuturesMarket], bool]:
    """Load and build ONLY the single tournament matching ``slug`` via indexed prefilter."""
    sql_step_budget_s = (GOLF_TIMELINE_PG_STATEMENT_TIMEOUT_MS / 1000.0) + 1.0

    async def _exec_lookup(stmt_name: str, coro):
        if await is_disconnected():
            raise GolfTimelineAbortedError("client_disconnected")
        remaining = deadline_mono - time.monotonic()
        if remaining <= 0:
            raise GolfTimelineAbortedError("deadline_exceeded")
        active_stmt["name"] = stmt_name
        active_stmt["t0"] = time.perf_counter()
        try:
            return await asyncio.wait_for(
                coro, timeout=min(remaining, sql_step_budget_s)
            )
        except asyncio.TimeoutError as exc:
            raise GolfTimelineAbortedError("deadline_exceeded") from exc

    t_set = time.perf_counter()
    await _exec_lookup(
        "set_timeout",
        db.execute(
            text(f"SET LOCAL statement_timeout = '{GOLF_TIMELINE_PG_STATEMENT_TIMEOUT_MS}'")
        ),
    )
    active_stmt.clear()
    stmt_log.append(("set_timeout", 0, (time.perf_counter() - t_set) * 1000.0))

    t_sched = time.perf_counter()
    schedule = await _exec_lookup(
        "lookup_schedule", _get_timeline_golf_schedule(slug, now)
    )
    active_stmt.clear()
    stmt_log.append(("lookup_schedule", len(schedule), (time.perf_counter() - t_sched) * 1000.0))
    schedule_by_key: dict[str, dict] = {}
    for s_event in schedule:
        skey = s_event.get("key", "other")
        if skey != "other" and skey not in schedule_by_key:
            schedule_by_key[skey] = s_event

    recent = now - timedelta(days=7)

    def _is_recent_graded(m: FuturesMarket) -> bool:
        if getattr(m, "status", None) != "resolved" or not getattr(m, "mutually_exclusive", False):
            return False
        if not any(getattr(o, "is_winner", None) is True for o in (getattr(m, "outcomes", None) or ())):
            return False
        settled_at = getattr(m, "settled_at", None)
        if settled_at is not None:
            return _ensure_utc(settled_at) >= recent
        res_date = getattr(m, "resolution_date", None)
        if res_date is not None:
            return recent <= _ensure_utc(res_date) <= now + _GOLF_WINNER_CLOSE_GRACE
        return False

    loaded_by_id: dict[int, FuturesMarket] = {}

    def _has_graded_winner_market(mkts: Sequence[FuturesMarket]) -> bool:
        return any(
            _tournament_market_type(getattr(m, "name", "") or "")[0] == "winner"
            and any(
                getattr(o, "is_winner", None) is True
                for o in (getattr(m, "outcomes", None) or ())
            )
            for m in mkts
        )

    async def _resolve_from_matched(
        all_matched_raw: list[FuturesMarket],
    ) -> tuple[dict | None, bool]:
        all_matched = drop_foreign_field_markets([m for m in all_matched_raw if _is_golf_market(m)])
        if not all_matched:
            return None, False

        open_or_recent = [
            m for m in all_matched
            if getattr(m, "status", "open") == "open" or _is_recent_graded(m)
        ]
        if open_or_recent:
            non_h2h: list[FuturesMarket] = []
            h2h_raw: list[FuturesMarket] = []
            for m in open_or_recent:
                if getattr(m, "status", "open") == "open" and _is_h2h_matchup(m):
                    h2h_raw.append(m)
                else:
                    non_h2h.append(m)

            grouped: dict[str, list[FuturesMarket]] = defaultdict(list)
            for m in non_h2h:
                tkey = _normalize_tournament(m.name, schedule, m.external_id)
                if tkey == "other":
                    grouped[f"other_{m.id}"].append(m)
                else:
                    if _WOMENS_RE.search(m.name):
                        tkey = tkey + "_womens"
                    grouped[tkey].append(m)
            grouped, folded_aliases = _fold_sponsor_split_tournaments(grouped)

            open_candidates: list[dict] = []
            for tkey, tmkts in grouped.items():
                sched_entry = _schedule_for_tournament(tkey, schedule_by_key)
                if _has_graded_winner_market(tmkts):
                    t_rec = time.perf_counter()
                    tmkts = await _exec_lookup(
                        "reconcile_winner",
                        _reconcile_finished_winner_markets_from_readings(
                            tmkts,
                            db,
                            start_date=sched_entry.get("start_date"),
                            end_date=sched_entry.get("end_date"),
                        ),
                    )
                    active_stmt.clear()
                    stmt_log.append(
                        ("reconcile_winner", len(tmkts), (time.perf_counter() - t_rec) * 1000.0)
                    )
                entry = _build_graded_tournament(tkey, tmkts, sched_entry)
                if entry is None:
                    open_only = [m for m in tmkts if getattr(m, "status", "open") == "open"]
                    if open_only:
                        entry = _build_one_tournament(tkey, open_only, {})
                if entry:
                    open_candidates.append(entry)

            if open_candidates:
                golfer_to_tourns: dict[str, set[str]] = defaultdict(set)
                for t in open_candidates:
                    for g in t.get("_all_golfers", t.get("golfers", [])):
                        mk = _match_key(g["name"])
                        if mk:
                            golfer_to_tourns[mk].add(t["key"])
                tourn_by_commence: list[tuple[datetime, str]] = []
                for t in open_candidates:
                    ct_str = t.get("commence_time")
                    if ct_str:
                        try:
                            tourn_by_commence.append((datetime.fromisoformat(ct_str), t["key"]))
                        except (ValueError, TypeError):
                            # Skip malformed commence_time strings when indexing H2H fallback dates.
                            continue
                h2h_by_tourn: dict[str, list[dict]] = defaultdict(list)
                for hm in h2h_raw:
                    tk = _route_h2h_to_tournament(hm, golfer_to_tourns, tourn_by_commence, schedule)
                    tk = folded_aliases.get(tk, tk)
                    if tk:
                        h2h_by_tourn[tk].append(_build_h2h_entry(hm, tk))
                for t in open_candidates:
                    if t.get("winner_market_id"):
                        t["h2h_matchups"] = []
                    else:
                        raw_m = h2h_by_tourn.get(t["key"], [])
                        seen_p: set[tuple[str, str]] = set()
                        deduped_h2h: list[dict] = []
                        for hm_entry in raw_m:
                            pair_k = tuple(sorted([
                                _match_key(hm_entry["golfer_a"]["name"]) or hm_entry["golfer_a"]["name"].lower(),
                                _match_key(hm_entry["golfer_b"]["name"]) or hm_entry["golfer_b"]["name"].lower(),
                            ]))
                            if pair_k not in seen_p:
                                seen_p.add(pair_k)
                                deduped_h2h.append(hm_entry)
                        t["h2h_matchups"] = deduped_h2h
                _promote_team_matchup_to_card(open_candidates)
                open_candidates = _drop_contentless_team_cards(open_candidates)
                _enrich_with_schedule(open_candidates, schedule_by_key)
                open_candidates = _filter_stale_tournaments(open_candidates, now)
                _fill_dates_from_calendar(open_candidates, now)

                matched_open = next(
                    (t for t in open_candidates if (t.get("slug") or _clean_slug(t["name"])) == slug),
                    None,
                )
                if matched_open is not None:
                    try:
                        from app.tasks.redis_state import get_redis_client
                        redis_client = get_redis_client()
                    except Exception:
                        redis_client = None
                    open_tourn_mkts = grouped.get(matched_open.get("key") or "") or []
                    cutoff, _basis = _pregame_cutoff(matched_open, open_tourn_mkts, redis_client)
                    if cutoff is not None and cutoff <= now:
                        matched_open["pregame_as_of"] = cutoff.isoformat()
                    return matched_open, False

        comp_ids: list[int] = []
        comp_key = None
        for m in all_matched_raw:
            if not _is_golf_market(m):
                continue
            k = _normalize_tournament(m.name or "", None, getattr(m, "external_id", None))
            disp = TOURNAMENT_DISPLAY_NAMES.get(k, k.replace("_", " ").title())
            if _clean_slug(disp) == slug or _clean_slug(k.replace("_", " ")) == slug:
                comp_ids.append(m.id)
                if not comp_key:
                    comp_key = k

        if not comp_ids:
            return None, False

        comp_markets = [loaded_by_id[i] for i in comp_ids if i in loaded_by_id]
        if not comp_markets:
            return None, False

        key = comp_key or slug
        display_name = TOURNAMENT_DISPLAY_NAMES.get(key, key.replace("_", " ").title())
        winner_close_dates = [
            d
            for m in comp_markets
            if _tournament_market_type(getattr(m, "name", "") or "")[0] == "winner"
            for d in (
                _as_utc_date(
                    getattr(m, "resolution_date", None)
                    or getattr(m, "settled_at", None)
                ),
            )
            if d is not None
        ]
        start_date = None
        end_date = None
        venue = None
        schedule_status = None
        for event in schedule:
            ename = event.get("name", "")
            ekey = event.get("key", "")
            nk = _normalize_tournament(ename)
            nd = TOURNAMENT_DISPLAY_NAMES.get(nk, "")
            if slug in (
                _clean_slug(ename),
                _clean_slug(ekey.replace("_", " ")),
                _clean_slug(nd) if nd else "",
            ):
                sched_end_d = _as_utc_date(event.get("end_date"))
                if (
                    winner_close_dates
                    and sched_end_d is not None
                    and all(abs((sched_end_d - wd).days) > 21 for wd in winner_close_dates)
                ):
                    # Next season's schedule row (e.g. 2027 Masters) cannot override
                    # a completed 2026 edition's dates or status.
                    continue
                start_date = event.get("start_date")
                end_date = event.get("end_date")
                venue = event.get("venue") or event.get("course")
                schedule_status = event.get("status")
                break

        if _has_graded_winner_market(comp_markets):
            t_rec = time.perf_counter()
            comp_markets = await _exec_lookup(
                "reconcile_winner",
                _reconcile_finished_winner_markets_from_readings(
                    comp_markets,
                    db,
                    start_date=start_date,
                    end_date=end_date,
                ),
            )
            active_stmt.clear()
            stmt_log.append(
                ("reconcile_winner", len(comp_markets), (time.perf_counter() - t_rec) * 1000.0)
            )

        (
            golfers,
            market_ids_c,
            market_names_c,
            market_sources_c,
            authoritative_field_applied,
        ) = _assemble_completed_winner_field_with_membership(
            _one_edition(comp_markets, start_date)
        )

        graded_start = start_date
        graded_end = end_date
        if graded_start is None or graded_end is None:
            resolved_winners = [
                m
                for m in comp_markets
                if getattr(m, "status", None) == "resolved"
                and getattr(m, "mutually_exclusive", None)
                and getattr(m, "market_type", None) in (None, "field")
                and _tournament_market_type(getattr(m, "name", "") or "")[0] == "winner"
                and _as_utc_date(getattr(m, "commence_time", None)) is not None
                and _as_utc_date(
                    getattr(m, "resolution_date", None)
                    or getattr(m, "settled_at", None)
                )
                is not None
            ]
            if resolved_winners:
                latest_m = max(
                    resolved_winners,
                    key=lambda m: _as_utc_date(
                        getattr(m, "resolution_date", None)
                        or getattr(m, "settled_at", None)
                    ),
                )
                graded_start = _as_utc_date(latest_m.commence_time)
                graded_end = _as_utc_date(
                    latest_m.resolution_date or latest_m.settled_at
                )

        graded = _build_graded_tournament(
            key, comp_markets, {"start_date": graded_start, "end_date": graded_end}
        )
        if graded:
            return (
                {
                    **graded,
                    "slug": slug,
                    "start_date": start_date or graded.get("start_date"),
                    "end_date": end_date or graded.get("end_date"),
                    "venue": venue,
                    "resolution_date": end_date or graded.get("resolution_date"),
                },
                True,
            )

        return (
            {
                "name": display_name,
                "slug": slug,
                "key": key,
                "is_major": key.removesuffix("_womens") in MAJOR_TOURNAMENTS,
                "is_womens": bool(_WOMENS_RE.search(display_name)),
                "start_date": start_date,
                "end_date": end_date,
                "venue": venue,
                "location": None,
                "schedule_status": schedule_status,
                "commence_time": start_date,
                "resolution_date": end_date,
                "golfers": golfers,
                "market_ids": market_ids_c,
                "market_names": market_names_c,
                "market_sources": market_sources_c,
                "_all_golfers": golfers,
                "_authoritative_field_applied": authoritative_field_applied,
            },
            True,
        )

    async def _resolve_ident_rows(
        ident_rows: Sequence[Any],
    ) -> tuple[dict | None, dict[int, FuturesMarket], bool]:
        loaded_by_id.clear()
        matched_open_cores: set[str] = set()
        matched_row_ids_set: set[int] = set()
        row_meta: list[tuple[int, str, str, str]] = []

        for m in ident_rows:
            if not _is_golf_market(m):
                continue
            m_name = getattr(m, "name", "") or ""
            ext_id = getattr(m, "external_id", None)
            is_w = bool(_WOMENS_RE.search(m_name))

            raw_key = _normalize_tournament(m_name, schedule, ext_id)
            plain_key = _normalize_tournament(m_name, None, ext_id)
            open_key = (raw_key + "_womens") if (raw_key != "other" and is_w) else raw_key
            open_plain_key = (
                (plain_key + "_womens") if (plain_key != "other" and is_w) else plain_key
            )

            cand_slugs = (
                *_schedule_display_slugs(open_key, schedule_by_key),
                *_schedule_display_slugs(open_plain_key, schedule_by_key),
                *_schedule_display_slugs(raw_key, schedule_by_key),
                *_schedule_display_slugs(plain_key, schedule_by_key),
            )
            m_name_slug = (
                _clean_slug(_strip_market_chrome(m_name)) if raw_key == "other" else ""
            )
            if slug in cand_slugs or (m_name_slug and m_name_slug == slug):
                matched_row_ids_set.add(int(m.id))
                core = _fold_core(open_key)
                if core and (set(core.split("_")) - _FOLD_GENERIC_TOKENS):
                    matched_open_cores.add(core)

            row_meta.append((int(m.id), open_key, plain_key, m_name))

        if matched_open_cores:
            for mid, open_key, plain_key, _ in row_meta:
                if (
                    _fold_core(open_key) in matched_open_cores
                    or _fold_core(plain_key) in matched_open_cores
                ):
                    matched_row_ids_set.add(mid)

        matched_ids_ordered: list[int] = []
        winner_ids: list[int] = []
        fallback_ids: list[int] = []
        for mid, open_key, plain_key, m_name in row_meta:
            if mid not in matched_row_ids_set:
                continue
            matched_ids_ordered.append(mid)
            if _is_phase1_winner_candidate(m_name, open_key, plain_key):
                winner_ids.append(mid)
            else:
                fallback_ids.append(mid)

        if not matched_ids_ordered:
            return None, {}, False

        if winner_ids:
            t1 = time.perf_counter()
            res_w = await _exec_lookup(
                "lookup_markets",
                db.execute(
                    select(FuturesMarket)
                    .options(selectinload(FuturesMarket.outcomes))
                    .where(FuturesMarket.id.in_(winner_ids))
                ),
            )
            loaded_w = res_w.scalars().unique().all()
            active_stmt.clear()
            stmt_log.append(("lookup_markets", len(loaded_w), (time.perf_counter() - t1) * 1000.0))
            for m in loaded_w:
                loaded_by_id[m.id] = m
            winner_raw = [loaded_by_id[mid] for mid in winner_ids if mid in loaded_by_id]
            tourn, from_comp = await _resolve_from_matched(winner_raw)
            if tourn is not None:
                return tourn, dict(loaded_by_id), from_comp

        if fallback_ids:
            t2 = time.perf_counter()
            stmt_label = "lookup_markets_fallback" if winner_ids else "lookup_markets"
            res_fb = await _exec_lookup(
                stmt_label,
                db.execute(
                    select(FuturesMarket)
                    .options(selectinload(FuturesMarket.outcomes))
                    .where(FuturesMarket.id.in_(fallback_ids))
                ),
            )
            loaded_fb = res_fb.scalars().unique().all()
            active_stmt.clear()
            stmt_log.append((stmt_label, len(loaded_fb), (time.perf_counter() - t2) * 1000.0))
            for m in loaded_fb:
                loaded_by_id[m.id] = m
            combined_raw = [loaded_by_id[mid] for mid in matched_ids_ordered if mid in loaded_by_id]
            tourn, from_comp = await _resolve_from_matched(combined_raw)
            return tourn, dict(loaded_by_id), from_comp

        return None, dict(loaded_by_id), False

    patterns = _timeline_slug_name_patterns(slug, schedule_by_key)
    if patterns:
        t_narrow = time.perf_counter()
        narrow_stmt = golf_identity_select().where(
            or_(*(FuturesMarket.name.ilike(p) for p in patterns))
        )
        narrow_rows = (
            await _exec_lookup("lookup_ident_narrow", db.execute(narrow_stmt))
        ).all()
        active_stmt.clear()
        stmt_log.append(
            ("lookup_ident_narrow", len(narrow_rows), (time.perf_counter() - t_narrow) * 1000.0)
        )
        if narrow_rows:
            tourn, out_by_id, from_comp = await _resolve_ident_rows(narrow_rows)
            if tourn is not None:
                return tourn, out_by_id, from_comp

    t0 = time.perf_counter()
    ident_res = await _exec_lookup("lookup_ident", db.execute(golf_identity_select()))
    ident_rows = ident_res.all()
    active_stmt.clear()
    stmt_log.append(("lookup_ident", len(ident_rows), (time.perf_counter() - t0) * 1000.0))
    return await _resolve_ident_rows(ident_rows)


def _is_range_play_cleanly_settled(
    latest_by_oid: Mapping[int, tuple[datetime, float]],
    groups: Sequence[Sequence[int]],
    end_day_utc: datetime,
    settled_winner_ids: set[int],
) -> bool:
    """Return True only when every drawn market group holds the actual result (1.0/0.0) on/after ``end_day_utc``.

    Never fire on live 99c/1c Kalshi readings (``0.99``/``0.01``) because an open market can sit
    at 99 cents for hours and still swing before final settlement.
    """
    non_empty_groups = [grp for grp in groups if grp]
    if not non_empty_groups:
        return False
    for grp in non_empty_groups:
        w_candidates = [
            oid
            for oid in grp
            if oid in latest_by_oid
            and latest_by_oid[oid][0] >= end_day_utc
            and latest_by_oid[oid][1] >= 0.9999
        ]
        if not w_candidates:
            return False
        grp_settled = settled_winner_ids.intersection(grp)
        if grp_settled:
            winner_oid = next((w for w in w_candidates if w in grp_settled), None)
            if winner_oid is None:
                return False
        else:
            winner_oid = w_candidates[0]
        for oid in grp:
            if oid == winner_oid:
                continue
            entry = latest_by_oid.get(oid)
            if entry is not None and entry[1] > 0.0001:
                return False
    return True


async def _load_golf_timeline_snapshots_pg(
    db: AsyncSession,
    *,
    outcome_ids: list[int],
    now: datetime,
    is_completed: bool,
    hours: int,
    full_range: bool,
    commence_dt: datetime | None,
    is_live: bool,
    max_reading_age: timedelta,
    deadline_mono: float,
    is_disconnected,
    drawn_outcome_ids: Sequence[int] | None = None,
    anchor_rest_outcome_ids: Sequence[int] | None = None,
    stmt_log: list[tuple[str, int | str, float]] | None = None,
    active_stmt: dict[str, Any] | None = None,
    anchor_eval_ats_out: list[datetime] | None = None,
    anchor_readings_out: list[SnapshotReading] | None = None,
    end_cap_dt: datetime | None = None,
    finished_select_drawn_fn: Callable[
        [list[datetime], list[SnapshotReading]], tuple[list[int], list[int]]
    ]
    | None = None,
    anchor_count: int | None = None,
    end_day_start: datetime | None = None,
    outcome_market_id_map: Mapping[int, int] | None = None,
    settled_winner_ids: Sequence[int] | None = None,
) -> tuple[list[SnapshotReading], datetime | None]:
    """Load indexed per-bucket snapshot readings on PostgreSQL using ``idx_fos_outcome_captured``."""

    async def _guard() -> None:
        if await is_disconnected():
            raise GolfTimelineAbortedError("client_disconnected")
        if time.monotonic() >= deadline_mono:
            raise GolfTimelineAbortedError("deadline_exceeded")

    sql_step_budget_s = (GOLF_TIMELINE_PG_STATEMENT_TIMEOUT_MS / 1000.0) + 1.0

    async def _exec_bounded(stmt_name: str, stmt, params: dict | None = None):
        if active_stmt is not None:
            active_stmt["name"] = stmt_name
            active_stmt["t0"] = time.perf_counter()
        await _guard()
        remaining = deadline_mono - time.monotonic()
        if remaining <= 0:
            raise GolfTimelineAbortedError("deadline_exceeded")
        coro = db.execute(stmt, params) if params is not None else db.execute(stmt)
        try:
            return await asyncio.wait_for(coro, timeout=min(remaining, sql_step_budget_s))
        except asyncio.TimeoutError as exc:
            raise GolfTimelineAbortedError("deadline_exceeded") from exc

    def _note_rows(stmt_name: str, t_start: float, row_count: int) -> None:
        if active_stmt is not None:
            active_stmt.clear()
        if stmt_log is not None:
            stmt_log.append((stmt_name, int(row_count), (time.perf_counter() - t_start) * 1000.0))

    def _parse_snapshot_rows(
        rows,
        target: list[SnapshotReading],
        seen: set[tuple[int, datetime]],
    ) -> None:
        for idx, row in enumerate(rows):
            if (idx & 2047) == 0 and time.monotonic() >= deadline_mono:
                raise GolfTimelineAbortedError("deadline_exceeded")
            cap_utc = _ensure_utc(row.captured_at)
            key = (int(row.outcome_id), cap_utc)
            if key in seen:
                continue
            seen.add(key)
            target.append(
                SnapshotReading(
                    outcome_id=int(row.outcome_id),
                    captured_at=cap_utc,
                    valid_until=(
                        _ensure_utc(row.valid_until)
                        if row.valid_until is not None
                        else None
                    ),
                    probability=(
                        float(row.probability) if row.probability is not None else None
                    ),
                    yes_bid=float(row.yes_bid) if row.yes_bid is not None else None,
                    yes_ask=float(row.yes_ask) if row.yes_ask is not None else None,
                )
            )

    probe_ids = [
        int(oid) for oid in (drawn_outcome_ids if drawn_outcome_ids is not None else outcome_ids)
    ]
    rest_ids = [int(oid) for oid in (anchor_rest_outcome_ids or ())]
    if not probe_ids:
        return [], None

    t_set = time.perf_counter()
    await _exec_bounded(
        "set_timeout",
        text(f"SET LOCAL statement_timeout = '{GOLF_TIMELINE_PG_STATEMENT_TIMEOUT_MS}'"),
    )
    _note_rows("set_timeout", t_set, 0)

    read_anchor: datetime | None = now
    if is_completed:
        t_lat = time.perf_counter()
        if end_cap_dt is not None:
            max_ts = (
                await _exec_bounded(
                    "latest_capped",
                    _TIMELINE_LATEST_CAPPED_SQL,
                    {"outcome_ids": probe_ids, "end_cap": _ensure_utc(end_cap_dt)},
                )
            ).scalar_one_or_none()
            _note_rows("latest_capped", t_lat, 1 if max_ts is not None else 0)
        else:
            max_ts = (
                await _exec_bounded("latest", _TIMELINE_LATEST_SQL, {"outcome_ids": probe_ids})
            ).scalar_one_or_none()
            _note_rows("latest", t_lat, 1 if max_ts is not None else 0)
        read_anchor = _ensure_utc(max_ts) if max_ts is not None else None

    if read_anchor is None:
        return [], None

    effective_hours = max(1, min(int(hours), GOLF_TIMELINE_FULL_MAX_DAYS * 24))
    window_floor = (
        read_anchor - timedelta(days=GOLF_TIMELINE_FULL_MAX_DAYS)
        if full_range
        else read_anchor - timedelta(hours=effective_hours)
    )

    t_first = time.perf_counter()
    first_ts = (
        await _exec_bounded(
            "first",
            _TIMELINE_FIRST_SQL,
            {
                "outcome_ids": probe_ids,
                "window_floor": window_floor,
                "read_anchor": read_anchor,
            },
        )
    ).scalar_one_or_none()
    _note_rows("first", t_first, 1 if first_ts is not None else 0)

    if first_ts is None:
        return [], None

    cutoff, _actual_hours, play_start, play_boundary, pre_step, unstarted_step = (
        resolve_timeline_window_bounds(
            first_ts,
            read_anchor,
            hours=hours,
            full_range=full_range,
            commence_time=commence_dt,
            is_live=is_live,
            max_buckets=GOLF_TIMELINE_MAX_BUCKETS,
            pre_tee_max_buckets=GOLF_TIMELINE_PRE_TEE_MAX_BUCKETS,
        )
    )

    pre_eval_ats, play_eval_ats = plan_probe_eval_times(
        cutoff,
        read_anchor,
        play_start=play_start,
        play_boundary=play_boundary,
        pre_step=pre_step,
        unstarted_step=unstarted_step,
        max_buckets=GOLF_TIMELINE_MAX_BUCKETS,
        first_snap_at=_ensure_utc(first_ts),
    )
    all_eval_ats = [*pre_eval_ats, *play_eval_ats]
    if not all_eval_ats:
        return [], _ensure_utc(first_ts)

    min_fresh_floor = cutoff - max_reading_age

    def _chunk_evals(prefix: str, eval_list: list[datetime]) -> list[tuple[str, list[datetime]]]:
        if not eval_list:
            return []
        if len(eval_list) <= GOLF_TIMELINE_PROBE_BUCKET_CHUNK:
            return [(prefix, eval_list)]
        return [
            (f"{prefix}_{idx + 1}", eval_list[off : off + GOLF_TIMELINE_PROBE_BUCKET_CHUNK])
            for idx, off in enumerate(range(0, len(eval_list), GOLF_TIMELINE_PROBE_BUCKET_CHUNK))
        ]

    readings: list[SnapshotReading] = []
    seen_keys: set[tuple[int, datetime]] = set()
    remaining_budget = GOLF_TIMELINE_MAX_SQL_ROWS

    if (
        finished_select_drawn_fn is not None
        and anchor_readings_out is not None
        and anchor_eval_ats_out is not None
    ):
        first_utc = _ensure_utc(first_ts)
        start_anchor_floor = max(cutoff, first_utc)
        anchor_candidates = [dt for dt in all_eval_ats if dt > start_anchor_floor]
        if not anchor_candidates:
            anchor_candidates = list(all_eval_ats)
        anchor_eval_ats = pick_anchor_eval_times(
            anchor_candidates,
            play_start=play_start,
            count=anchor_count or GOLF_TIMELINE_FINISHED_ANCHOR_COUNT,
        )
        if anchor_eval_ats:
            if remaining_budget < 0:
                raise GolfTimelineAbortedError("row_budget_exceeded")
            all_ids = [int(oid) for oid in outcome_ids]
            anchor_floor = anchor_eval_ats[0] - max_reading_age
            t_anc = time.perf_counter()
            anchor_rows = (
                await _exec_bounded(
                    "probe_anchors",
                    _TIMELINE_PROBE_BUCKETS_SQL,
                    {
                        "outcome_ids": all_ids,
                        "eval_ats": anchor_eval_ats,
                        "min_fresh_floor": anchor_floor,
                        "max_rows": remaining_budget + 1,
                    },
                )
            ).all()
            _note_rows("probe_anchors", t_anc, len(anchor_rows))
            if len(anchor_rows) > remaining_budget:
                raise GolfTimelineAbortedError("row_budget_exceeded")
            remaining_budget -= len(anchor_rows)
            anchor_eval_ats_out[:] = anchor_eval_ats
            seen_anchor: set[tuple[int, datetime]] = set()
            _parse_snapshot_rows(anchor_rows, anchor_readings_out, seen_anchor)
            sel_drawn, _sel_rest = finished_select_drawn_fn(
                anchor_eval_ats, anchor_readings_out
            )
            if sel_drawn:
                probe_ids = [int(oid) for oid in sel_drawn]
                rest_ids = []

    async def _run_probe_batches(batches: list[tuple[str, list[datetime]]]) -> None:
        nonlocal remaining_budget
        for batch_name, batch_evals in batches:
            if remaining_budget < 0:
                raise GolfTimelineAbortedError("row_budget_exceeded")
            t_batch = time.perf_counter()
            part_rows = (
                await _exec_bounded(
                    batch_name,
                    _TIMELINE_PROBE_BUCKETS_SQL,
                    {
                        "outcome_ids": probe_ids,
                        "eval_ats": batch_evals,
                        "min_fresh_floor": min_fresh_floor,
                        "max_rows": remaining_budget + 1,
                    },
                )
            ).all()
            _note_rows(batch_name, t_batch, len(part_rows))
            if len(part_rows) > remaining_budget:
                raise GolfTimelineAbortedError("row_budget_exceeded")
            remaining_budget -= len(part_rows)
            _parse_snapshot_rows(part_rows, readings, seen_keys)

    if play_start is not None and play_eval_ats:
        range_start = max(cutoff, _ensure_utc(play_start))
        first_utc = _ensure_utc(first_ts)
        pre_range_end = (
            min(range_start, _ensure_utc(play_boundary))
            if play_boundary is not None
            else range_start
        )
        if (
            pre_eval_ats
            and pre_range_end > cutoff
            and (range_start - cutoff) <= timedelta(days=GOLF_TIMELINE_PRE_RANGE_MAX_DAYS)
        ):
            carry_probes: list[datetime] = []
            if not full_range or cutoff > first_utc:
                carry_probes.append(cutoff)
            carry_probes.extend(dt for dt in pre_eval_ats if dt > pre_range_end)
            if carry_probes:
                await _run_probe_batches([("probe_carry_in", sorted(set(carry_probes)))])
            if remaining_budget < 0:
                raise GolfTimelineAbortedError("row_budget_exceeded")
            t_pre_rng = time.perf_counter()
            pre_rng_rows = (
                await _exec_bounded(
                    "range_pre",
                    _TIMELINE_RANGE_PLAY_SQL,
                    {
                        "outcome_ids": probe_ids,
                        "range_start": cutoff,
                        "range_end": pre_range_end - timedelta(microseconds=1),
                        "step_s": float(max(60, int(pre_step))),
                        "max_rows": remaining_budget + 1,
                    },
                )
            ).all()
            _note_rows("range_pre", t_pre_rng, len(pre_rng_rows))
            if len(pre_rng_rows) > remaining_budget:
                raise GolfTimelineAbortedError("row_budget_exceeded")
            remaining_budget -= len(pre_rng_rows)
            _parse_snapshot_rows(pre_rng_rows, readings, seen_keys)
        else:
            pre_batches = (
                _chunk_evals("probe_pre", pre_eval_ats)
                if pre_eval_ats
                else [("probe_carry_in", [range_start])]
            )
            await _run_probe_batches(pre_batches)

        play_chunks = plan_range_play_chunks(
            range_start,
            read_anchor,
            outcome_count=len(probe_ids),
            step_seconds=GOLF_TIMELINE_PLAY_BUCKET_SECONDS,
        )
        check_early_stop = (
            is_completed
            and end_day_start is not None
            and len(play_chunks) > 1
        )
        end_day_utc: datetime | None = None
        market_groups: list[list[int]] = []
        settled_winner_set: set[int] = set()
        latest_by_oid: dict[int, tuple[datetime, float]] = {}
        if check_early_stop and end_day_start is not None:
            end_day_utc = _ensure_utc(end_day_start)
            settled_winner_set = {int(oid) for oid in (settled_winner_ids or ())}
            if outcome_market_id_map:
                by_mkt: dict[int, list[int]] = defaultdict(list)
                for oid in probe_ids:
                    by_mkt[int(outcome_market_id_map.get(oid, 0))].append(oid)
                market_groups = list(by_mkt.values())
            else:
                market_groups = [list(probe_ids)]
            for r in readings:
                if r.probability is None:
                    continue
                prev = latest_by_oid.get(r.outcome_id)
                if prev is None or r.captured_at >= prev[0]:
                    latest_by_oid[r.outcome_id] = (r.captured_at, float(r.probability))

        for chunk_idx, (chunk_start, chunk_end) in enumerate(play_chunks):
            if remaining_budget < 0:
                raise GolfTimelineAbortedError("row_budget_exceeded")
            stmt_name = (
                "range_play" if len(play_chunks) == 1 else f"range_play_{chunk_idx + 1}"
            )
            t_play = time.perf_counter()
            play_rows = (
                await _exec_bounded(
                    stmt_name,
                    _TIMELINE_RANGE_PLAY_SQL,
                    {
                        "outcome_ids": probe_ids,
                        "range_start": chunk_start,
                        "range_end": chunk_end,
                        "step_s": float(GOLF_TIMELINE_PLAY_BUCKET_SECONDS),
                        "max_rows": remaining_budget + 1,
                    },
                )
            ).all()
            _note_rows(stmt_name, t_play, len(play_rows))
            if len(play_rows) > remaining_budget:
                raise GolfTimelineAbortedError("row_budget_exceeded")
            remaining_budget -= len(play_rows)
            _parse_snapshot_rows(play_rows, readings, seen_keys)

            if check_early_stop and end_day_utc is not None:
                for row in play_rows:
                    if row.probability is None:
                        continue
                    oid = int(row.outcome_id)
                    cap_utc = _ensure_utc(row.captured_at)
                    prev = latest_by_oid.get(oid)
                    if prev is None or cap_utc >= prev[0]:
                        latest_by_oid[oid] = (cap_utc, float(row.probability))
                if (
                    chunk_idx + 1 < len(play_chunks)
                    and chunk_end >= end_day_utc
                    and _is_range_play_cleanly_settled(
                        latest_by_oid, market_groups, end_day_utc, settled_winner_set
                    )
                ):
                    break
    else:
        await _run_probe_batches(_chunk_evals("probe_pre", pre_eval_ats))

    if rest_ids and anchor_readings_out is not None and anchor_eval_ats_out is not None and readings:
        min_drawn_ts = min(r.captured_at for r in readings)
        first_utc = _ensure_utc(first_ts)
        has_carry_before_cutoff = min_drawn_ts < cutoff
        if has_carry_before_cutoff:
            anchor_candidates = list(all_eval_ats)
        else:
            start_anchor_floor = max(cutoff, first_utc)
            anchor_candidates = [dt for dt in all_eval_ats if dt > start_anchor_floor]
            if not anchor_candidates:
                anchor_candidates = list(all_eval_ats)
        anchor_eval_ats = pick_anchor_eval_times(
            anchor_candidates,
            play_start=play_start,
            count=anchor_count or GOLF_TIMELINE_DIVISOR_ANCHOR_COUNT,
        )
        if anchor_eval_ats:
            if remaining_budget < 0:
                raise GolfTimelineAbortedError("row_budget_exceeded")
            anchor_floor = anchor_eval_ats[0] - max_reading_age
            t_anc = time.perf_counter()
            anchor_rows = (
                await _exec_bounded(
                    "probe_anchors",
                    _TIMELINE_PROBE_BUCKETS_SQL,
                    {
                        "outcome_ids": rest_ids,
                        "eval_ats": anchor_eval_ats,
                        "min_fresh_floor": anchor_floor,
                        "max_rows": remaining_budget + 1,
                    },
                )
            ).all()
            _note_rows("probe_anchors", t_anc, len(anchor_rows))
            if len(anchor_rows) > remaining_budget:
                raise GolfTimelineAbortedError("row_budget_exceeded")
            anchor_eval_ats_out[:] = anchor_eval_ats
            seen_anchor = set()
            _parse_snapshot_rows(anchor_rows, anchor_readings_out, seen_anchor)

    return readings, _ensure_utc(first_ts)


_DEFAULT_GET_GOLF_REF = get_golf
_DEFAULT_BUILD_COMPLETED_REF = _build_completed_tournament


@router.get("/tournaments/{slug}/probability-timeline")
async def get_golf_tournament_probability_timeline(
    slug: str,
    request: Request,
    response: Response,
    top: int = Query(10, ge=1, le=50),
    hours: int = Query(168, ge=1, le=GOLF_TIMELINE_FULL_MAX_HOURS),
    history_range: str | None = Query(None, alias="range"),
    db: AsyncSession = Depends(get_db),
):
    """Blended, field-normalized probability timeline for a golf tournament (#13426).

    Matches ``/api/futures/{id}/probability-timeline`` timestamping (bucket start
    UTC, carrying latest in-force readings before bucket close). Keeps 15-minute
    steps once play starts while coarsening only pre-tee history, anchors
    window bounds on finished tournaments to their own final reading, enforces
    one 90-day ceiling across ``hours`` and ``range=full``, probes indexed history
    per bucket via ``idx_fos_outcome_captured``, and cancels off-thread work
    cooperatively if the caller disconnects or exceeds the request budget.
    """
    req_t0 = time.monotonic()
    deadline_mono = req_t0 + GOLF_TIMELINE_BUILD_BUDGET_S
    stage = "cache_lookup"
    safe_slug = slug.replace("\r\n", "").replace("\n", "").replace("\r", "")[:120]
    safe_range = (history_range or "hours").replace("\r\n", "").replace("\n", "").replace("\r", "")[:32]
    stmt_log: list[tuple[str, int | str, float]] = []
    active_stmt: dict[str, Any] = {}
    drawn_count = 0
    eligible_count = 0
    bucket_count = 0

    async def _is_disconnected() -> bool:
        try:
            return await request.is_disconnected()
        except Exception:
            return False

    async def _build_uncached() -> tuple[dict, bool, bool]:
        nonlocal stage, drawn_count, eligible_count, bucket_count
        stage = "tournament_lookup"
        if await _is_disconnected():
            raise GolfTimelineAbortedError("client_disconnected")
        if time.monotonic() >= deadline_mono:
            raise GolfTimelineAbortedError("deadline_exceeded")

        now = datetime.now(timezone.utc)
        use_fast_lookup = (
            _is_postgresql_session(db)
            and get_golf is _DEFAULT_GET_GOLF_REF
            and _build_completed_tournament is _DEFAULT_BUILD_COMPLETED_REF
        )

        tournament: dict | None = None
        preloaded_by_id: dict[int, FuturesMarket] = {}
        from_completed_builder = False

        if use_fast_lookup:
            tournament, preloaded_by_id, from_completed_builder = (
                await _resolve_timeline_tournament_fast(
                    slug,
                    db,
                    now=now,
                    deadline_mono=deadline_mono,
                    is_disconnected=_is_disconnected,
                    stmt_log=stmt_log,
                    active_stmt=active_stmt,
                )
            )
            if not tournament:
                raise HTTPException(status_code=404, detail=f"Tournament '{slug}' not found")
        else:
            golf_data = await get_golf(db=db)
            tournaments = golf_data.get("tournaments", [])
            for t in tournaments:
                t_slug = t.get("slug") or _clean_slug(t["name"])
                if t_slug == slug:
                    tournament = t
                    break
            if not tournament:
                if await _is_disconnected():
                    raise GolfTimelineAbortedError("client_disconnected")
                remaining = deadline_mono - time.monotonic()
                if remaining <= 0:
                    raise GolfTimelineAbortedError("deadline_exceeded")
                try:
                    tournament = await asyncio.wait_for(
                        _build_completed_tournament(slug, db, golf_data=golf_data),
                        timeout=max(0.1, remaining),
                    )
                except asyncio.TimeoutError as exc:
                    raise GolfTimelineAbortedError("deadline_exceeded") from exc
                from_completed_builder = tournament is not None
                if not tournament:
                    raise HTTPException(status_code=404, detail=f"Tournament '{slug}' not found")

        tourn_key = tournament.get("key") or slug
        market_ids = list(tournament.get("market_ids") or [])

        stage = "load_markets"
        tourn_markets = []
        if market_ids:
            missing_ids = [mid for mid in market_ids if mid not in preloaded_by_id]
            loaded_by_id = dict(preloaded_by_id)
            if missing_ids:
                sql_step_budget_s = (GOLF_TIMELINE_PG_STATEMENT_TIMEOUT_MS / 1000.0) + 1.0
                if await _is_disconnected():
                    raise GolfTimelineAbortedError("client_disconnected")
                remaining = deadline_mono - time.monotonic()
                if remaining <= 0:
                    raise GolfTimelineAbortedError("deadline_exceeded")
                t_mkt = time.perf_counter()
                active_stmt["name"] = "load_markets"
                active_stmt["t0"] = t_mkt
                try:
                    loaded_res = await asyncio.wait_for(
                        db.execute(
                            select(FuturesMarket)
                            .options(selectinload(FuturesMarket.outcomes))
                            .where(FuturesMarket.id.in_(missing_ids))
                        ),
                        timeout=min(remaining, sql_step_budget_s),
                    )
                except asyncio.TimeoutError as exc:
                    raise GolfTimelineAbortedError("deadline_exceeded") from exc
                loaded_rows = loaded_res.scalars().unique().all()
                active_stmt.clear()
                stmt_log.append(
                    ("load_markets", len(loaded_rows), (time.perf_counter() - t_mkt) * 1000.0)
                )
                for m in loaded_rows:
                    loaded_by_id[m.id] = m
            for mid in market_ids:
                market = loaded_by_id.get(mid)
                if market is not None:
                    tourn_markets.append(detach_winner_market(market))

        active_markets = _active_timeline_markets(tourn_key, tourn_markets)
        eligible_outcome_ids = [
            int(o.id)
            for m in active_markets
            for o in (getattr(m, "outcomes", None) or ())
        ]
        eligible_count = len(eligible_outcome_ids)

        plain_entry = {
            "key": tourn_key,
            "name": tournament.get("name") or slug,
            "market_ids": market_ids,
            "market_sources": list(tournament.get("market_sources") or []),
            "golfers": [dict(g) for g in (tournament.get("golfers") or [])],
            "_all_golfers": [dict(g) for g in (tournament.get("_all_golfers") or [])],
        }
        golfers_list = plain_entry["_all_golfers"] or plain_entry["golfers"]

        full_range = (history_range or "").strip().lower() in ("full", "all")
        schedule_status_l = (tournament.get("schedule_status") or "").lower()
        is_live = schedule_status_l in ("in_progress", "in-progress", "live")
        is_completed = (
            from_completed_builder
            or schedule_status_l in ("completed", "final", "finished")
            or bool(tournament.get("winner_market_id"))
            or (
                bool(tourn_markets)
                and all((m.status or "open") != "open" for m in tourn_markets)
            )
        )
        commence_dt = _resolve_golf_timeline_commence_dt(
            tournament, now=now, is_completed=is_completed
        )
        end_cap_dt, end_day_start = _resolve_golf_timeline_end_cap(
            tournament, active_markets, commence_dt=commence_dt, is_completed=is_completed
        )

        drawn_outcome_ids: list[int] | None = None
        rest_outcome_ids: list[int] = []
        use_drawn_only = False
        precomputed_anchors: list[_TimelineAnchorSummary] = []
        finished_select_drawn_fn = None
        if (
            _is_postgresql_session(db)
            and eligible_count > GOLF_TIMELINE_FULL_FIELD_OUTCOME_LIMIT
            and golfers_list
        ):
            if is_completed:
                drawn_count = eligible_count

                def _select_finished_drawn(
                    a_ats: list[datetime],
                    a_rds: list[SnapshotReading],
                ) -> tuple[list[int], list[int]]:
                    nonlocal drawn_outcome_ids, rest_outcome_ids, use_drawn_only, drawn_count
                    peak_probs: dict[str, float] = {}
                    compute_golf_anchor_summaries(
                        tourn_key,
                        tourn_markets,
                        a_ats,
                        [],
                        a_rds,
                        [],
                        max_reading_age=PREGAME_READING_MAX_AGE,
                        peak_probs_out=peak_probs,
                        peak_floor=(
                            (_ensure_utc(commence_dt) - timedelta(hours=24))
                            if commence_dt is not None
                            else None
                        ),
                        commence_time=commence_dt,
                    )
                    if peak_probs:
                        ranked_all = _rank_golfers_by_peak(golfers_list, peak_probs)
                        plain_entry["_all_golfers"] = ranked_all
                        plain_entry["golfers"] = ranked_all
                    sel_drawn, sel_rest = select_drawn_outcome_ids(
                        active_markets,
                        plain_entry["_all_golfers"] or plain_entry["golfers"],
                        top=top,
                        match_key_fn=_match_key,
                        is_team_side_fn=is_team_side_name,
                        canonical_team_fn=canonical_team_side_name,
                        is_prop_outcome_fn=is_prop_outcome,
                    )
                    if sel_drawn and sel_rest:
                        drawn_outcome_ids = sel_drawn
                        rest_outcome_ids = sel_rest
                        use_drawn_only = True
                        drawn_count = len(sel_drawn)
                        drawn_set = set(sel_drawn)
                        precomputed_anchors[:] = compute_golf_anchor_summaries(
                            tourn_key,
                            tourn_markets,
                            a_ats,
                            [r for r in a_rds if r.outcome_id in drawn_set],
                            [r for r in a_rds if r.outcome_id not in drawn_set],
                            sel_drawn,
                            max_reading_age=PREGAME_READING_MAX_AGE,
                            commence_time=commence_dt,
                        )
                        return sel_drawn, sel_rest
                    return [], []

                finished_select_drawn_fn = _select_finished_drawn
            else:
                drawn_ids, rest_ids = select_drawn_outcome_ids(
                    active_markets,
                    golfers_list,
                    top=top,
                    match_key_fn=_match_key,
                    is_team_side_fn=is_team_side_name,
                    canonical_team_fn=canonical_team_side_name,
                    is_prop_outcome_fn=is_prop_outcome,
                )
                if drawn_ids and rest_ids:
                    drawn_outcome_ids = drawn_ids
                    rest_outcome_ids = rest_ids
                    use_drawn_only = True
                    drawn_count = len(drawn_ids)
                else:
                    drawn_count = eligible_count
        else:
            drawn_count = eligible_count

        stage = "load_snapshots"
        readings: list[SnapshotReading] = []
        pg_first_ts: datetime | None = None
        anchor_eval_ats: list[datetime] = []
        anchor_readings: list[SnapshotReading] = []

        if eligible_outcome_ids:
            if _is_postgresql_session(db):
                pg_kwargs: dict[str, Any] = {
                    "outcome_ids": eligible_outcome_ids,
                    "now": now,
                    "is_completed": is_completed,
                    "hours": hours,
                    "full_range": full_range,
                    "commence_dt": commence_dt,
                    "is_live": is_live,
                    "max_reading_age": PREGAME_READING_MAX_AGE,
                    "deadline_mono": deadline_mono,
                    "is_disconnected": _is_disconnected,
                    "stmt_log": stmt_log,
                    "active_stmt": active_stmt,
                }
                if end_cap_dt is not None:
                    pg_kwargs["end_cap_dt"] = end_cap_dt
                if is_completed and end_day_start is not None:
                    pg_kwargs["end_day_start"] = end_day_start
                    pg_kwargs["outcome_market_id_map"] = {
                        int(o.id): int(m.id)
                        for m in active_markets
                        for o in (getattr(m, "outcomes", None) or ())
                    }
                    pg_kwargs["settled_winner_ids"] = [
                        int(o.id)
                        for m in active_markets
                        for o in (getattr(m, "outcomes", None) or ())
                        if getattr(o, "is_winner", None) is True
                        or (
                            getattr(o, "current_probability", None) is not None
                            and float(o.current_probability) >= 0.99
                        )
                    ]
                if finished_select_drawn_fn is not None:
                    pg_kwargs["finished_select_drawn_fn"] = finished_select_drawn_fn
                    pg_kwargs["anchor_eval_ats_out"] = anchor_eval_ats
                    pg_kwargs["anchor_readings_out"] = anchor_readings
                elif use_drawn_only:
                    pg_kwargs["drawn_outcome_ids"] = drawn_outcome_ids
                    pg_kwargs["anchor_rest_outcome_ids"] = rest_outcome_ids
                    pg_kwargs["anchor_eval_ats_out"] = anchor_eval_ats
                    pg_kwargs["anchor_readings_out"] = anchor_readings
                try:
                    readings, pg_first_ts = await _load_golf_timeline_snapshots_pg(
                        db, **pg_kwargs
                    )
                except TypeError:
                    # Keep compatibility with unit-test stubs overriding `_load_golf_timeline_snapshots_pg`.
                    for extra_k in (
                        "stmt_log",
                        "active_stmt",
                        "drawn_outcome_ids",
                        "anchor_rest_outcome_ids",
                        "anchor_eval_ats_out",
                        "anchor_readings_out",
                        "end_cap_dt",
                        "end_day_start",
                        "outcome_market_id_map",
                        "settled_winner_ids",
                        "finished_select_drawn_fn",
                        "anchor_count",
                    ):
                        pg_kwargs.pop(extra_k, None)
                    use_drawn_only = False
                    drawn_outcome_ids = None
                    precomputed_anchors.clear()
                    anchor_eval_ats.clear()
                    anchor_readings.clear()
                    readings, pg_first_ts = await _load_golf_timeline_snapshots_pg(
                        db, **pg_kwargs
                    )
            else:
                read_anchor: datetime | None = now
                if is_completed:
                    t_lat = time.perf_counter()
                    latest_preds = [
                        FuturesOddsSnapshot.outcome_id.in_(eligible_outcome_ids),
                        FuturesOddsSnapshot.probability.isnot(None),
                    ]
                    if end_cap_dt is not None:
                        latest_preds.append(
                            FuturesOddsSnapshot.captured_at <= _ensure_utc(end_cap_dt)
                        )
                    max_ts = (
                        await db.execute(
                            select(sqlfunc.max(FuturesOddsSnapshot.captured_at)).where(
                                *latest_preds
                            )
                        )
                    ).scalar_one_or_none()
                    stmt_log.append(
                        ("latest", 1 if max_ts is not None else 0, (time.perf_counter() - t_lat) * 1000.0)
                    )
                    read_anchor = _ensure_utc(max_ts) if max_ts is not None else None

                if read_anchor is not None:
                    fetch_floor = history_fetch_floor(
                        read_anchor,
                        hours=hours,
                        full_range=full_range,
                        max_reading_age=PREGAME_READING_MAX_AGE,
                    )
                    predicates = [
                        FuturesOddsSnapshot.outcome_id.in_(eligible_outcome_ids),
                        FuturesOddsSnapshot.probability.isnot(None),
                        sqlfunc.coalesce(
                            FuturesOddsSnapshot.valid_until,
                            FuturesOddsSnapshot.captured_at,
                        ) >= fetch_floor,
                    ]
                    if is_completed:
                        predicates.append(FuturesOddsSnapshot.captured_at <= read_anchor)
                    snap_stmt = (
                        select(
                            FuturesOddsSnapshot.outcome_id,
                            FuturesOddsSnapshot.captured_at,
                            FuturesOddsSnapshot.valid_until,
                            FuturesOddsSnapshot.probability,
                            FuturesOddsSnapshot.yes_bid,
                            FuturesOddsSnapshot.yes_ask,
                        )
                        .where(*predicates)
                        .order_by(FuturesOddsSnapshot.captured_at)
                    )
                    t_scan = time.perf_counter()
                    fetched_rows = (await db.execute(snap_stmt)).all()
                    stmt_log.append(
                        ("scan_nonpg", len(fetched_rows), (time.perf_counter() - t_scan) * 1000.0)
                    )
                    for row in fetched_rows:
                        readings.append(
                            SnapshotReading(
                                outcome_id=row.outcome_id,
                                captured_at=row.captured_at,
                                valid_until=row.valid_until,
                                probability=row.probability,
                                yes_bid=row.yes_bid,
                                yes_ask=row.yes_ask,
                            )
                        )

        current_normalized = bool(golfers_list) and all(
            "rendered_percent" in g for g in golfers_list
        )
        cb_key = None if (is_completed or use_drawn_only) else closed_bucket_cache_key(
            slug, [m.id for m in tourn_markets], current_normalized
        )
        cb_copy = get_closed_bucket_cache(cb_key) if cb_key is not None else None
        build_stats: dict[str, int] = {}
        anchor_divisor_totals: list[float] = []

        stage = "python_build"
        if await _is_disconnected():
            raise GolfTimelineAbortedError("client_disconnected")
        if time.monotonic() >= deadline_mono:
            raise GolfTimelineAbortedError("deadline_exceeded")

        cancel_event = threading.Event()
        t0 = time.perf_counter()

        def _build_sync(
            tk: str,
            mkts: list,
            pe: dict,
            rds: list[SnapshotReading],
        ) -> dict:
            if (
                use_drawn_only
                and drawn_outcome_ids is not None
                and (precomputed_anchors or anchor_eval_ats)
            ):
                anchors = (
                    list(precomputed_anchors)
                    if precomputed_anchors
                    else compute_golf_anchor_summaries(
                        tk,
                        mkts,
                        anchor_eval_ats,
                        rds,
                        anchor_readings,
                        drawn_outcome_ids,
                        max_reading_age=PREGAME_READING_MAX_AGE,
                        commence_time=commence_dt,
                    )
                )
                if anchors:
                    anchor_divisor_totals[:] = [
                        float(a.total_divisor_mass) for a in anchors
                    ]
                    evaluator_drawn = prepare_golf_timeline_evaluator(
                        tk,
                        mkts,
                        anchor_summaries=anchors,
                        drawn_outcome_ids=drawn_outcome_ids,
                    )
                    return build_golf_blended_timeline(
                        tk,
                        mkts,
                        pe,
                        rds,
                        evaluate_bucket=evaluator_drawn,
                        match_key_fn=_match_key,
                        top=top,
                        hours=hours,
                        full_range=full_range,
                        commence_time=commence_dt,
                        is_live=is_live,
                        max_reading_age=PREGAME_READING_MAX_AGE,
                        closed_bucket_cache=None,
                        build_stats=build_stats,
                        now=now,
                        cancel_event=cancel_event,
                        deadline_monotonic=deadline_mono,
                        window_first_snap_at=pg_first_ts,
                        pass_eval_at=True,
                        series_end_cap=end_cap_dt,
                        rank_by_peak=is_completed,
                        trim_settled_after=end_day_start,
                    )

            evaluator_full = prepare_golf_timeline_evaluator(tk, mkts)
            return build_golf_blended_timeline(
                tk,
                mkts,
                pe,
                rds,
                evaluate_bucket=evaluator_full,
                match_key_fn=_match_key,
                top=top,
                hours=hours,
                full_range=full_range,
                commence_time=commence_dt,
                is_live=is_live,
                max_reading_age=PREGAME_READING_MAX_AGE,
                closed_bucket_cache=cb_copy,
                build_stats=build_stats,
                now=now,
                cancel_event=cancel_event,
                deadline_monotonic=deadline_mono,
                window_first_snap_at=pg_first_ts,
                series_end_cap=end_cap_dt,
                rank_by_peak=is_completed,
                trim_settled_after=end_day_start,
            )

        worker_task = asyncio.create_task(
            asyncio.to_thread(_build_sync, tourn_key, tourn_markets, plain_entry, readings)
        )
        worker_task.add_done_callback(
            lambda t: t.exception() if not t.cancelled() else None
        )
        abort_reason: str | None = None
        try:
            while not worker_task.done():
                if await _is_disconnected():
                    abort_reason = "client_disconnected"
                    cancel_event.set()
                    break
                remaining = deadline_mono - time.monotonic()
                if remaining <= 0:
                    abort_reason = "deadline_exceeded"
                    cancel_event.set()
                    break
                try:
                    await asyncio.wait_for(
                        asyncio.shield(worker_task), timeout=min(0.15, remaining)
                    )
                except asyncio.TimeoutError:
                    continue
            if cancel_event.is_set() and not worker_task.done():
                try:
                    payload = await asyncio.wait_for(worker_task, timeout=1.5)
                except asyncio.TimeoutError as exc:
                    raise GolfTimelineAbortedError(
                        abort_reason or "deadline_exceeded"
                    ) from exc
            else:
                payload = await worker_task
        except BaseException as exc:
            cancel_event.set()
            if not worker_task.done() and not isinstance(exc, asyncio.CancelledError):
                try:
                    await asyncio.wait_for(worker_task, timeout=1.0)
                except Exception:
                    logger.debug("Golf timeline worker cleanup after abort", exc_info=True)
            raise
        finally:
            cancel_event.set()

        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        bucket_count = int(build_stats.get("total_buckets", 0))
        if cb_key is not None and cb_copy is not None:
            put_closed_bucket_cache(cb_key, cb_copy)
        sql_ms = sum(float(ms) for _, _, ms in stmt_log)
        _, stmts_str = _format_stmt_log(stmt_log)
        anchor_total_str = (
            f"{min(anchor_divisor_totals):.4f}..{max(anchor_divisor_totals):.4f}"
            f"({len(anchor_divisor_totals)})"
            if anchor_divisor_totals
            else "none"
        )
        logger.info(
            "Golf blended timeline built slug=%s range=%s hours=%d completed=%s "
            "outcomes=%d/%d buckets=%d points=%d bucket_s=%s evaluated=%d reused=%d "
            "rows=%d sql_ms=%.1f elapsed_ms=%.1f total_ms=%.1f anchor_total=%s stmts=%s",
            safe_slug,
            safe_range,
            hours,
            is_completed,
            drawn_count,
            eligible_count,
            bucket_count,
            len(payload.get("timeline") or []),
            payload.get("bucket_seconds"),
            build_stats.get("evaluated", 0),
            build_stats.get("reused", 0),
            len(readings),
            sql_ms,
            elapsed_ms,
            (time.monotonic() - req_t0) * 1000.0,
            anchor_total_str,
            stmts_str,
        )
        if is_completed:
            payload["movers_1h"] = []
        else:
            _deltas_1h, _movers_1h = compute_1h_movement_from_timeline(
                payload.get("timeline") or [],
                golfers_list,
            )
            _, _movers_1h = _without_shared_name_moves(
                golfers_list, _deltas_1h, _movers_1h
            )
            payload["movers_1h"] = _movers_1h
        return payload, is_live, is_completed

    try:
        payload, cache_state = await get_or_build_cached_timeline(
            slug,
            top=top,
            hours=hours,
            history_range=history_range,
            builder=_build_uncached,
            is_disconnected=_is_disconnected,
        )
    except HTTPException:
        raise
    except GolfTimelineAbortedError as exc:
        failed_stmt, stmts_str = _format_stmt_log(
            stmt_log, active_stmt, fallback_stmt=stage
        )
        logger.warning(
            "Golf blended timeline aborted slug=%s stage=%s stmt=%s reason=%s "
            "outcomes=%d/%d buckets=%d elapsed_ms=%.1f stmts=%s",
            safe_slug,
            stage,
            failed_stmt,
            exc.reason,
            drawn_count,
            eligible_count,
            bucket_count,
            (time.monotonic() - req_t0) * 1000.0,
            stmts_str,
        )
        try:
            await db.rollback()
        except Exception:
            logger.debug("Golf timeline rollback skipped on abort", exc_info=True)
        raise HTTPException(
            status_code=503,
            detail="Golf probability timeline temporarily unavailable",
        ) from exc
    except Exception as exc:
        from sqlalchemy.exc import DBAPIError

        if isinstance(exc, (TimeoutError, DBAPIError)):
            failed_stmt, stmts_str = _format_stmt_log(
                stmt_log, active_stmt, fallback_stmt=stage
            )
            logger.warning(
                "Golf blended timeline timed out slug=%s stage=%s stmt=%s err=%s "
                "outcomes=%d/%d buckets=%d elapsed_ms=%.1f stmts=%s",
                safe_slug,
                stage,
                failed_stmt,
                type(exc).__name__,
                drawn_count,
                eligible_count,
                bucket_count,
                (time.monotonic() - req_t0) * 1000.0,
                stmts_str,
            )
            try:
                await db.rollback()
            except Exception:
                logger.debug("Golf timeline rollback skipped on db error", exc_info=True)
            raise HTTPException(
                status_code=503,
                detail="Golf probability timeline temporarily unavailable",
            ) from exc
        raise
    response.headers["X-Timeline-Cache"] = cache_state
    return payload


# ============================================================================
# Live leaderboard (ultra-low-data endpoint)


def _allocate_live_win_field(
    leaderboard: list[dict],
    players: list["DataGolfPlayer"],
    baseline: dict[str, dict],
    *,
    baseline_is_atomic: bool,
) -> None:
    """Use the shared full-field allocation, with an independently scaled day."""
    from app.utils.outcome_display import normalize_display_probs
    from app.utils.futures_market_snapshot import SPECIALTY_FIELD_MASS_MIN

    names = [p.player_name.lower() for p in players]
    rows = [{"name": p.player_name, "probability": p.win} for p in players]
    normalize_display_probs(
        rows,
        field_complete=len(set(names)) == len(names)
        and all(p.win is not None for p in players)
        and sum(p.win for p in players if type(p.win) in (int, float))
        >= SPECIALTY_FIELD_MASS_MIN,
    )
    if (
        len(rows) != len(players)
        or not rows
        or any("rendered_percent" not in row for row in rows)
    ):
        return

    reference = None
    if baseline_is_atomic and set(baseline) == set(names):
        reference = []
        for p in players:
            value = baseline[p.player_name.lower()].get("win_prob")
            reference.append(
                {
                    "name": p.player_name,
                    "probability": value / 100 if type(value) in (int, float) else None,
                }
            )
        normalize_display_probs(
            reference,
            field_complete=sum(
                r["probability"]
                for r in reference
                if type(r["probability"]) in (int, float)
            )
            >= SPECIALTY_FIELD_MASS_MIN,
        )
        if len(reference) != len(players) or any(
            "rendered_percent" not in row for row in reference
        ):
            reference = None

    for index, (entry, row) in enumerate(zip(leaderboard, rows)):
        entry["win_prob"] = row["probability"] * 100
        entry["rendered_percent"] = row["rendered_percent"]
        entry["win_prob_change"] = (
            round((row["probability"] - reference[index]["probability"]) * 100, 1)
            if reference is not None
            else None
        )


# ============================================================================

# In-process cache for leaderboard (avoid hammering DataGolf on every refresh)
_leaderboard_cache: dict[str, tuple[float, dict]] = {}
_LEADERBOARD_CACHE_TTL = 120  # 2 minutes


@router.get("/leaderboard/debug")
async def get_golf_leaderboard_debug(request: Request):
    """Debug: raw DataGolf in-play response, to diagnose field names. Requires admin auth."""
    _check_admin_secret(request=request)
    from app.services.datagolf_api import DataGolfAPIService, redact_api_key
    service = DataGolfAPIService()
    try:
        data = await service._get("preds/in-play", {"tour": "pga"})
    except Exception as e:
        # #10114: httpx error text carries the ?key= URL, so the detail goes to
        # the log (redacted) and the caller gets a fixed string.
        logger.warning("golf leaderboard debug: DataGolf error: %s", redact_api_key(e))
        return {"error": "datagolf_request_failed"}
    finally:
        await service.close()
    # Return raw response with first 3 player entries
    raw_players = data.get("data", [])
    return {
        "info": data.get("info", {}),
        "top_level_keys": sorted(data.keys()),
        "player_count": len(raw_players),
        "sample_players": raw_players[:3],
    }


@router.get("/leaderboard/{tour}")
@router.get("/leaderboard")
async def get_golf_leaderboard(
    tour: str = "pga",
):
    """Live leaderboard with position, score, thru, hole, and win probability.

    Designed for ultra-low-data views — returns everything needed to render
    a lightweight leaderboard table without JavaScript.
    """
    import time

    cache_key = f"leaderboard_{tour}"
    now = time.time()

    # Check cache
    if cache_key in _leaderboard_cache:
        cached_time, cached_data = _leaderboard_cache[cache_key]
        if now - cached_time < _LEADERBOARD_CACHE_TTL:
            return cached_data

    from app.services.datagolf_api import DataGolfAPIService

    service = DataGolfAPIService()
    try:
        players, info = await service.get_in_play_with_info(tour)
    finally:
        await service.close()

    if not players:
        return {
            "status": "no_event",
            "message": "No tournament currently in play",
            "event_name": None,
            "current_round": None,
            "last_updated": None,
            "players": [],
        }

    # Log score availability for debugging
    has_scores = sum(1 for p in players if p.total_score is not None)
    logger.info(
        "Leaderboard: %d players, %d with scores, event=%s, round=%s",
        len(players), has_scores, info.get("event_name"), info.get("current_round"),
    )

    # Sort by position (numeric sort, with CUT/WD at bottom)
    def _pos_sort_key(p):
        pos = (p.position or "999").lstrip("T")
        try:
            return int(pos)
        except ValueError:
            return 9999

    players.sort(key=_pos_sort_key)

    # ----------------------------------------------------------------
    # Load baseline for delta computation.
    # For Round 1, use pre-tournament odds from DataGolf FuturesOutcome
    # (more meaningful than the first in-play snapshot).
    # For subsequent rounds, use start-of-day leaderboard snapshot.
    # ----------------------------------------------------------------
    snapshot_lookup: dict[str, dict] = {}  # player_name -> {position, win_prob, ...}
    baseline_is_atomic = False
    current_round = info.get("current_round")
    try:
        from app.models.models import GolfLeaderboardSnapshot
        from app.services.database import async_session_maker
        from sqlalchemy import select as sa_select
        from zoneinfo import ZoneInfo

        if current_round and current_round >= 2:
            # Rounds 2-4: use start-of-day leaderboard snapshot
            et_now = datetime.now(timezone.utc).astimezone(ZoneInfo("America/New_York"))
            today_start = et_now.replace(hour=0, minute=0, second=0, microsecond=0)

            async with async_session_maker() as snap_session:
                snap_result = await snap_session.execute(
                    sa_select(GolfLeaderboardSnapshot).where(
                        GolfLeaderboardSnapshot.tour == tour,
                        GolfLeaderboardSnapshot.snapshot_date == today_start,
                        GolfLeaderboardSnapshot.snapshot_type == "start_of_day",
                    )
                )
                snapshot = snap_result.scalar_one_or_none()
                if snapshot and snapshot.data:
                    for entry in snapshot.data:
                        name = entry.get("player_name", "")
                        snapshot_lookup[name.lower()] = entry
                    # One stored response is one observation, unlike independently
                    # selected per-outcome snapshots in the Round1 arm below.
                    baseline_is_atomic = len(snapshot_lookup) == len(snapshot.data)
                    logger.info(
                        "Leaderboard: loaded %d-player start-of-day snapshot",
                        len(snapshot_lookup),
                    )
        else:
            # Round 1: use last DataGolf snapshot from before today as baseline
            # (captures pre-tournament odds from close to midnight)
            et_now = datetime.now(timezone.utc).astimezone(ZoneInfo("America/New_York"))
            today_start = et_now.replace(hour=0, minute=0, second=0, microsecond=0)
            cutoff = today_start.astimezone(timezone.utc)

            async with async_session_maker() as snap_session:
                # Find the DataGolf winner market for this tour
                dg_result = await snap_session.execute(
                    sa_select(FuturesMarket).where(
                        FuturesMarket.source == "datagolf",
                        FuturesMarket.external_id.like(f"datagolf:{tour}:%:win"),
                        FuturesMarket.status == "open",
                    )
                )
                dg_market = dg_result.scalar_one_or_none()
                if dg_market:
                    # Get outcome IDs for this market
                    out_result = await snap_session.execute(
                        sa_select(FuturesOutcome.id, FuturesOutcome.name).where(
                            FuturesOutcome.market_id == dg_market.id,
                        )
                    )
                    outcomes = out_result.all()
                    outcome_ids = [o.id for o in outcomes]
                    outcome_names = {o.id: o.name for o in outcomes}

                    if outcome_ids:
                        # Get the last snapshot per outcome before today
                        from sqlalchemy import func as sa_func
                        subq = (
                            sa_select(
                                FuturesOddsSnapshot.outcome_id,
                                sa_func.max(FuturesOddsSnapshot.captured_at).label("max_ts"),
                            )
                            .where(
                                FuturesOddsSnapshot.outcome_id.in_(outcome_ids),
                                FuturesOddsSnapshot.captured_at < cutoff,
                            )
                            .group_by(FuturesOddsSnapshot.outcome_id)
                            .subquery()
                        )
                        snap_result = await snap_session.execute(
                            sa_select(FuturesOddsSnapshot).join(
                                subq,
                                (FuturesOddsSnapshot.outcome_id == subq.c.outcome_id)
                                & (FuturesOddsSnapshot.captured_at == subq.c.max_ts),
                            )
                        )
                        for snap in snap_result.scalars().all():
                            name = outcome_names.get(snap.outcome_id, "")
                            if name and snap.probability is not None:
                                wp = round(float(snap.probability) * 100, 1)
                                snapshot_lookup[name.lower()] = {
                                    "win_prob": wp,
                                    "_at": snap.captured_at,
                                }

                        instants = {entry["_at"] for entry in snapshot_lookup.values()}
                        baseline_is_atomic = (
                            len(instants) == 1
                            and None not in instants
                            and len(snapshot_lookup) == len(outcomes)
                        )

                    logger.info("Leaderboard R1: loaded %d-player pre-round snapshot (cutoff=%s)",
                                len(snapshot_lookup), cutoff.isoformat())
    except Exception as e:
        logger.warning("Leaderboard: could not load baseline: %s", e)

    # Build response
    leaderboard = []
    for p in players:
        # Determine hole — thru "F" means finished round, otherwise it's the hole number
        thru = p.thru
        if thru and thru.upper() == "F":
            hole_display = "F"
        elif thru and thru.isdigit():
            hole_display = f"H{thru}"
        else:
            hole_display = thru or "—"

        # Format scores
        total = p.total_score
        if total is not None:
            score_display = "E" if total == 0 else f"{total:+d}" if total != 0 else "E"
        else:
            score_display = "—"

        today = p.today_score
        if today is not None:
            today_display = "E" if today == 0 else f"{today:+d}" if today != 0 else "E"
        else:
            today_display = "—"

        win_prob = round(p.win * 100, 1) if p.win is not None else None

        # Compute deltas from start-of-day snapshot
        position_change = None
        win_prob_change = None
        snap_entry = snapshot_lookup.get(p.player_name.lower())
        if snap_entry:
            # Position change: positive = moved up the leaderboard
            snap_pos = snap_entry.get("position", "")
            if snap_pos and p.position:
                try:
                    snap_pos_num = int(str(snap_pos).lstrip("T"))
                    cur_pos_num = int(str(p.position).lstrip("T"))
                    position_change = snap_pos_num - cur_pos_num  # positive = climbed
                except (ValueError, TypeError):
                    pass

            # Win probability change
            snap_wp = snap_entry.get("win_prob")
            if snap_wp is not None and win_prob is not None:
                win_prob_change = round(win_prob - snap_wp, 1)

        leaderboard.append({
            "position": p.position or "—",
            "name": p.player_name,
            "score": score_display,
            "total_score_raw": p.total_score,
            "today": today_display,
            "today_raw": p.today_score,
            "thru": thru or "—",
            "hole": hole_display,
            "win_prob": win_prob,
            "win_prob_change": win_prob_change,
            # ANNOTATED — queue 333, C272/B4 zero-read census (#1620).
            # The positional twin of `win_prob_change` directly above, which IS read.
            # One of a pair consumed and the other not reads as an unfinished leaderboard
            # rather than dead weight — "did he move up the board" is the more legible
            # half of the same story. Whether to render it is a PRODUCT question, so
            # plumbing does not answer it by deleting the input.
            "position_change": position_change,
            "top_5_prob": round(p.top_5 * 100, 1) if p.top_5 is not None else None,
            "top_10_prob": round(p.top_10 * 100, 1) if p.top_10 is not None else None,
            "top_20_prob": round(p.top_20 * 100, 1) if p.top_20 is not None else None,
            "make_cut_prob": round(p.make_cut * 100, 1) if p.make_cut is not None else None,
            "current_round": p.current_round,
        })

    # Detect completed tournaments strictly on raw unrounded win probabilities
    # BEFORE rounding: omitted values, all-zero fields, and near-finish pairs
    # like 0.9996/0.0004 must never settle an undecided event (#16769).
    is_completed = is_confirmed_golf_finish([p.win for p in players])

    if not is_completed:
        _allocate_live_win_field(
            leaderboard, players, snapshot_lookup, baseline_is_atomic=baseline_is_atomic
        )

    lb_status = "completed" if is_completed else "live"
    lb_enrichment = enrich_leaderboard_payload(
        leaderboard,
        players,
        info,
        status=lb_status,
    )

    result = {
        "status": lb_status,
        "live_state": lb_enrichment["live_state"],
        "event_name": info.get("event_name", "Unknown Event"),
        "current_round": info.get("current_round"),
        "cut_line": lb_enrichment["cut_line"],
        "play_status": lb_enrichment["play_status"],
        "delay_reason": lb_enrichment["delay_reason"],
        "movers_1h": lb_enrichment["movers_1h"],
        "last_updated": info.get("last_updated") or datetime.now(timezone.utc).isoformat(),
        "tour": tour,
        "player_count": len(leaderboard),
        "has_snapshot": bool(snapshot_lookup),
        "players": leaderboard,
    }

    # Cache it
    _leaderboard_cache[cache_key] = (now, result)

    return result
