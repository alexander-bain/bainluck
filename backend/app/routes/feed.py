"""Unified feed API endpoint.

Merges scored events and scored futures into a single ranked list,
providing a "what's interesting right now" view across all content types.

Supports optional authentication: logged-in users get personalized scoring
based on their favorite teams, sport affinities, and pinned items.
Anonymous users see the generic interestingness feed.
"""

import asyncio
import hashlib
import inspect
import json as _json_module
import logging
import os
import random
import re
import time
import unicodedata
import weakref
from collections import Counter
from collections.abc import Callable, Collection
from contextlib import suppress
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from math import isfinite
from typing import Any, Optional, Union

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import (
    select,
    and_,
    not_,
    or_,
    func,
    case,
    column,
    exists,
    literal,
    true,
    values,
    String,
)
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased, defer, selectinload
from sqlalchemy.orm.attributes import set_committed_value

from app.dependencies.auth import get_optional_user

# #7632. The detail page's five withheld-price arms, batched over a whole pool.
# Module level, not lazy: `routes/futures.py` imports from THIS module only from
# inside a function body, so there is no import-time cycle to break, and a lazy
# import here would buy nothing while hiding the dependency from the reader.
from app.routes.futures import withheld_price_outcome_ids_for_markets
from app.utils.futures_verified_title import (
    SUPER_BOWL_2027_BOARD_ID,
    SUPER_BOWL_2027_PREVIEW_OUTCOME_LIMIT,
)
# Admission bounds for the shared candidate base live WITH the base (they exist
# to bound its Redis key + process-local map), so there is one definition.
from app.utils import candidate_base as _cb_limits
from app.utils import championship_probs_cache as champ_cache
from app.utils.futures_source_mark import (
    futures_card_source_mark,
    mark_futures_card_rows,
)
from app.utils.canonical_market_key import canonical_key_identifies_one_question
from app.utils.graded_out_field_legs import (
    drop_graded_out_legs,
    graded_out_leg_ids_by_market,
)
from app.utils.grid_out_division_legs import (
    drop_out_division_legs,
    out_legs_by_market,
)
from app.utils.discover_provenance import PROVENANCE_HEADER, normalize_provenance
# The state vocabulary has ONE definition (live/048). Discovery imports the name
# rather than spelling the literal so a widened vocabulary is a rename here, not
# a string this route silently stops matching (CERT-786).
from app.utils.event_completion import EVENT_SUSPENDED, finished_event_end_time
from app.utils.event_rails import started_live
from app.utils.lifecycle import served_event_status
from app.utils.score_observation import score_observation_fields
from app.utils.score_source_availability import score_source_unavailable_fields
from app.utils.scheduled_start import loaded_commence_time_source
from app.utils.external_curator_freshness import (
    recall_cutoff as _curator_recall_cutoff,
)
from app.models import Event, Sport, FuturesMarket, FuturesOutcome
from app.models.models import (
    DiscoverInteraction,
    DiscoverReviewDecision,
    ExternalCuratorGroundTruthItem,
    User,
    UserFavorite,
    UserPreference,
    UserPin,
    Team,
)
from app.services import get_db, get_db_rw
from app.utils.discover_final_seating import seat_marquee_finals
from app.utils.live_first_page import hoist_live_events_into_first_page
from app.utils.surface_rank import (
    resolve_surface_profile,
    score_candidate_for_surface,
)
from app.utils.sports_first_page_rails import (
    CLIENT_MARQUEE_FINAL_MAX_AGE_HOURS,
    FINISHED_STATUSES,
    cap_futures_on_games_led_first_page,
    cap_repeated_finished_rails,
    client_deletes_finished_card,
    finished_event_age_anchor,
    swap_client_deleted_finished_off_first_page,
)
from app.utils.sports_imminent_marquee import lead_upcoming_with_imminent_marquee_games
from app.utils.sports_series_order import order_series_games_by_kickoff
from app.utils.tonights_games import (
    MARQUEE_PIN_KEY,
    MAX_LEAD,
    compose_lead,
)

# #4898 — borrowed, not re-implemented. The imminent-kickoff arm has to read a
# `commence_time` the same way the lead pass it feeds reads it; a second parser
# that agrees today is how the two windows drift apart later.
from app.utils.tonights_games import _parse_dt as _parse_feed_datetime
from app.utils.aggregation import (
    SOURCE_WEIGHTS,
    compute_aggregate_probability as _compute_aggregate_probability,
)
from app.utils.event_taxonomy import compute_event_tags, compute_market_tags
from app.utils.market_display_name import (
    elided_trailing_preposition,
    fill_market_display_name_blank,
    futures_reader_name,
)
from app.utils.hero_probability import resolve_hero
from app.utils.probability_eligibility import is_refused
from app.utils.feed_event_candidates import (
    EVENT_CANDIDATE_BUDGET,
    candidate_window_conditions,
    deduplicated_event_ids,
    event_candidate_ids,
)
from app.utils.sports_first_page_rails import SCHEDULED_TIPOFF_GRACE
from app.utils.discover_card_archetypes import classify_discover_card_archetype
from app.utils.series_card_labels import reader_outcome_name
from app.utils.graded_card import (
    card_sum_reason,
    duel_percents_by_side,
    rendered_card_percents,
    rendered_percent,
)
from app.utils.prematch_reading import (
    PREMATCH_PRIOR_SHARED_NAMESPACE,
    prematch_prior_binds,
    prematch_prior_share_key,
    read_prematch_priors,
    resolve_prematch_reading,
)
from app.utils.deadline_family_story import (
    build_deadline_member_contract,
    qualifies_for_deadline_near_certain_exception,
    verify_and_select_deadline_family,
)
from app.utils.discover_bundles import (
    assemble_awards_theme_bundles,
    assemble_deadline_family_bundles,
    assemble_discover_comparison_bundles,
    assemble_geopolitics_theme_bundles,
    assemble_swings_theme_bundles,
    fold_same_question_cards,
)
from app.utils import (
    compute_highlight,
    get_highlight_label,
    should_highlight,
    get_league_tier,
    get_season_multiplier,
)
from app.utils.highlights import parse_game_progress, tier_12_sport_keys
from app.utils.ladder_monotonicity import cumulative_outcome_ladder
from app.utils.participant_images import participant_images_for_event
from app.utils.futures_highlights import (
    compute_futures_highlight,
    CATEGORY_BASE_SCORES,
    # #4079: the threshold that decides whether a movement chip is drawn at
    # all. Imported from the module that OWNS that decision rather than
    # restated, for the reason the sweep imports it too — the producer, the
    # sweep and the copy layer must not drift into three answers about which
    # moves a reader may be told about.
    MODERATE_MOVEMENT_THRESHOLD,
    MODERATE_SURPRISE_THRESHOLD,
    MOVER_MIN_PROBABILITY,
    SPORTS_CATEGORY_BASE,
)
from app.utils.feed_market_quality import (
    _SPORTS_CATEGORIES,
    _story_key as compute_story_key,
    apply_explanation_quality_score,
    apply_quality_score,
    explanation_score_rank,
    quality_score_adjustment,
    quality_score_rank,
    backfill_discover_editorial_tail,
    balance_discover_event_category_mix,
    cap_low_quality_families,
    classify_market_quality,
    confidence_signal,
    cross_source_agreement,
    classify_fabricated_book,
    diversify_discover_first_page,
    diversify_quality_families,
    editorial_archetype,
    DISCOVER_VISIBLE_REASON_FLOOR_WINDOW,
    enforce_discover_scroll_reason_floor,
    enforce_first_page_quality_floor,
    space_discover_concept_families,
    FIRST_PAGE_WHY_NOW_WINDOW,
    has_no_real_price,
    is_locked_near_certain,
    is_lone_midpoint_field,
    is_placeholder_flat_field,
    is_templated_flat_ladder,
    range_ladder_missing_middle,
)
from app.utils.feed_reasons import (
    compose_live_claim,
    generate_event_reason,
    binary_affirmative_outcome,
    binary_affirmative_probability,
    field_is_a_race,
    generate_futures_context_summary,
    generate_futures_headline,
    generate_futures_reason,
    humanize_binary_outcome_name,
    humanize_outcome_names_for_feed,
    pregame_records_caption,
    PREGAME_CLOSE_MATCHUP_LABEL,
    # The one formatter for "a probability delta, said out loud" — imported
    # rather than re-derived so the golf card and the futures cards cannot
    # drift into calling the same number by two different units again.
    _points as format_movement_points,
)
from app.utils.external_curator_ground_truth import (
    load_external_curator_ground_truth_report_from_env,
)
from app.utils.persisted_external_curator_ground_truth import (
    load_persisted_external_curator_ground_truth_report,
    merge_external_curator_ground_truth_reports,
)
from app.utils.feed_quality_debug import (
    apply_db_trace_missing_ground_truth_triage,
    build_feed_quality_debug,
    find_missing_ground_truth_items,
    load_default_ground_truth_items,
    summarize_missing_ground_truth_db_trace,
)
from app.utils.discover_image_policy import (
    apply_discover_image_policy_in_place,
    dedup_discover_tournament_items,
    sanitize_feed_response_images,
)
from app.utils.feed_cache import (
    FEED_LAST_GOOD_MAX_AGE_LIVE_SECONDS,
    FEED_PREWARM_KEY_SCOPE_KEY,
    FEED_PREWARM_MACHINERY_BASE_SCOPE_KEY,
    FEED_PREWARM_OPENING_SCOPE_KEY,
    FEED_PREWARM_SCOPE_KEY,
    FEED_STALE_REFRESH_ALLOW_MACHINERY_SCOPE_KEY,
    FEED_RESPONSE_STALE_TTL_LIVE_GROUPING_ONLY_SECONDS,
    FEED_RESPONSE_STALE_TTL_LIVE_SECONDS,
    FEED_RESPONSE_STALE_TTL_SECONDS,
    FEED_EDITION_FIELD,
    FEED_PAGE_BASE_BUILT_AT_FIELD,
    base_from_last_good,
    build_feed_cache_metadata,
    build_feed_prewarm_request,
    dumps_feed_cache,
    encode_base_last_good,
    feed_edition_token,
    feed_machinery_page_base_key,
    feed_page_base_built_at,
    feed_page_base_cache_key,
    feed_page_base_enabled,
    feed_page_base_fallback_limits,
    feed_page_base_last_good_key,
    feed_page_base_last_good_max_age_s,
    feed_response_cache_key,
    feed_response_cache_ttl,
    feed_response_cache_ttls,
    strip_live_and_started_items_for_last_good,
    inert_principal_share_enabled,
    live_stale_ceiling_seconds,
    live_total_age_headroom_s,
    payload_contains_live_event,
    payload_is_live_only_via_grouping,
    render_feed_page_from_base,
    warm_rail_max_shared_artifact_age_s,
)
from app.utils.ranking_eval import (
    RANKER_VERSION_FIELD,
    RANKER_VERSION_MAX,
    SLATE_ID_MAX,
    clip_event_field,
    ranker_version,
    ranking_snapshots_enabled,
)
from app.utils.feed_editions import (
    EDITION_LEASE_SECONDS,
    EDITION_STATUS_PINNED,
    FEED_EDITION_STATUS_FIELD,
    apply_pinned_edition,
    build_edition_manifest,
    edition_manifest_cache_key,
    edition_policy_fingerprint,
)
from app.utils.discover_display_replay import display_capture_from_request
from app.utils.discover_opening_edition import (
    COMPOSED as OPENING_EDITION_COMPOSED,
    HELD as OPENING_EDITION_HELD,
    compose_opening_edition,
)
from app.utils.polymarket_email_ground_truth import (
    load_polymarket_email_ground_truth_report_from_env,
    summarize_polymarket_email_ground_truth,
)
from app.tasks.enrich_markets import (
    _discover_llm_feature_tokens,
    _discover_llm_score_adjustment,
    # #1808: the ONE version-aware read of market_metadata['discover_llm'].
    # Two writers own that key; importing the v1-only accessor here made every
    # v2-profiled market read as unenriched. Never import a version-specific
    # accessor into the feed path (ruling 021 — share the decision).
    _get_discover_llm_view,
)
from app.utils.eval_promote import (
    EVAL_PROMOTE_ADJ as _EVAL_PROMOTE_ADJ,
    EVAL_DOWNRANK_EXACT as _EVAL_DOWNRANK_EXACT,
    EVAL_DOWNRANK_FAMILY as _EVAL_DOWNRANK_FAMILY,
    EVAL_PROMOTE_ENABLED_KEY as _EVAL_PROMOTE_ENABLED_KEY,
    APPLIED_DECISIONS as _EVAL_APPLIED_DECISIONS,
    clamp_adj as _eval_clamp_adj,
    is_enabled_value as _eval_is_enabled_value,
    ttl_cutoff as _eval_ttl_cutoff,
)
from app.utils.hook_staleness import is_hook_stale
from app.utils.labeling_queue import (
    filter_reviewed_feed_items as _filter_reviewed_feed_items,
    load_reviewed_ranking_keys as _load_reviewed_ranking_keys,
    review_key_for_feed_item as _review_key_for_feed_item,
)
from app.utils.duplicate_condition_outcomes import drop_duplicate_legs
from app.utils.futures_field_coverage import (
    field_leader_is_unsupported,
    field_winner_places,
    greatest_trusted_ask_ceiling,
    has_limited_field_price_coverage,
)
from app.utils.futures_unsupported_price import row_carries_a_verdict
from app.utils.event_twin_fold import fold_twin_events
from app.utils.name_normalization import names_match as _team_name_matches
from app.utils.sport_keys import (
    SPORT_LEAGUE_MAP,
    _WOMENS_COMPETITION_KEYS,
    competition_gender,
    same_sport_same_gender,
    sport_display_name,
    sport_family_key,
)
from app.utils.outcome_display import (
    display_rank_order,
    drop_dominant_field_outcomes,
    drop_incoherent_ladder_outcomes,
    ladder_treatment_collapsed,
    mark_kalshi_ask_ceilings,
    open_kalshi_yes_bid,
)
from app.utils.not_trading import market_not_trading
from app.utils.discover_game_reason import (
    annotate_game_signals,
    apply_game_reasons,
    game_reason_enabled,
    needs_game_signals,
)
from app.utils.personalization import (
    PersonalizationContext,
    canonical_discover_category,
    compute_event_multiplier,
    compute_futures_multiplier,
    compute_sport_affinity_multiplier,
    followed_sport_categories,
    followed_team_ids_from_ctx,
    is_new_discover_reader,
    is_returning_reader,
    my_stuff_admits_followed_sport,
)
from app.routes.admin_utils import _check_admin_auth, _resolve_admin_email
from app.utils import futures_market_snapshot as _futures_snapshot
from app.utils import principal_independent_cache as _pic
from app.utils.principal_independent_cache import (
    bind_reuse_sink as _bind_shared_reuse_sink,
)
from app.routes.events import _build_team_lookup, _format_team_data, _team_for_event

logger = logging.getLogger(__name__)

router = APIRouter()

# --- Card recycling for exhausted feeds (heavy users hit a hard "all caught up"
# wall once they've impressioned the fresh candidate pool; user_seen_markets is
# empty in prod, so the wall is the DiscoverInteraction impression suppression at
# seen_suppression_hours). Recycling re-shows a previously-seen card ONLY if it
# went stale enough to read as new again (FEED_RECYCLE_AFTER_HOURS) AND is still
# worth it (live/contested or moved materially in 24h). Recycled cards carry a
# score penalty so fresh un-seen cards always outrank them — recycling therefore
# only surfaces when the fresh pool can't fill the page (an implicit serving
# floor). Fresh users (no impressions) are unaffected. All tunable via env. ---
FEED_RECYCLE_ENABLED = os.getenv("FEED_RECYCLE_ENABLED", "true").lower() == "true"
FEED_RECYCLE_AFTER_HOURS = float(os.getenv("FEED_RECYCLE_AFTER_HOURS", "12"))
FEED_RECYCLE_MATERIALITY = float(os.getenv("FEED_RECYCLE_MATERIALITY", "0.08"))
FEED_RECYCLE_PENALTY = float(os.getenv("FEED_RECYCLE_PENALTY", "25"))
# An outcome probability in this band counts the market as still "live"/contested.
_FEED_RECYCLE_LIVE_LO = 0.12
_FEED_RECYCLE_LIVE_HI = 0.88

# #1090: below this many scored futures, run a relaxed-window broaden pass so a
# thin off-season/Open-week slate doesn't drain to "all caught up" in a dozen
# cards. Tuned to the observed ~60-68 post-filter collapse during summer breaks.
_THIN_FUTURES_POOL_FLOOR = 100


def _merge_broadened_futures(
    primary: list[dict], broadened: list[dict]
) -> tuple[list[dict], list[dict]]:
    """#1090's merge: the strict pool, then the broadened cards it lacks.

    Returns ``(merged, added)`` where ``added`` is the broadened cards that
    survived into ``merged``.

    #4170 — THE MERGE FOLDS SAME-QUESTION TWINS ACROSS THE TWO POOLS. Each pool
    is folded on its own inside ``_dedupe_and_cap`` (#6400), and "lacks" used to
    mean only "a different market id". A stale venue row that only the relaxed
    window admits is a different id from its fresh twin on the other venue, so
    it came straight back. Production 2026-09-24 00:30Z, ``/categories/economics``
    at 390px: Kalshi 108231 "Will OpenAI or Anthropic IPO first?" (strict
    blocker ``stale_no_movement``, 4.6 days) printed Anthropic 91% as card 1,
    Polymarket 115417 "Will Anthropic or OpenAI IPO first?" (strict-eligible)
    printed Anthropic 95% as card 5 — one question, two numbers.

    The strict card survives a pair: ``primary`` goes first and the fold keeps
    the earlier card. That is #1090's own contract — the relaxed pass only fills
    a thin page, and existing cards keep their place — and it keeps the row that
    is still moving over the one the strict window refused as stale.

    #9877 — THE MERGE ALSO HONOURS THE FAMILY AND STORY CAPS ACROSS THE POOLS.
    Each pool was capped on its own, so a story capped at 1 could reach the page
    once from each. Production 2026-10-01 03:20Z, ``/api/feed`` slots 8 and 9:
    Kalshi 109952 "Brazil Presidential election winner?" (strict blocker
    ``stale_no_movement``) beside Polymarket 59934255 "Brazil Presidential
    Election First Round Winner" (strict-eligible), both
    ``story:brazil_presidential_election``. A broadened card is now admitted only
    into the room the strict cards left, with the same caps ``_dedupe_and_cap``
    applies; the strict card keeps the slot for the reason above.
    """
    seen_ids = {(it.get("data") or {}).get("id") for it in primary}
    added = [it for it in broadened if (it.get("data") or {}).get("id") not in seen_ids]
    added = diversify_quality_families(
        added,
        exact_family_cap=1,
        story_family_cap=5,
        already_kept=primary,
    )
    if not added:
        return primary, []
    merged = fold_same_question_cards(list(primary) + added)
    added_ids = {id(it) for it in added}
    return merged, [it for it in merged if id(it) in added_ids]


def _broaden_relaxed_config(
    config: dict[str, float | bool] | None,
) -> dict[str, float | bool]:
    """#1090's relaxed staleness windows, derived from the strict config.

    Lifted out of the route body by LAT-P105 so the fused pass and the legacy
    two-pass path cannot derive it differently — a divergence here would show up
    as a feed difference and nowhere else.

    The relaxed thresholds are never TIGHTER than the strict ones, for every
    input: at ``s <= 7`` the floor gives ``7 >= s``, and above it ``3s > s`` (and
    likewise ``14``/``2s``). That is what makes strict-eligible imply
    relaxed-eligible, which is in turn what lets one gated loop produce both
    pools. It is an executed test, not a comment.
    """
    relaxed = dict(config or {})
    relaxed["stale_no_movement_days"] = max(
        float(relaxed.get("stale_no_movement_days", 2)) * 3, 7
    )
    relaxed["no_resolution_stale_days"] = max(
        float(relaxed.get("no_resolution_stale_days", 5)) * 2, 14
    )
    return relaxed


def _fused_broaden_enabled() -> bool:
    """Whether ONE scoring pass produces both futures pools (LAT-P105, #1459).

    Default ON. ``FEED_FUSED_BROADEN_PASS=0`` restores the legacy two-pass path,
    which stays in the tree and is the thing the identity test compares against —
    so the rollback for this change is a config set, not a deploy. Read per call
    rather than at import for the same reason.
    """
    raw = os.environ.get("FEED_FUSED_BROADEN_PASS")
    if raw is None:
        return True
    return raw.strip().lower() not in {"0", "false", "no", "off"}


def _futures_recycle_eligible(market, ctx, now) -> bool:
    """Whether a previously-seen futures market may be recycled into an exhausted
    feed.

    True only if it was last seen at least FEED_RECYCLE_AFTER_HOURS ago (so it
    reads as new again — a soft recycle, not infinite repetition) AND is still
    worth re-showing: a contested/live outcome OR a material 24h move. Returns
    False when recycling is disabled. Missing last-seen timestamps (e.g. from the
    user_seen_markets supplement) skip only the age guard.
    """
    if not FEED_RECYCLE_ENABLED:
        return False
    last_seen = ctx.recent_seen_futures_at.get(market.id)
    if last_seen is not None:
        age_hours = (now - last_seen).total_seconds() / 3600.0
        if age_hours < FEED_RECYCLE_AFTER_HOURS:
            return False
    moved = False
    competitive = False
    for o in market.outcomes:
        ch = o.probability_change_24h
        if ch is not None and abs(float(ch)) >= FEED_RECYCLE_MATERIALITY:
            moved = True
        p = o.current_probability
        if p is not None and _FEED_RECYCLE_LIVE_LO <= float(p) <= _FEED_RECYCLE_LIVE_HI:
            competitive = True
        if moved and competitive:
            break
    return moved or competitive


_DISCOVER_ACTIONS = {
    "impression",
    "detail_click",
    "open",
    "dismiss",
    "like",
    "like_undo",
    "unlike",
    "share",
    "group_expand",
    "challenge_start",
    "challenge_complete",
    "context_expand",
    "context_collapse",
}
#: The actions that mean "I do not want this card". Both clients send `unlike`
#: for the dismissal swipe — web's `"dismiss"` string is only the swipe-overlay
#: LABEL (`DiscoverCard.tsx:159`), and its tracked action is `unlike`
#: (`DiscoverCard.tsx:104`); native has no heart button at all, so every
#: `.unlike` there is a swipe-away or a context-menu "not interested"
#: (`DiscoverView.swift:617…:1573`). `dismiss` is therefore a name no client has
#: ever written — it stays in the set because `discover_interactions` is
#: append-only and historical rows may carry it.
#:
#: Named once because three sites branch on it (hard suppression, category
#: affinity, category negative counts) and a set that drifts between them shows
#: up as "swiping does nothing" and nowhere else.
_DISCOVER_NEGATIVE_ACTIONS: frozenset[str] = frozenset({"dismiss", "unlike"})


#: Every category a sports card can write, in the canonical key space: the LLM
#: sports categories a futures card writes, plus every sport-key root an event
#: card writes (`aussierules` is in the second and not the first). The category
#: rollup carries no `item_type`, so a root missing here would still teach a
#: whole-sport penalty from event swipes.
_SPORTS_FEEDBACK_CATEGORIES: frozenset[str] = frozenset(
    _SPORTS_CATEGORIES
) | frozenset(
    canonical_discover_category(key.split("_")[0]) for key in SPORT_LEAGUE_MAP
)


def _is_sports_feedback(category: str | None, item_type: str | None = None) -> bool:
    """Whether a Discover interaction was on a sports card. #9645.

    A negative swipe on a sports card is EXACT: it hides that card and its
    story, and teaches nothing broader. Swiping away Yankees v Orioles says "not
    this game", not "less baseball", "less matchups", "less Boston" or "less of
    either team" — a two-team card cannot say which side the reader dislikes, and
    the reader who swiped five unrelated MLB games away while opening every Red
    Sox game was being taught the opposite of what they did. Positive sports
    signals are untouched.

    An `event` row is always a game. Otherwise the canonical category decides,
    so an event card's sport-key root (`americanfootball`) and a futures card's
    LLM category (`football`) agree.
    """
    if (item_type or "").strip().lower() == "event":
        return True
    return canonical_discover_category(category) in _SPORTS_FEEDBACK_CATEGORIES


def _is_sports_negative(
    category: str | None, action: str | None, item_type: str | None = None
) -> bool:
    """A negative swipe on a sports card — exact/story scoped only. #9645."""
    return action in _DISCOVER_NEGATIVE_ACTIONS and _is_sports_feedback(
        category, item_type
    )


# `concept` and `bundle` were missing, and the miss was silent in the worst way:
# `_normalize_discover_value` coerces an unrecognized type to its DEFAULT, which
# here is `"futures"`. So every swipe on a UFC/F1/cycling concept card was stored
# as a futures dismissal carrying a concept KEY in `item_id` — a row that no
# suppression path can ever match. Measured on production 2026-09-13: ten native
# swipes in 21 seconds, nine of them the same `event:f1:spanish-grand-prix-winner`
# card, because it came back every time.
_DISCOVER_ITEM_TYPES = {"event", "futures", "grid", "tournament", "concept", "bundle"}
_DISCOVER_SURFACES = {"web", "native", "unknown"}
# Queue 310 — canonical market shapes, mirroring app/utils/market_shape.py and
# frontend/lib/marketShape.ts. Validated on ingest for the same reason actions
# and surfaces are: discover_interactions is append-only, so an unvalidated
# passthrough turns one client typo into permanent cardinality in the rollup.
_DISCOVER_MARKET_TYPES = {
    "claim",
    "quantity",
    "duel",
    "field",
    "container_member",
    "unshaped",
}


class DiscoverInteractionIn(BaseModel):
    action: str = Field(..., max_length=30)
    item_type: str = Field(..., max_length=20)
    item_id: str = Field(..., max_length=100)
    category: str | None = Field(None, max_length=80)
    item_name: str | None = Field(None, max_length=300)
    score: int | None = None
    rank: int | None = None
    surface: str = Field("unknown", max_length=20)
    source: str | None = Field(None, max_length=50)
    market_type: str | None = Field(None, max_length=20)
    # #12095: the feed response's `edition` and `ranker_version` the card came
    # from. No length limit on purpose — an oversize value is clipped at the
    # write, never a 422 that would drop the whole batch.
    slate_id: str | None = None
    ranker_version: str | None = None


class DiscoverInteractionBatch(BaseModel):
    interactions: list[DiscoverInteractionIn] = Field(..., min_length=1, max_length=50)
    # Provenance of this batch (who produced it) — header X-Discover-Provenance
    # is preferred, but gold_session labeling surfaces may set it here.
    # Untagged → unknown (never user).
    provenance: Optional[str] = None


def _normalize_discover_value(
    value: str | None, allowed: set[str], fallback: str
) -> str:
    normalized = (value or fallback).strip().lower()
    return normalized if normalized in allowed else fallback


def _session_id_from_request(request: Request) -> str | None:
    return request.cookies.get("session_id") or request.headers.get("x-session-id")


async def _read_feed_cache_pair(redis, key: str):
    """Read both feed cache tiers in one network round trip."""
    from app.utils import request_cache as _rc

    result = await _rc.bounded_redis_call(lambda: redis.mget([key, f"{key}:stale"]))
    if result.is_failure:
        return result, result
    values = result.value if result.is_ok else None
    if not isinstance(values, (list, tuple)) or len(values) != 2:
        return _rc.RedisResult(_rc.MISS), _rc.RedisResult(_rc.MISS)
    return tuple(
        _rc.RedisResult(_rc.OK if value is not None else _rc.MISS, value)
        for value in values
    )


async def _read_shared_feed_cache(shared_redis, shared_key: str):
    """Fresh-then-stale read of the principal-INDEPENDENT feed cache entry.

    LAT-P089 (Q407 Item 1). Callers must have already established that the
    principal contributes NOTHING to the build (see the use site); this function
    only performs the read.

    Returns ``(raw_body, status)`` — status is ``"shared_hit"`` or
    ``"shared_stale_hit"`` — or ``(None, None)``. It never raises: the caller
    was about to pay a multi-second cold build anyway, so every failure mode
    here degrades to that build rather than to an error. A cache that can 500
    the endpoint it was added to speed up is a net loss at any hit rate.
    """
    from app.utils import request_cache as _rc

    try:
        fresh, stale = await _read_feed_cache_pair(shared_redis, shared_key)
        if fresh.is_ok and fresh.value is not None:
            return fresh.value, "shared_hit"
        if stale.is_ok and stale.value is not None:
            return stale.value, "shared_stale_hit"
    except Exception:
        logger.debug("shared (inert-principal) feed cache read failed", exc_info=True)
    return None, None


def _record_feed_timing(
    timings: list[dict[str, float | str]],
    started_at: float,
    previous_at: float,
    stage: str,
) -> float:
    """Record a stage timing relative to request start for admin diagnostics."""
    current_at = time.perf_counter()
    timings.append(
        {
            "stage": stage,
            "ms": round((current_at - previous_at) * 1000, 2),
            "elapsed_ms": round((current_at - started_at) * 1000, 2),
        }
    )
    return current_at


def _set_feed_timing_header(response: Response, started_at: float) -> None:
    response.headers["X-Feed-Elapsed-Ms"] = str(
        round((time.perf_counter() - started_at) * 1000, 2)
    )


def _set_feed_cache_status(response: Response, status: str) -> None:
    response.headers["X-Feed-Cache"] = status


# --- Item 1 (Queue 273 / #1475): production-safe stage observability ---------
# Ordinary slow /api/feed requests — not just the admin `debug=true` path, which
# is unusable on a cold build because it exceeds the 30s router cutoff — must be
# able to self-report which stage consumed the budget, the candidate/returned
# card-type coverage, and the cache/singleflight outcome. The export is strictly
# identity-free: fixed stage-name strings + integers + a coarse cache status. It
# never carries market text, user/session identity, auth state beyond a coarse
# signed-in/anonymous signal, or user-supplied query parameters. It is
# non-blocking (a header build + at most one sampled log line) and adds no Redis
# dependency to the request path.
FEED_STAGE_ALWAYS_LOG_MS = 2000.0


def _feed_stage_sample_rate() -> float:
    """Fraction of ordinary requests that emit a structured stage log line.

    Slow requests (>= FEED_STAGE_ALWAYS_LOG_MS) always log regardless, so a real
    cold/degraded miss is never sampled away. Set FEED_STAGE_SAMPLE_RATE=0 to
    turn sampled logging off entirely (headers still emit)."""
    try:
        rate = float(os.environ.get("FEED_STAGE_SAMPLE_RATE", "0.02"))
    except (TypeError, ValueError):
        return 0.02
    return max(0.0, min(1.0, rate))


def _summarize_feed_stages(
    timings: list[dict[str, float | str]] | None,
) -> dict[str, float]:
    """Collapse the raw per-stage timing list into an identity-free {stage: ms}
    map. Futures sub-stages (``futures.pool_*``) are preserved because they
    localize the exact candidate-pool contributor."""
    out: dict[str, float] = {}
    for rec in timings or []:
        stage = str(rec.get("stage", ""))
        if not stage:
            continue
        ms = rec.get("ms", 0.0)
        out[stage] = ms if isinstance(ms, (int, float)) else 0.0
    return out


_ALLOWED_GOLF_PROVENANCE = frozenset({"fresh", "last_good", "inline", "unavailable"})


def _emit_feed_stage_observability(
    response: Response,
    *,
    timings: list[dict[str, float | str]] | None,
    cache_status: str,
    singleflight: str,
    counts: dict[str, int],
    started_at: float,
    golf_provenance: str | None = None,
    shared_reuse: list[str] | None = None,
    shared_tiers: list[str] | None = None,
) -> None:
    """Attach identity-free stage headers and emit a sampled structured log line.

    Best-effort: any failure here must never affect the response."""
    try:
        total_ms = round((time.perf_counter() - started_at) * 1000, 2)
        stages = _summarize_feed_stages(timings)
        top = sorted(
            stages.items(),
            key=lambda kv: kv[1] if isinstance(kv[1], (int, float)) else 0.0,
            reverse=True,
        )[:8]
        response.headers["X-Feed-Stages"] = ",".join(f"{s}={ms}" for s, ms in top)[:900]
        response.headers["X-Feed-Counts"] = ",".join(
            f"{k}={int(v)}" for k, v in sorted(counts.items())
        )[:400]
        # One explicit, machine-readable count scope on every path so a debugger
        # never has to guess whether type_*/returned are page- or full-scoped
        # (Queue 277 / #1475). Counts are page-scoped everywhere → fixed "page".
        response.headers["X-Feed-Count-Scope"] = "page"
        response.headers["X-Feed-Singleflight"] = singleflight or "none"
        # Queue 281 (#1475): one bounded, allowlisted golf-base provenance value so
        # Ops can positively verify the shared publisher (fresh vs last_good vs
        # inline vs unavailable) — never a raw source string, key, ID, or identity.
        # Only emitted when golf was consulted this request AND the value is in the
        # allowlist, so a free-form / identity-bearing value can never leak.
        if golf_provenance in _ALLOWED_GOLF_PROVENANCE:
            response.headers["X-Feed-Golf-Provenance"] = golf_provenance
        # #2143: which principal-INDEPENDENT artifacts this request REUSED rather
        # than rebuilt. Re-filtered against the allowlist here as well as at the
        # source, because this is the byte that leaves the process: a share is
        # only worth having if it can be confirmed still working in production,
        # and a diagnostic header is only safe if its vocabulary is closed.
        if shared_reuse or shared_tiers:
            from app.utils.principal_independent_cache import (
                SHARED_ARTIFACT_NAMES,
                SHARED_TIER_NAMES,
            )

            names = [n for n in (shared_reuse or ()) if n in SHARED_ARTIFACT_NAMES]
            if names:
                response.headers["X-Feed-Shared"] = ",".join(sorted(set(names)))[:200]
            # LAT-P103: a second closed vocabulary, `local` / `cross_worker`.
            # Filtered here as well as at the source for the same reason the
            # names are: this is the byte that leaves the process.
            tiers = [t for t in (shared_tiers or ()) if t in SHARED_TIER_NAMES]
            if tiers:
                response.headers["X-Feed-Shared-Tier"] = ",".join(sorted(set(tiers)))
        if total_ms >= FEED_STAGE_ALWAYS_LOG_MS or (
            random.random() < _feed_stage_sample_rate()
        ):
            logger.info(
                "feed_stage_observability total_ms=%s cache=%s singleflight=%s "
                "counts=%s stages=%s",
                total_ms,
                cache_status,
                singleflight or "none",
                counts,
                stages,
            )
    except Exception:
        # Observability must never break the feed.
        pass


def _coerce_count_int(value: Any) -> int:
    """Best-effort int coercion for a diagnostic count; never raises."""
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _feed_obs_counts(
    items: Any,
    *,
    total: Any,
    returned: Any,
) -> dict[str, int]:
    """Build the identity-free, PAGE-scoped per-card-type coverage counter.

    ``items`` is the returned page (``paginated`` on a built response; the
    payload's already-paginated ``items`` on a cached/last-good/coalesced one),
    so ``type_*`` is page-scoped on EVERY path and ``sum(type_*) == returned``
    is comparable leader-vs-hit by contract; ``total`` carries the full count.

    Queue 277 (#1475): this is deliberately INERT — it never raises on a
    malformed or old cached payload (``items=[None]``, a non-list ``items``, a
    null ``total``). An observability helper must not be able to throw out of
    the argument position and divert a cache-hit response into a cold build (the
    C69 observer effect). Every emitted value is a plain ``int`` so the header
    formatter downstream cannot throw either."""
    counts: dict[str, int] = {}
    try:
        seq = items if isinstance(items, list) else []
        by_type: Counter = Counter()
        for it in seq:
            try:
                ctype = it.get("type") if isinstance(it, dict) else None
            except Exception:
                ctype = None
            by_type[str(ctype or "unknown")] += 1
        for ctype, n in by_type.items():
            counts[f"type_{ctype}"] = int(n)
    except Exception:  # pragma: no cover - belt-and-suspenders; loop is guarded
        counts = {}
    counts["total"] = _coerce_count_int(total)
    counts["returned"] = _coerce_count_int(returned)
    return counts


def _finalize_feed_response(
    response: Response,
    *,
    cache_status: str | None,
    singleflight: str,
    timings: list[dict[str, float | str]] | None,
    started_at: float,
    counts: dict[str, int],
    golf_provenance: str | None = None,
    shared_reuse: list[str] | None = None,
    shared_tiers: list[str] | None = None,
) -> None:
    """Single truthful finalizer for EVERY successful /api/feed return path.

    Queue 275 (#1475): before this, only the leader-built response emitted the
    stage/counts/singleflight observability headers, so a cache hit, stale hit,
    Redis-error last-good, coalesced waiter, or waiter last-good returned WITHOUT
    them — the very fast paths a field debugger most needs to distinguish. This
    centralizes finalization so all of them report cache + singleflight truth.

    - ``cache_status`` is written to X-Feed-Cache when non-None; passing None
      leaves the header exactly as the caller left it (byte-for-byte preserved
      for the requires-auth empty return, which never set it).
    - ``singleflight`` is a fixed string (``leader``/``coalesced``/
      ``waiter_last_good``/``none``); an early return is NEVER labelled leader.
    - ``timings`` carries only this request's real stage records (cache-path
      timings on a served-from-cache return — never a fabricated build).
    """
    if cache_status is not None:
        _set_feed_cache_status(response, cache_status)
    _set_feed_timing_header(response, started_at)
    _emit_feed_stage_observability(
        response,
        timings=timings,
        cache_status=cache_status or "n/a",
        singleflight=singleflight,
        counts=counts,
        started_at=started_at,
        golf_provenance=golf_provenance,
        shared_reuse=shared_reuse,
        shared_tiers=shared_tiers,
    )


from app.routes.admin_utils import _check_admin_secret  # noqa

def _discover_runtime_config_defaults() -> dict[str, float | bool]:
    return {
        "interaction_suppression_enabled": os.getenv(
            "DISCOVER_INTERACTION_SUPPRESSION", "true"
        ).lower()
        != "false",
        "seen_suppression_hours": float(
            os.getenv("DISCOVER_SEEN_SUPPRESSION_HOURS", "48")
        ),
        "dismiss_suppression_days": float(
            os.getenv("DISCOVER_DISMISS_SUPPRESSION_DAYS", "14")
        ),
        "stale_no_movement_days": float(
            os.getenv("DISCOVER_STALE_NO_MOVEMENT_DAYS", "2")
        ),
        "no_resolution_stale_days": float(
            os.getenv("DISCOVER_NO_RESOLUTION_STALE_DAYS", "5")
        ),
    }


async def _load_discover_runtime_config() -> dict[str, float | bool]:
    config = _discover_runtime_config_defaults()
    try:
        # Queue 271 (#1459/#1197): this runs on EVERY /api/feed request BEFORE the
        # response-cache lookup. Use the process-shared client + a hard-bounded op
        # so a Redis stall here can never block the request before a cached payload
        # can be served, and never leak a per-request pool. Failure => env defaults.
        from app.utils.request_cache import bounded_redis_call, get_shared_async_redis

        redis = await get_shared_async_redis()
        res = await bounded_redis_call(
            lambda: redis.hgetall("bainluck:discover_runtime_config")
        )
        if not res.is_ok:
            return config
        raw = res.value or {}
        decoded = {
            (k.decode() if isinstance(k, bytes) else k): (
                v.decode() if isinstance(v, bytes) else v
            )
            for k, v in raw.items()
        }
        if "interaction_suppression_enabled" in decoded:
            config["interaction_suppression_enabled"] = (
                decoded["interaction_suppression_enabled"].lower() == "true"
            )
        for key in (
            "seen_suppression_hours",
            "dismiss_suppression_days",
            "stale_no_movement_days",
            "no_resolution_stale_days",
        ):
            if key in decoded:
                config[key] = float(decoded[key])
    except Exception:
        pass
    return config


@router.post("/interactions")
async def record_discover_interactions(
    request: Request,
    body: DiscoverInteractionBatch,
    user: Optional[User] = Depends(get_optional_user),
    db: AsyncSession = Depends(get_db_rw),
):
    """Record web/native Discover engagement events for ranking diagnostics.

    Provenance (pre-training gate): every row stamps *who* produced it —
    user | warmer | sentinel | gold_session | admin | unknown. Callers that
    explicitly set provenance (sentinel/warmer/gold_session/admin) are
    trusted at source; untagged writes default to unknown, never user
    (silent-default lesson: absence must not impersonate the valuable class).
    User taste is therefore only `provenance = 'user'`, and training must
    filter to that slice. Historical rows predating the column are NULL →
    treated as unknown and re-estimated by a separate dry-run heuristic
    (89% / 23.6% fingerprints), never by an unattended rewrite.
    """
    user_id = user.id if user else None
    session_id = _session_id_from_request(request)
    discover_config = await _load_discover_runtime_config()
    # Provenance at source — trust the writer, not the log.
    # The header is the explicit stamp for play/warmer/sentinel/gold_session/
    # admin; absence OR an unrecognised value → unknown. Never default to user.
    #
    # The allowlist lives in `app/utils/discover_provenance.py` and is asserted
    # equal to the enum the migration creates. It was inlined here as a literal
    # set, and that is how it came to accept `play` while the database enum
    # could not store it: the ORM took a value PostgreSQL would reject, and the
    # route specimen "passed" because the test double does not enforce enums.
    raw_prov = request.headers.get(PROVENANCE_HEADER)
    # Also accept the batch-level provenance field when callers send it there
    # (gold_session labeling surfaces use this).
    if not (raw_prov or "").strip():
        raw_prov = getattr(body, "provenance", None)  # type: ignore[attr-defined]
    provenance = normalize_provenance(raw_prov)

    # #12095: slate fields are stored only while the harness switch is on;
    # off, the row (and its INSERT) is exactly as before.
    store_slate_fields = ranking_snapshots_enabled()
    rows = []
    for event in body.interactions:
        action = _normalize_discover_value(
            event.action, _DISCOVER_ACTIONS, "impression"
        )
        item_type = _normalize_discover_value(
            event.item_type, _DISCOVER_ITEM_TYPES, "futures"
        )
        surface = _normalize_discover_value(
            event.surface, _DISCOVER_SURFACES, "unknown"
        )
        category = (event.category or "other").strip().lower()[:80] or "other"
        # Queue 310. Absent stays NULL ("not recorded" — e.g. a native client
        # that predates the field); present-but-unrecognized normalizes to
        # "unshaped". Collapsing absent to "unshaped" would make old and
        # unclassifiable rows indistinguishable in the rollup.
        market_type = (
            _normalize_discover_value(
                event.market_type, _DISCOVER_MARKET_TYPES, "unshaped"
            )
            if event.market_type is not None
            else None
        )
        rows.append(
            DiscoverInteraction(
                user_id=user_id,
                session_id=session_id,
                surface=surface,
                action=action,
                item_type=item_type,
                item_id=str(event.item_id)[:100],
                category=category,
                item_name=event.item_name[:300] if event.item_name else None,
                score=event.score,
                rank=event.rank,
                source=event.source[:50] if event.source else None,
                market_type=market_type,
                provenance=provenance,
                **(
                    {
                        "slate_id": clip_event_field(event.slate_id, SLATE_ID_MAX),
                        "ranker_version": clip_event_field(
                            event.ranker_version, RANKER_VERSION_MAX
                        ),
                    }
                    if store_slate_fields
                    else {}
                ),
            )
        )

    maybe_add = db.add_all(rows)
    if inspect.isawaitable(maybe_add):
        await maybe_add
    await db.commit()
    return {"status": "ok", "recorded": len(rows)}


_TRACE_STOPWORDS = {
    "will",
    "what",
    "when",
    "which",
    "with",
    "from",
    "that",
    "this",
    "before",
    "after",
    "market",
    "winner",
    "yes",
    "no",
    "the",
    "and",
    "win",
    "wins",
    "won",
}
_DEDUP_NAME_STOPWORDS = _TRACE_STOPWORDS | {
    "who",
    "does",
    "have",
    "than",
    "then",
    "into",
    "onto",
    "over",
    "under",
    "above",
    "below",
    "between",
    "next",
    "last",
    "end",
    "start",
    "season",
    "year",
    "month",
    "week",
    "day",
    "date",
    "2024",
    "2025",
    "2026",
    "2027",
    "2028",
    "2029",
    "2030",
}

#: The `?sport=` / `llm_sport_category` values that name the golf tier.
#:
#: Q472 (CERT-542): lifted out of `_score_golf_tournaments`'s inline literal so
#: the route-level skip and the scorer's own refusal read ONE vocabulary. A gate
#: and the guard behind it holding two copies of one list is exactly how
#: `cycling` fell out of the concept allowlist one tier down (UX-P177), and the
#: two must agree here or the tier is either run-and-discarded or, as CERT-542
#: found, run-and-appended. `all` is the wildcard the `?sport=` contract has
#: always carried; `golf` is a live `llm_sport_category` value (79 open markets,
#: measured on production 2026-08-31).
GOLF_TIER_SPORTS: frozenset[str] = frozenset({"golf", "all"})

DISCOVER_SPORTS_CATEGORIES = (
    "basketball",
    "football",
    "baseball",
    "hockey",
    "soccer",
    "golf",
    "mma",
    "boxing",
    "tennis",
    "cricket",
    "motorsports",
    "esports",
    "rugby",
    "lacrosse",
)

# Categories that may appear on the /sports page surfaces. esports lives in
# Discover/Browse (it stays in DISCOVER_SPORTS_CATEGORIES) but is NOT a sport,
# so it is scoped out of /sports (#958). motorsports (F1/NASCAR) stays a sport.
# Keep DISCOVER_SPORTS_CATEGORIES untouched so Discover/Browse are unaffected.
SPORTS_PAGE_CATEGORIES = tuple(
    c for c in DISCOVER_SPORTS_CATEGORIES if c != "esports"
)

# Editorial recall patterns — canonical list lives in
# app.utils.editorial_patterns. Polling tasks precompute
# `is_editorial_recall` at ingest time; feed queries the column.

_DISCOVER_SPORTS_EDITORIAL_RECALL_PATTERNS = (
    "%fifa world cup%",
    "%world cup%",
    "%champions league%",
    "%super bowl%",
    "%nba finals%",
    "%stanley cup%",
    "%world series%",
    # Grand Slam tennis
    "%wimbledon%",
    "%french open%",
    "%us open%",
    "%australian open%",
    "%roland garros%",
    "%grand slam%",
    # UFC/MMA major events
    "%ufc%",
    "%title fight%",
    "%title bout%",
)


def _discover_editorial_recall_filter():
    """SQL filter for high-texture Discover candidates that can be low volume.

    Uses the precomputed `is_editorial_recall` column set at polling time,
    replacing the old 44-ILIKE scan.
    """
    return FuturesMarket.is_editorial_recall.is_(True)


def _discover_sports_editorial_recall_filter():
    """SQL filter for sports futures that are broad enough for Discover."""
    return or_(
        *(
            FuturesMarket.name.ilike(pattern)
            for pattern in _DISCOVER_SPORTS_EDITORIAL_RECALL_PATTERNS
        )
    )


async def _external_curator_recall_market_ids(
    db: AsyncSession,
    base_filters: list,
    *,
    row_limit: int = 80,
    market_limit: int = 80,
    now: datetime | None = None,
) -> list[int]:
    """Find feed-eligible markets matching RECENT accepted external-curator rows.

    This seeds the candidate pool, and membership in the returned id set ALSO
    grants ``_EXTERNAL_CURATOR_RECALL_SCORE_BONUS`` (+25) on the ranking score
    (see ``_apply_external_curator_recall_score`` and the ``rank_score`` bump in
    the scoring loop). It is therefore a recall AND rank lane — the older
    docstring here claimed "social rows do not directly boost rank", which was
    not true of the code and is corrected rather than re-copied (UX-P028).

    Rows are bounded by ``external_curator_freshness.RECALL_MAX_AGE_DAYS``. Left
    unbounded, a producer that dies leaves the lane boosting today's landing page
    from a corpus that stopped aging months ago, with nothing surfacing that it is
    stale — exactly what the UX-P027 census found in production. A stale, empty or
    unknown corpus fails CLOSED: no rows, hence no recall and no bonus.
    """
    now = now or datetime.now(timezone.utc)
    curator_result = await db.execute(
        select(ExternalCuratorGroundTruthItem.name)
        .where(
            ExternalCuratorGroundTruthItem.review_status.in_(
                ("accepted", "approved", "reviewed")
            ),
            ExternalCuratorGroundTruthItem.imported_at.is_not(None),
            ExternalCuratorGroundTruthItem.imported_at >= _curator_recall_cutoff(now),
        )
        .order_by(ExternalCuratorGroundTruthItem.imported_at.desc())
        .limit(row_limit)
    )
    names = [str(name or "").strip() for name in curator_result.scalars().all()]
    clauses = []
    for name in names:
        if not name:
            continue
        tokens = _trace_search_tokens(name)
        clauses.append(FuturesMarket.name.ilike(f"%{name[:120]}%"))
        if tokens:
            clauses.append(
                and_(*[FuturesMarket.name.ilike(f"%{token}%") for token in tokens[:3]])
            )
    if not clauses:
        return []

    market_result = await db.execute(
        select(FuturesMarket.id)
        .where(*base_filters, or_(*clauses))
        .order_by(
            FuturesMarket.market_tier.asc().nulls_last(),
            FuturesMarket.volume_24h.desc().nulls_last(),
            FuturesMarket.updated_at.desc().nulls_last(),
        )
        .limit(market_limit)
    )
    return list(market_result.scalars().all())


# Sport keys allowed in My Stuff feed (Tier 1 + Tier 2 from SPORT_POLLING_TIERS).
# Excludes Tier 3 sports (NCAA hockey, esports, minor soccer leagues, etc.) that
# cause false positives — e.g., a Red Sox follower seeing "Boston College" hockey
# or "Boston Breach" esports. Bug reports BR42/BR43.
MY_STUFF_ALLOWED_SPORT_KEYS = {
    # Tier 1 — core US sports
    "basketball_nba",
    "basketball_ncaab",
    "icehockey_nhl",
    "baseball_mlb",
    "americanfootball_nfl",
    # Tier 2 — secondary
    "basketball_wnba",
    "americanfootball_ncaaf",
    "soccer_epl",
    "soccer_usa_mls",
    "soccer_uefa_champs_league",
    "mma_mixed_martial_arts",
}

#: #6690 — WHICH sports the candidate pass looks a day and a half ahead for.
#:
#: This is the canonical Tier 1/2 authority, `tier_12_sport_keys()`, and NOT
#: `MY_STUFF_ALLOWED_SPORT_KEYS` above.  The first presentation of this ship used
#: that set and the review caught it: the twelve Europa League fixtures named in
#: the issue — the reader's own example of a missing slate — are Tier 2 by the
#: canonical table and absent from the My Stuff list, so they stayed behind the
#: 12-hour shutter the fix exists to lift.  Bundesliga, La Liga, Serie A, Ligue 1,
#: Libertadores, the World Cup, the golf majors and the Grand Slams were all
#: omitted the same way.
#:
#: The two lists answer two different questions and must not be conflated.
#: `MY_STUFF_ALLOWED_SPORT_KEYS` answers "which sports may a FOLLOW match", where
#: a false positive shows a Red Sox follower a Boston College hockey game
#: (BR42/BR43) — so it is deliberately narrow and stays exactly as it is.  This
#: one answers "which games count as major", where the cost of being narrow is
#: the defect above.
#:
#: The long-tail exclusion the scoping exists for is unchanged, because the
#: canonical table never contained the tail.  Measured on production 2026-09-17
#: 05:45Z, scheduled rows inside 36 hours: 353 total, 17 admitted by the My Stuff
#: set, 33 by this one (+12 Europa League, +2 Libertadores, +2 La Liga) against a
#: quota of 150.  The 320 rows left out are `tennis_other` (130), `soccer_other`
#: (47), the bare `tennis_atp`/`tennis_wta` keys (58), `baseball_other`, Liiga,
#: Allsvenskan — the ITF/challenger mass the `min_score` gate discards anyway.
MARQUEE_UPCOMING_SPORT_KEYS = tier_12_sport_keys()

#: #6690 — how far forward the candidate pass looks for a *scheduled* game in
#: one of those sports.  Every other sport keeps the 12-hour window.
#:
#: Measured 2026-09-16 04:15Z, which is why this number is 36 and not 24: the
#: nearest marquee kickoff was 12.3h out and Thursday night's NFL game 20.0h
#: out, so a 24h window would have carried that evening and missed the next
#: one.  36h clears a full next-day slate from any hour a reader opens the app.
MARQUEE_UPCOMING_WINDOW_HOURS = 36

# LLM sport categories corresponding to MY_STUFF_ALLOWED_SPORT_KEYS.
# Used for futures filtering where sport_key isn't directly available.
MY_STUFF_ALLOWED_CATEGORIES = {
    "basketball",
    "football",
    "baseball",
    "hockey",
    "soccer",
    "mma",
}

_SPORTS_POSTSEASON_CATEGORIES = ("basketball", "football", "baseball", "hockey")

_SPORTS_POSTSEASON_SQL_FILTER = and_(
    FuturesMarket.llm_sport_category.in_(_SPORTS_POSTSEASON_CATEGORIES),
    or_(
        FuturesMarket.name.like("%NBA Finals%"),
        FuturesMarket.name.like("%WNBA Finals%"),
        FuturesMarket.name.like("%Stanley Cup%"),
        FuturesMarket.name.like("%World Series%"),
        FuturesMarket.name.like("%Super Bowl%"),
    ),
    or_(
        FuturesMarket.name.ilike("%advance%"),
        FuturesMarket.name.ilike("%reach%"),
        FuturesMarket.name.ilike("%make%"),
        FuturesMarket.name.ilike("%win%"),
        FuturesMarket.name.ilike("%winner%"),
    ),
)


def _pool_disjoint_from_category(
    pool_name: str, category_filter: Optional[str]
) -> bool:
    """True when ``category_filter`` contradicts a candidate pool's own category predicate.

    Every candidate pool already applies ``llm_sport_category == category_filter``
    when ``category_filter`` is set, plus its own sports vs non-sports predicate:
    - ``sports`` / ``sports_editorial_recall`` require ``llm_sport_category IN DISCOVER_SPORTS_CATEGORIES``
    - ``sports_postseason`` requires ``llm_sport_category IN _SPORTS_POSTSEASON_CATEGORIES``
    - ``nonsports_*`` require ``llm_sport_category NOT IN DISCOVER_SPORTS_CATEGORIES OR IS NULL``

    Skipping provably-empty pools at execution time avoids 3–6 guaranteed-zero
    DB round trips on every ``/api/feed?category=<slug>`` browse miss while
    leaving ``_discover_candidate_pool_specs`` and the returned ID union identical.
    """
    if not category_filter:
        return False
    if pool_name in ("sports", "sports_editorial_recall"):
        return category_filter not in DISCOVER_SPORTS_CATEGORIES
    if pool_name == "sports_postseason":
        return category_filter not in _SPORTS_POSTSEASON_CATEGORIES
    if pool_name.startswith("nonsports_"):
        return category_filter in DISCOVER_SPORTS_CATEGORIES
    return False


def _trace_search_tokens(name: str) -> list[str]:
    tokens = [
        t.lower()
        for t in re.findall(r"[A-Za-z][A-Za-z0-9']{2,}", name)
        if t.lower() not in _TRACE_STOPWORDS
    ]
    deduped: list[str] = []
    for token in tokens:
        if token not in deduped:
            deduped.append(token)
    return deduped[:4]


def _futures_market_id(item: dict) -> int | None:
    if item.get("type") != "futures":
        return None
    data = item.get("data") or {}
    return data.get("id")


def _rank_futures_market(items: list[dict], market_id: int) -> int | None:
    for idx, item in enumerate(items, start=1):
        if _futures_market_id(item) == market_id:
            return idx
    return None


# Substrings of a headline that make a major-league game exceptional enough to
# escape the Discover demotion. An event card's headline is exactly
# `get_highlight_label(...)` (see the event item build below), so a keyword that
# no label can contain is a dead arm — this tuple used to carry five of them
# ("elimination", "buzzer", "walk-off", "historic", "comeback"), and the
# predicate did not read the tuple at all, hard-coding the four deadest instead.
# `test_feed_discover_event_demotion_reachability.py` parses the labels out of
# `get_highlight_label` and fails on any keyword that cannot match one. Keep
# them tier-gated at the call site (gotcha #24). #4504.
_DISCOVER_EVENT_EXCEPTION_KEYWORDS = (
    "upset",  # "Recent upset", "Upset brewing", "Possible upset"
    "playoff",  # "Playoff game"
    "championship",  # "Championship game"
)


def _discover_event_ei_score(item: dict) -> float:
    data = item.get("data") or {}
    ei = data.get("ei") or data.get("pulse")
    if isinstance(ei, dict):
        raw_score = ei.get("score", 0)
    else:
        raw_score = ei or 0
    try:
        return float(raw_score)
    except (TypeError, ValueError):
        return 0.0


def _discover_event_is_settled(item: dict) -> bool:
    status = ((item.get("data") or {}).get("status") or "").lower()
    return status in ("completed", "closed")


def _discover_event_excitement_score(item: dict) -> float:
    """How exciting this event is, read from whichever signal its status has.

    #4504. EI is written by ``build_event_feed_data`` **only** for
    ``completed``/``closed`` events, and ``_filter_discover_event_noise`` drops
    exactly those. So an exception keyed on EI alone can only ever fire on an
    event that is about to be deleted: measured against the live 15:00 PT feed,
    ``_is_discover_event_demotion_exception`` returned True for 10 of 10
    completed events and **0 of 35** that survive the noise filter. Discover
    page one served zero game cards as a result — not a thinned slate, an empty
    one, which is the standing "game events are never capped into an empty tab"
    rule (#1091) recurring on page one.

    For a live or scheduled game the excitement reading that DOES exist is the
    item's own pre-demotion feed score, which ``compute_event_base_score``
    builds starting from the highlight score (closeness, upset, lead changes,
    momentum). Reading it here is not circular: the demotion's question is
    "is this game exceptional?", and that is the number that answers it. The
    caller runs this BEFORE writing the cap, so the value is pre-demotion.

    Deliberately the DISPLAY ``score``, not ``_rank_score``. ``_rank_score`` is
    the de-saturated ordering score and is uncapped — it runs past 120 — so a
    fixed ``85`` would mean something looser there and would drift as the
    de-saturation constants move. ``score`` is bounded 0-98 and is the number
    the blast radius was measured against: at ``>= 85`` it admitted 6 of 35 live
    survivors, all tier:1/2, and 0 non-major at any bar down to 75.

    #1927 (Brief24A) — THE ADMISSION NUMBER, NOT THE RANK. Every consumer of
    this reading decides ELIGIBILITY: the demotion exception, the noise
    filter's two ``not exception`` arms and the imminent-marquee selection.
    ``score`` on a signed-in reader's item is ``base * multiplier`` with every
    rank-only negative term inside it — the sport Nah, the eight-swipe category
    floor, the feature dislike, the semantic resemblance penalty — so a 97-point
    live game arrived here as 38 for a Nah reader and 19 for an eight-swipe
    reader, was judged "not exceptional", capped to 35, and, when its teams
    carried no media, DELETED where the identical anonymous candidate was kept.
    That is the "equivalent exclusion through a downstream admission/quality
    floor fed the same negative signal" Alex's ruling forbids.

    So an unsettled game reads ``_admission_score`` when the scorer stamped one:
    ``_discover_admission_score(base, p_result)`` = ``base *
    admission_multiplier``, the SAME number the event gate compares to its floor
    (CERT-2676), with the rank-only negatives held out and every positive term
    — follow, local, alma mater, loved sport, pin — still in. Deliberately NOT
    ``base_score``: that would also delete today's boost-driven exceptions for a
    loved sport (a routine game a reader loves clearing 80 on the boost alone),
    and the brief names that as the thing not to do. ``admission_multiplier``
    is ``>= multiplier`` by construction, so this reading is monotone: nothing
    that was exceptional stops being exceptional; what changes is that a
    negative rank term can no longer make an eligible card ineligible. The
    display ``score`` still carries the full penalty and still RANKS. "If it's
    wild" (``sport_suppress``) is inside ``admission_multiplier`` on purpose
    and keeps its higher bar here exactly as at the gate.

    Fallback to ``score`` when the key is absent — a fixture built by hand, a
    page base published before this ship, the admin side-by-side's copied
    pools — which is exactly the pre-Brief24A behaviour for those callers. The
    key is underscore-private and scrubbed with the other internal keys before
    the payload is published.
    """
    if _discover_event_is_settled(item):
        return _discover_event_ei_score(item)
    admission = item.get("_admission_score")
    if admission is not None:
        try:
            return float(admission)
        except (TypeError, ValueError):
            pass
    try:
        return float(item.get("score", 0) or 0)
    except (TypeError, ValueError):
        return 0.0


def _discover_event_has_major_league_context(item: dict) -> bool:
    data = item.get("data") or {}
    sport_key = data.get("sport") or data.get("sport_key")
    if sport_key and get_league_tier(sport_key) <= 2:
        return True
    event_tags = data.get("event_tags") or []
    return "tier:1" in event_tags or "tier:2" in event_tags


def _is_discover_event_demotion_exception(item: dict) -> bool:
    """Return whether a Discover-mode event should keep its original score.

    A live sports event earns a Discover slot only if:
    1. The game is genuinely wild (EI ≥ 85)
    2. It's a major league AND the game is exciting (EI ≥ 80)
    3. It's a playoff/championship/elimination game in a major league
    4. The headline signals something extraordinary (walk-off, buzzer beater)

    Routine live games — even in major leagues — belong on Sports, not Discover.
    A generic NBA regular season game at EI 70 should not outrank "Who will be
    the next James Bond?" for a general audience.

    #4504: the excitement reading comes from ``_discover_event_excitement_score``,
    which is EI for a settled game and the pre-demotion feed score for a live or
    scheduled one. Keyed on EI alone every arm below was unreachable for any
    event that survives the noise filter, so *every* game was capped and page one
    served none. The score-derived arms are tier-gated (gotcha #24) — the
    ungated ``>= 85`` arm stays EI-only, so this is strictly additive: nothing
    exceptional today stops being exceptional.
    """
    if item.get("type") != "event":
        return False

    excitement = _discover_event_excitement_score(item)
    settled = _discover_event_is_settled(item)
    has_major_league_context = _discover_event_has_major_league_context(item)

    if excitement >= 85 and (settled or has_major_league_context):
        return True
    if excitement >= 80 and has_major_league_context:
        return True

    # The keyword arm keeps its original ``>= 60`` floor — unreachable before
    # #4504, so restoring it costs nothing live and stops a listless major-league
    # "Playoff game" riding the word alone. The keywords are the module's own
    # tuple, which was defined and never read: its "upset"/"comeback" entries are
    # the ones gotcha #24 describes as tier-gated, and the four words the arm used
    # to hard-code ("elimination", "buzzer", "walk-off", "historic") are absent
    # from every label `get_highlight_label` can emit.
    #
    # T10-1 (#5439): READ THE PILL, NOT THE CAPTION. Both fields carried
    # `get_highlight_label(...)` verbatim until this ship, so this retarget is
    # behaviour-preserving today — but `headline` now takes the specific claim
    # sentence on a live card, and "Milwaukee Brewers leading after starting at
    # 38%" does not contain the word "upset" that "Upset brewing" did. Left
    # reading `headline`, a truth fix to the caption would have quietly demoted
    # every live underdog-lead card by 60-odd points, which is exactly the shape
    # notice 37 is about. `data.highlight.label` is written from the same call
    # (`feed_scoring.build_event_feed_data`) and is the BUCKET, which is what
    # this predicate has always been asking about.
    #
    # The `headline` fallback keeps every fixture and any caller that builds an
    # item without a `highlight` block working unchanged; a live card always has
    # a label (the ladder floors at "Live"), so the fallback cannot fire where
    # the two now differ.
    #
    # #10561 — and read the RANKING bucket where the item carries one. The pill
    # is now withheld from "Upset brewing" when the score behind it is expired
    # or unattributed; `_highlight_rank_label` is the same label without that
    # wording gate, so this predicate's input is byte-identical to before.
    _label = item.get("_highlight_rank_label") or (
        (item.get("data") or {}).get("highlight") or {}
    ).get("label")
    headline = (_label or item.get("headline") or "").lower()
    if (
        has_major_league_context
        and excitement >= 60
        and any(kw in headline for kw in _DISCOVER_EVENT_EXCEPTION_KEYWORDS)
    ):
        return True

    return False


class _AscendingTieBreak:
    """Wraps the canonical key so it breaks ties ASCENDING under ``reverse=True`` (#5101).

    Every call site sorts ``_rank_key`` with ``reverse=True``, which would flip a
    bare string into DESCENDING order. That direction is not wrong — any fixed
    order satisfies "canonical, never incidental" — but it is the maximally
    disruptive one: exact ties are usually consecutive ids from one candidate
    query, so descending REVERSES each tied run relative to what production
    serves today. Ascending leaves those runs in roughly the order they already
    have and confines the change to the ties that were genuinely unstable.

    That is not cosmetic. ``test_a_required_marquee_displaced_by_live_games_fails_the_edition``
    (#5099) pins three live games tied on both score and ``_sort_time`` and
    expects ``[700, 701, 702]``; a bare string key serves ``[702, 701, 700]``.
    The test is right — its subject is which games hold the lead — and reversing
    a tied run is a real, reader-visible reshuffle that this ship has no reason
    to cause.

    ``__gt__`` is implemented as well as ``__lt__`` on purpose:
    ``_dedupe_futures_by_canonical`` compares two ``_rank_key`` tuples with ``>``
    directly, and tuple comparison delegates to the element's own ``__gt__``
    once ``__eq__`` separates them. A wrapper with only ``__lt__`` sorts
    correctly and then raises ``TypeError`` in dedup.

    ``__le__`` and ``__ge__`` complete the ordering. They are not currently
    reached by any call site, but a half-ordered comparable is a trap for the
    next caller — CodeQL's "Incomplete ordering" rule flagged exactly this on
    the first push of this branch — and an inverted ``__lt__`` is precisely the
    case where someone would guess the missing operators wrong.
    """

    __slots__ = ("value",)

    def __init__(self, value: str) -> None:
        self.value = value

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, _AscendingTieBreak):
            return NotImplemented
        return self.value == other.value

    def __lt__(self, other: "_AscendingTieBreak") -> bool:
        return self.value > other.value

    def __gt__(self, other: "_AscendingTieBreak") -> bool:
        return self.value < other.value

    def __le__(self, other: "_AscendingTieBreak") -> bool:
        return self.value >= other.value

    def __ge__(self, other: "_AscendingTieBreak") -> bool:
        return self.value <= other.value

    def __hash__(self) -> int:
        return hash(self.value)

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"_AscendingTieBreak({self.value!r})"


def _canonical_item_key(item: dict) -> str:
    """A stable identity for a feed item, for use as a final sort tie-break (#5101).

    Not every card type carries ``data.id``. Measured against the served
    ``/api/feed?limit=250`` payload on 2026-09-11 (135 items): ``futures``,
    ``event`` and ``bundle`` all carry one (int for the first two, a
    ``theme:story:...`` string for bundles), while all 12 ``concept`` and both
    ``tournament`` items carry NONE and are identified by ``data.key`` (and, for
    tournaments, ``data.slug``). A key built on ``data.id`` alone therefore
    collapses every concept onto one value — the opposite of a tie-break — so the
    fallback chain is load-bearing, not defensive padding.

    With the chain in place the composite was **total (0 of 135 missing) and
    unique (0 collisions)** across all five types on that payload. The ``type:``
    prefix is what keeps an int id and a string key from ever colliding, and
    ``str()`` is what keeps the tuple comparable when a pool mixes int and str
    ids in the same request.

    The empty string is returned only when an item has no identity at all. That
    is a stable value, so it degrades to today's behaviour (incidental order
    among those items) rather than raising inside a sort.
    """
    data = item.get("data") or {}
    ident = data.get("id")
    if ident is None:
        ident = data.get("key")
    if ident is None:
        ident = data.get("slug")
    if ident is None:
        return ""
    return f"{item.get('type')}:{ident}"


def _rank_key(item: dict) -> tuple:
    """Sort key for feed ordering (#141/Item 1, #5101).

    Uses the de-saturated float `_rank_score` when present, falling back to the
    capped display `score` for item types that do not compute one. Recency
    (`_sort_time`) remains the tiebreaker, but now only breaks GENUINE ties
    rather than deciding the whole top page of 95-98-saturated cards.

    #5101 adds a THIRD component, and it is what makes the order a function of
    the items rather than of the query plan. Python's sort is stable, so two
    cards tied on both score and recency previously kept whatever order the
    candidate query happened to return them in — incidental DB order, free to
    change between two requests that scored identically. The canonical key is
    deterministic, so a tie now resolves the same way every time.

    It is wrapped in ``_AscendingTieBreak`` so that, under the ``reverse=True``
    every call site passes, a tie resolves in ASCENDING canonical order — see
    that class for why the direction is chosen rather than inherited.
    """
    return (
        item.get("_rank_score", item.get("score", 0)),
        item.get("_sort_time", 0),
        _AscendingTieBreak(_canonical_item_key(item)),
    )


# C185: `_pin_marquee_items` lived here. It is gone, not moved — it was one of
# TWO prefix-writing passes whose sequential composition was the defect, so
# leaving it importable would leave the footgun loaded (a future caller could
# pair it with the game pass again and reintroduce last-writer-wins). The
# marquee prefix it produced is now the first slice of
# `app.utils.tonights_games.compose_lead`, which is the only pass that writes
# the front of the deck. Its guard suite moved with it, to
# `tests/test_feed_marquee_pin.py` against `compose_lead`.


#: The window the composition stages reason about, independent of the requested
#: page size (#5101, finishing #4921).
#:
#: #4921 changed the composition stages from the raw ``limit`` to
#: ``min(20, limit)``, which fixed every size AT OR ABOVE 20 — a caller asking
#: for 40 and a caller asking for 250 now compose over the same 20. It did not
#: fix the sizes BELOW it: ``min(20, 7)`` is 7, so a caller asking for 7 still
#: composes over a 7-item window and can get a different ORDER than the first 7
#: of a 250-item request. The remaining defect is the same one #4921 named —
#: "rank is not supposed to be a function of page size" — just on the other side
#: of the ``min``.
#:
#: A CONSTANT is only safe because the candidate pools are constant-sized: every
#: pool query in this module caps with a literal (``EVENT_CANDIDATE_BUDGET``,
#: 200, 120, 100, 80, 1000) and not one of them derives its bound from ``limit``.
#: So composing over 20 for a ``limit=7`` request reasons about candidates that
#: were fetched anyway; it does not widen a query. The narrowing back to the
#: caller's page size happens where it always did, at the single
#: ``feed_items[offset : offset + limit]`` slice near the end of ``get_feed``.
DISCOVER_COMPOSITION_WINDOW = 20


#: How many just-finished marquee games Discover may carry at once (#4681).
#:
#: NOT ZERO, which is what the noise filter's unconditional ``completed`` drop
#: meant: the NFL season opener went final at 03:26Z on 2026-09-10 and was
#: absent from Discover entirely — 217 candidates reached the scorer and ONE
#: event survived to the page, a live MLS fixture. Standing notice 27 says the
#: finished marquee event of the night stays page-one material for hours.
#:
#: AND NOT UNBOUNDED, which is the failure on the other side. Measured on the
#: same feed read, admitting every recent tier-1 final would have offered ten
#: cards (see ``_recent_marquee_final_ids``) — Discover would become the
#: scoreboard the blanket rule was written to keep it from being. Two is "the
#: finished game(s) that mattered last night", which is what a reader opening
#: Discover in the morning is owed, and no more.
_DISCOVER_RECENT_FINAL_SLOTS = 2


def _discover_event_is_marquee(item: dict) -> bool:
    """Tier 1 — the marquee line, and deliberately tighter than tier<=2.

    ``_discover_event_has_major_league_context`` admits tier 2, and that is
    right for the demotion arms it serves. It is wrong here. Measured on
    ``GET /api/feed?mode=sports&limit=250`` at 2026-09-10 06:3xZ, a tier<=2
    finished arm offered ten cards of which NINE were MLS — the reader would
    have met a Major League Soccer results page where a reader was promised the
    night's marquee final, and several of those MLS rows outscored the NFL one.
    Standing notice 27 names the marquee classes and MLS is not among them.
    """
    data = item.get("data") or {}
    return "tier:1" in (data.get("event_tags") or [])


#: How many about-to-start marquee games Discover may carry at once (#4898).
#:
#: NOT UNBOUNDED, and the number that proves it is an NFL Sunday. Measured
#: 2026-09-11 01:55Z against production's own schedule, the six hours from
#: 2026-09-13 17:00Z hold TWELVE ``tier:1`` scheduled games — eight of them
#: kicking off in the same minute. An arm that admitted every imminent marquee
#: game would hand Discover a twelve-card NFL scoreboard on the one afternoon a
#: reader is most likely to open it, which is exactly what
#: ``_DISCOVER_RECENT_FINAL_SLOTS`` exists to prevent on the other arm.
#:
#: THREE, not two, because three is what the lead pass can actually seat:
#: ``compose_lead`` takes ``MAX_LEAD = 3``. Admitting more than the lead can hold
#: would put game cards on the page this ship has no way to surface; admitting
#: fewer would leave a lead slot empty that the arm could have filled.
_DISCOVER_IMMINENT_MARQUEE_SLOTS = 3

#: How long before kickoff a marquee game becomes Discover material (#4898).
#:
#: Six hours is the ask on the record ("marquee in the top 3 from T-6h"), and it
#: is deliberately WIDER than the lead pass's own ``SOON_WINDOW_HOURS = 4``. The
#: two windows answer different questions: this one decides whether the card
#: SURVIVES to the page at all, the lead one decides whether it LEADS. Between
#: T-6h and T-4h the card is present and findable at its own score; from T-4h
#: ``compose_lead`` seats it. Making this the NARROWER of the two would let the
#: lead pass ask for a card the noise filter had already deleted — which is the
#: precise shape of the defect this fixes, one window over.
_DISCOVER_IMMINENT_KICKOFF_HOURS = 6

#: The statuses ``tonights_games._is_eligible`` treats as "not started yet".
#:
#: Mirrored deliberately, empty string included. This arm decides what survives
#: and the lead pass decides what leads, so any status the lead pass would seat
#: and this arm would not is a card the lead pass can ask for after the filter
#: has deleted it.
_DISCOVER_IMMINENT_STATUSES = frozenset({"scheduled", "upcoming", "pre", ""})


def _imminent_marquee_kickoff_ids(
    feed_items: list[dict],
    now: datetime | None = None,
    *,
    lead_capacity: int | None = None,
) -> set[int]:
    """Event ids of the about-to-start marquee games Discover keeps this request.

    #4898 — the mirror of :func:`_recent_marquee_final_ids` on the other side of
    kickoff. D118 gave the finished marquee game a way back onto the page; the
    SCHEDULED one still had none, and the reason is structural, not a tuning miss.

    :func:`_is_discover_event_demotion_exception` reads excitement from
    :func:`_discover_event_excitement_score`, which for an unsettled game is its
    pre-demotion feed score — closeness, upset, lead changes, momentum. **A game
    that has not kicked off has none of those by construction**, so it clears no
    arm's floor, is capped to 35, and is then deleted by the noise filter's
    ``< 45`` check. Measured on production: San Francisco @ Los Angeles Rams,
    ``tier:1`` primetime, was absent from Discover at T-4h53m on 2026-09-10 and
    was back at rank 2 with score 98 seven minutes after kickoff, with no code
    change in between. The card was never unhealthy — the floors were asking a
    scheduled game a question only a live game can answer.

    So this arm does not try to score a pre-game card. It selects a bounded set
    up front and hands the ids to both passes that would otherwise delete them:
    the same one-set-two-consumers shape as the finals arm, for the same reason —
    a card that survives only one of the two is still not on the page.

    Conditions, each doing work no other one does:

    * **Not started, and marquee** — ``tier:1`` only, via
      :func:`_discover_event_is_marquee`. Tier 2 would re-open the flood that
      function's own docstring measured on the finished arm.
    * **Inside tip-off grace or ahead inside the window (#14086)** — allows
      ``now - SCHEDULED_TIPOFF_GRACE <= commence <= horizon`` so a marquee
      game still waiting up to 25 minutes for its first ``live`` reading stays
      protected on Discover instead of dropping to score 35 and getting pruned
      by the noise filter; further past tip-off is treated as lagging. ``tonights_games``
      shares the exact same ``SCHEDULED_TIPOFF_GRACE`` floor.
    * **Has team media** — the bar the live, suspended and lead arms all apply;
      a crest-less card is not a game a reader recognises. As on the finals arm
      this is NOT what bounds the population — the cap is.

    Ranked by the pre-demotion display score, the same reading
    :func:`_discover_event_excitement_score` takes for any unsettled game, so the
    three that get in are the three the scorer already rates highest; tie-broken
    by event id. **The tiebreak is load-bearing here in a way it is not on the
    finals arm**: eight of NFL Sunday's twelve marquee games kick off in the same
    minute, so without a total order the selected set would differ between two
    requests one second apart.
    """
    if now is None:
        now = datetime.now(timezone.utc)
    horizon = now + timedelta(hours=_DISCOVER_IMMINENT_KICKOFF_HOURS)
    floor = now - SCHEDULED_TIPOFF_GRACE

    eligible: list[tuple[float, int]] = []
    for item in feed_items:
        if item.get("type") != "event":
            continue
        data = item.get("data") or {}
        status = (data.get("status") or "").strip().lower()
        if status not in _DISCOVER_IMMINENT_STATUSES:
            continue
        if not _discover_event_is_marquee(item):
            continue
        if not (data.get("home_team_data") or data.get("away_team_data")):
            continue
        commence = _parse_feed_datetime(data.get("commence_time"))
        if commence is None or not (floor <= commence <= horizon):
            continue
        event_id = data.get("id")
        if event_id is None:
            continue
        eligible.append((_discover_event_excitement_score(item), int(event_id)))

    eligible.sort(key=lambda pair: (-pair[0], pair[1]))
    ranked = [event_id for _, event_id in eligible[:_DISCOVER_IMMINENT_MARQUEE_SLOTS]]

    # TWO QUESTIONS, ONE ORDERING (CERT-2591). Which games SURVIVE is capped at
    # `_DISCOVER_IMMINENT_MARQUEE_SLOTS`; which games the edition REQUIRES in the
    # lead is capped at what the lead can actually seat, and a pinned marquee
    # concept spends a lead slot ahead of every game (C185).
    #
    # Deliberately NOT the same cap. Shrinking ADMISSION to the pin-adjusted
    # capacity would delete the surplus game outright — #4898's arm is the only
    # reason a pre-kickoff card survives the noise filter at all — so on a night
    # with three pinned concepts the reader would lose tonight's game from
    # Discover entirely. That is the opposite of this ship. The surplus game
    # stays on the page just below the lead; what shrinks is only how many the
    # edition check is entitled to DEMAND.
    if lead_capacity is None:
        return set(ranked)
    return set(ranked[: max(0, lead_capacity)])


#: How many of the finished slots one league may hold (#5300).
#:
#: ONE, because the slot budget is two and the defect is a league owning both.
#: Measured on production rows at 2026-09-11 15:30Z, the three tier-1 finals
#: inside the window were Pirates @ White Sox (MLB, EI 82), Rockies @ Yankees
#: (MLB, EI 60) and 49ers @ Rams (NFL primetime, EI 54). Ranked by EI alone the
#: arm kept the two MLB games and dropped the NFL one, which is what #5100's own
#: after-LOOK photographed at 14:52Z (ranks 11 and 12 of 20, no NFL game) and
#: what the bus's day-1 ranking eval captured at 16:18Z as "2 dead cards of 20".
#:
#: EI measures HOW CLOSE a game was, not HOW MUCH IT MATTERED — the 49ers game
#: carries ``signal:blowout`` and so scores below a tight Pirates–White Sox — so
#: on any night one league plays a full slate its best two close finishes beat
#: the one game the country actually watched. A per-league slot is the same
#: shape ``cap_repeated_finished_rails`` and ``_DISCOVER_FIRST_PAGE_CATEGORY_CAPS``
#: already apply one layer out: no single rail, category or league owns the page.
#:
#: NOT a significance TABLE. ``timing:primetime`` looks like the signal and is
#: not one — ``event_taxonomy`` derives it from the clock alone (19:00–23:59
#: Eastern), so a 7:05pm ET baseball game earns it and a 1pm playoff game does
#: not. A rule resting on it would have passed today by luck (both MLB rows
#: started 18:05 and 18:40 ET, just under the boundary) and stopped working the
#: first night the Yankees played an hour later.
_DISCOVER_FINAL_LEAGUE_SLOTS = 1

#: The half-life, in hours, of a finished game's claim on a Discover slot (#5300).
#:
#: The ordering term Alex's "no fixed clock — a decay the eval can grade" asks
#: for. Retention is still the 14h cliff (D118 = B, and a CI-guarded mirror of
#: the frontend constant — this ship does not move it); what decays here is the
#: card's RANK against the other finals, so a fresher result outranks a staler
#: one of similar quality instead of the two being ordered by EI alone.
#:
#: TEN HOURS, chosen against the age spread a real morning actually has. The
#: finals inside the window on 2026-09-11 were 12.1h, 13.2h and 13.3h old — a
#: spread of 1.2h, over which this term is a factor of 1.09. That is the
#: intended strength: the decay BREAKS NEAR-TIES and discounts a card drifting
#: toward the retention edge, and it does not overrule a real difference in how
#: good the games were. Half of "last night" is not more "last night" than the
#: other half, and a 13h-old thriller should still beat an 8h-old dud.
#:
#: The other end is where it earns its keep: at the 14h edge a card retains ~38%
#: of its opening claim, so a stale final still holds a slot on a night with
#: nothing newer and gives it up as soon as something newer arrives.
#:
#: A SHORTER HALF-LIFE WAS MEASURED AND REJECTED. At six hours the term stops
#: being a tie-break and becomes the ranking: it reordered
#: ``test_marquee_final_stays_fourteen_hours_d118``'s six-final slate purely by
#: age, turning "last night's best games" into "last night's latest games".
#: That guard catching it is the guard working.
_DISCOVER_FINAL_EI_HALF_LIFE_HOURS = 10.0


def _discover_final_league_key(item: dict) -> str:
    """The bucket ``_DISCOVER_FINAL_LEAGUE_SLOTS`` counts a finished game against.

    The ``league:`` tag first and the ``sport:`` tag second, because the reader's
    "one league's slate" is a league before it is a sport, and a row can carry
    the sport without the league.

    AN UNTAGGED ROW GETS ITS OWN BUCKET, keyed on its event id, and that is the
    load-bearing case rather than a tidy default. Folding every untagged final
    into one shared ``""`` bucket would let the FIRST such row starve every
    other one — a missing tag would silently become a policy about games that
    have nothing to do with each other. A row we cannot classify is a row this
    cap must not act on, so it competes on rank alone.
    """
    data = item.get("data") or {}
    for tag in data.get("event_tags") or []:
        if isinstance(tag, str) and tag.startswith("league:") and tag[7:].strip():
            return tag
    for tag in data.get("event_tags") or []:
        if isinstance(tag, str) and tag.startswith("sport:") and tag[6:].strip():
            return tag
    return f"event:{data.get('id')}"


def _discover_final_freshness_weight(
    item: dict, now: datetime | None = None
) -> float:
    """How much of its opening claim a finished game still holds, in ``(0, 1]``.

    Ages off :func:`finished_event_age_anchor` — ``ended_at`` falling back to
    ``commence_time`` — which is the SAME anchor
    ``client_deletes_finished_card`` retires the card on. Two clocks here would
    let the arm rank a card by one age and drop it by another.

    An unreadable or missing stamp returns ``1.0`` rather than ``0.0``. The
    conservative direction is the one that leaves the ranker's existing answer
    alone: a row whose age cannot be read keeps its EI ordering exactly as it
    had it before this ship, instead of being silently sorted last by a parse
    failure. A future age (a clock skew, an ``ended_at`` in the future) is
    clamped to ``1.0`` for the same reason — it must not become a boost.
    """
    if now is None:
        now = datetime.now(timezone.utc)
    ended = _parse_feed_datetime(finished_event_age_anchor(item.get("data") or {}))
    if ended is None:
        return 1.0
    age_hours = (now - ended).total_seconds() / 3600.0
    if age_hours <= 0:
        return 1.0
    return float(0.5 ** (age_hours / _DISCOVER_FINAL_EI_HALF_LIFE_HOURS))


def _discover_final_rank_score(item: dict, now: datetime | None = None) -> float:
    """A finished game's claim on a slot: its excitement, decayed by its age."""
    return _discover_event_ei_score(item) * _discover_final_freshness_weight(item, now)


def _recent_marquee_final_ids(
    feed_items: list[dict], now: datetime | None = None
) -> set[int]:
    """Event ids of the finished marquee games Discover keeps this request.

    Computed ONCE and handed to both passes that would otherwise delete these
    cards — the demotion (which caps them to 35, below every futures card) and
    the noise filter (which drops them outright). Two consumers, one set: the
    alternative is two predicates that agree today, which is the drift this file
    keeps paying for.

    Three conditions, and each is doing work no other one does:

    * **Finished and marquee** — the arm exists for the marquee final, not for
      finished games as a class. See :func:`_discover_event_is_marquee`.
    * **Still inside the client's own freshness window** — reusing
      ``client_deletes_finished_card`` rather than inventing an age. #3836's
      lesson is that the browser deletes a completed card more than
      ``COMPLETED_EVENT_MAX_AGE_HOURS`` past its ``commence_time``, so a slot
      spent past that bound is a slot the reader never sees. Borrowing the
      mirror (CI-guarded against the frontend constant) means this arm cannot
      drift from what the client will actually render.

      The window asked for here is the MARQUEE one — fourteen hours, D118 = B,
      Alex, 2026-09-10 — and it is passed explicitly because of a genuine
      ordering problem, not for convenience: the flag the client reads to grant
      those fourteen hours records the outcome of THIS function, so this
      function cannot read it. :func:`_stamp_marquee_finals` writes it
      immediately afterwards, and the two numbers meet in
      ``finished_card_max_age_hours``. Eight hours is why the arm had never
      fired on a reader: the opener retired at 4:26am Pacific even after #4776
      moved the clock to the whistle.
    * **Has team media** — the same condition the live and suspended arms below
      apply, for the same reason: a crest-less card is not a game a reader
      recognises. NOT relied on to bound the population, though. Measured
      2026-09-10: all 15 completed MLB rows carry ``home_team_data = None``
      (Astros @ Phillies with no crest), so today this condition alone would
      hide a full MLB slate — an accident of a media gap, not a policy, and it
      would stop bounding anything the day that gap is fixed. The cap is what
      bounds the population; this only keeps an unrenderable card out.

    Ranked by EI — the excitement reading a settled game HAS (#4504 documents
    that EI is written for exactly these statuses and no other) — DECAYED by the
    game's age (:func:`_discover_final_rank_score`), and tie-broken by event id
    so a tie cannot reorder between two requests.

    Then filled ONE LEAGUE AT A TIME (#5300). Walking the ranked list and
    skipping a league already at ``_DISCOVER_FINAL_LEAGUE_SLOTS`` is what stops a
    full nightly slate taking both slots with its two closest finishes while the
    one game the country watched — a blowout, so a LOW EI — takes neither. The
    constant's own comment carries the production numbers.

    THE CAP NEVER COSTS A SLOT. A second pass re-offers the rows the league walk
    skipped, in the same ranked order, so a night whose only finals are three MLB
    games still fills both slots with the best two. The cap decides WHICH final
    wins a contested slot; it must not leave the morning emptier than it found it,
    which is #1091's standing lesson about caps that turn into filters.
    """
    eligible: list[tuple[float, int]] = []
    for item in feed_items:
        if item.get("type") != "event":
            continue
        data = item.get("data") or {}
        if (data.get("status") or "").strip().lower() not in FINISHED_STATUSES:
            continue
        if not _discover_event_is_marquee(item):
            continue
        if not (data.get("home_team_data") or data.get("away_team_data")):
            continue
        if client_deletes_finished_card(
            item, now=now, max_age_hours=CLIENT_MARQUEE_FINAL_MAX_AGE_HOURS
        ):
            continue
        event_id = data.get("id")
        if event_id is None:
            continue
        eligible.append((_discover_final_rank_score(item, now), int(event_id)))

    eligible.sort(key=lambda pair: (-pair[0], pair[1]))

    league_of = {
        int((item.get("data") or {}).get("id")): _discover_final_league_key(item)
        for item in feed_items
        if item.get("type") == "event"
        and (item.get("data") or {}).get("id") is not None
    }

    kept: list[int] = []
    per_league: dict[str, int] = {}
    deferred: list[int] = []
    for _, event_id in eligible:
        if len(kept) >= _DISCOVER_RECENT_FINAL_SLOTS:
            break
        league = league_of.get(event_id, f"event:{event_id}")
        if per_league.get(league, 0) >= _DISCOVER_FINAL_LEAGUE_SLOTS:
            deferred.append(event_id)
            continue
        kept.append(event_id)
        per_league[league] = per_league.get(league, 0) + 1

    for event_id in deferred:
        if len(kept) >= _DISCOVER_RECENT_FINAL_SLOTS:
            break
        kept.append(event_id)

    return set(kept)


def _item_is_in_kept_set(item: dict, kept_ids: set[int]) -> bool:
    """Is this feed item one of the event ids an arm chose to keep?

    One predicate, two callers (the finished arm and #4898's imminent-kickoff
    arm). Written once rather than twice because this file's own finals docstring
    names "two predicates that agree today" as the drift it keeps paying for.
    """
    if not kept_ids or item.get("type") != "event":
        return False
    return (item.get("data") or {}).get("id") in kept_ids


def _item_is_kept_final(item: dict, kept_final_ids: set[int]) -> bool:
    return _item_is_in_kept_set(item, kept_final_ids)


def _stamp_marquee_finals(feed_items: list[dict], kept_final_ids: set[int]) -> None:
    """Tell the client which finished cards it must keep for fourteen hours.

    D118. Selecting a marquee final and letting the browser delete it at eight
    hours is the same nothing as never selecting it — #3836 is that lesson in
    the other direction — so the decision has to travel in the payload. The
    client reads ``discover_marquee_final`` in ``finishedEventMaxAgeHours``.

    WRITTEN FOR EVERY FINISHED CARD, ``False`` INCLUDED. The alternative —
    stamping only the winners — leaves a stale ``True`` reachable the moment a
    ``data`` dict outlives its request, and this file already carries gotcha #6
    for exactly that class of mistake. Writing both values makes the flag a
    function of THIS request and nothing else, and keeps "not selected" (False)
    distinguishable from "no such stamp" (absent) on the client, where absent
    must read as the ordinary eight hours.

    Unfinished cards are left alone: they never reach the arm the flag feeds,
    and a scheduled game carrying a finished-card field is a payload lie a
    future reader would have to disprove.
    """
    for item in feed_items:
        if item.get("type") != "event":
            continue
        data = item.get("data")
        if not isinstance(data, dict):
            continue
        if (data.get("status") or "").strip().lower() not in FINISHED_STATUSES:
            continue
        data["discover_marquee_final"] = data.get("id") in kept_final_ids


def _demote_non_exceptional_discover_events(
    feed_items: list[dict],
    kept_final_ids: set[int] | None = None,
    kept_kickoff_ids: set[int] | None = None,
) -> None:
    kept = kept_final_ids or set()
    kept_kickoff = kept_kickoff_ids or set()
    for item in feed_items:
        if item.get("type") != "event":
            continue
        # #4898 — a selected imminent marquee game is exceptional BY SELECTION,
        # exactly as a kept final is. Skipping the cap here is not cosmetic: at
        # T-35m the specimen's pre-demotion score was 75, comfortably over the
        # noise filter's own 45 floor, and it was still deleted — because this
        # pass caps it to 35 FIRST and only then does 35 < 45 bite. In the last
        # hour before kickoff the demotion is the whole defect, and preserving
        # the score is the whole fix.
        if _item_is_in_kept_set(item, kept_kickoff):
            continue
        # #4681 — a kept marquee final is exceptional BY SELECTION, so it is not
        # re-judged here. It would fail: `_is_discover_event_demotion_exception`
        # reads EI, and the specimen (NFL opener, 13-10) carries EI 64 against a
        # bar of 85 — a defensive 13-10 season opener is not a wild game, it is a
        # big one, and this predicate measures the first. Capping it to 35 would
        # leave it below every futures card on the page, so surviving the noise
        # filter alone would have bought the card nothing.
        if _item_is_kept_final(item, kept):
            continue
        # #1927 (Brief24A) — the exception is an ELIGIBILITY question and reads
        # the admission number (`_discover_event_excitement_score`), so a
        # negative rank term cannot turn "exceptional" into "capped and, one
        # pass down, deleted". The cap itself still writes the RANK: a Nah
        # reader's exceptional game keeps its penalised `score`, which is how
        # the negative term stays observable in the ordering.
        if not _is_discover_event_demotion_exception(item):
            item["score"] = min(item["score"], 35)
            # Keep the ordering score in lockstep so demoted events actually fall
            # below high-scoring futures under the de-saturated sort. #141/Item 1.
            if "_rank_score" in item:
                item["_rank_score"] = min(item["_rank_score"], 35.0)


def _filter_discover_event_noise(
    feed_items: list[dict],
    kept_final_ids: set[int] | None = None,
    kept_kickoff_ids: set[int] | None = None,
) -> list[dict]:
    """Remove routine game cards from Discover mode after demotion.

    Discover is not the sports scoreboard. Completed games, obscure no-logo
    live games, and ordinary low-score events should stay on Sports/My Stuff,
    not take slots from prediction-market stories.

    #4681 — WITH ONE EXCEPTION, BECAUSE "NOT THE SCOREBOARD" IS NOT "NEVER A
    RESULT". The completed arm below was unconditional, so it could not tell
    last night's Super Bowl from a Tuesday Superettan fixture and answered both
    the same way. Measured 2026-09-10 06:26Z, three hours after the NFL season
    opener went final: 217 event candidates reached the scorer and ONE reached
    the page. The finished games Discover keeps are chosen up front by
    :func:`_recent_marquee_final_ids` and passed in.
    """
    kept = kept_final_ids or set()
    kept_kickoff = kept_kickoff_ids or set()
    filtered: list[dict] = []
    for item in feed_items:
        if item.get("type") != "event":
            filtered.append(item)
            continue

        data = item.get("data") or {}
        status = (data.get("status") or "").lower()
        if status in {"completed", "closed"}:
            if _item_is_kept_final(item, kept):
                filtered.append(item)
            continue

        has_team_media = bool(data.get("home_team_data") or data.get("away_team_data"))

        # #240 Item 2b / #1091: a LIVE game with real team media (logos/colors) is
        # never "noise" — it is exactly what the native Live Now tab shows and the
        # live badge counts. Demotion still ranks it below interesting futures
        # (score capped at 35), but it must survive so the live tab is honest and
        # never empties. Obscure no-media live games (e.g. minor-league fixtures)
        # still fall through to the score/media checks below and are removed.
        if status == "live" and has_team_media:
            filtered.append(item)
            continue

        # live/048 + CERT-786 — a suspended game with real team media survives
        # for the same reason a live one does, and it needs the arm MORE.
        #
        # Events are demoted to a score of 35 above, and the `< 45` check below
        # is what removes them; the live arm is the only thing that keeps a game
        # card on Discover at all. So a live match that goes into a rain delay
        # crossed from "kept by the live arm" to "dropped by the score check"
        # with no branch in between — the card vanished from the surface it was
        # already on, at the exact moment it had something true and unusual to
        # say. It is the same card, one honest badge different.
        #
        # `has_team_media` is doing real work here, not ceremony: the measured
        # suspended population is 89% esports fixtures with no linked teams and
        # therefore no media, and those keep falling through to the checks
        # below. This admits the match a reader was watching, not the mass.
        if status == EVENT_SUSPENDED and has_team_media:
            filtered.append(item)
            continue

        # #4898 — the second half of the imminent-marquee arm, and it is NOT
        # redundant with the demotion skip above. Preserving the score is enough
        # only while the natural score already clears 45: measured on the
        # specimen, 75 at T-35m (clears) but 40 at T-4h53m (does not). Without
        # this branch the ship would quietly shrink to "the last hour or so"
        # and would keep failing over the part of the window it was asked for.
        if _item_is_in_kept_set(item, kept_kickoff):
            filtered.append(item)
            continue

        # #1927 (Brief24A) — both `not exception` arms below are admission
        # decisions and the exception reads the admission number, so for the
        # same candidate they answer the neutral and the negative reader the
        # same way. The `< 45` reading of `score` stays: it is the demotion
        # cap's own consequence (a non-exceptional game is capped to 35 first),
        # not a second penalty path — an exceptional game never reaches it.
        # A genuinely non-exceptional no-media game still fails here for
        # EVERY reader; nothing below exempts "no media" as such.
        if item.get("score", 0) < 45 and not _is_discover_event_demotion_exception(
            item
        ):
            continue

        if not has_team_media and not _is_discover_event_demotion_exception(item):
            continue

        filtered.append(item)
    return filtered


async def enrich_event_team_data(db, feed_items: list[dict]) -> None:
    """Attach `home_team_data` / `away_team_data` to every event item, in place.

    Extracted alongside the display chain (#1923) because it is not cosmetic to
    that chain: `_filter_discover_event_noise` reads `home_team_data` /
    `away_team_data` as `has_team_media` and DROPS live games that have neither.
    A caller that assembles an events pool without this step does not get the
    same page with plainer cards — it gets a different, smaller population.

    `_build_team_lookup` is cached in-memory (5-min TTL, ~500 teams) — essentially free.
    """
    if not feed_items:
        return
    all_team_names = []
    for item in feed_items:
        if item["type"] == "event":
            d = item["data"]
            all_team_names.append(d["home_team"])
            all_team_names.append(d["away_team"])
    if not all_team_names:
        return
    team_lookup = await _build_team_lookup(db, all_team_names)
    for item in feed_items:
        if item["type"] == "event":
            d = item["data"]
            # `d["sport"]` is the sport key `_format_event` already put on the
            # item, so the card resolves a school's name against its OWN league
            # (#7262) rather than whichever of its four rows sorts last.
            item_sport_key = d.get("sport")
            home_team = _team_for_event(
                team_lookup,
                d["home_team"],
                item_sport_key,
                team_id=item.get("_home_team_id"),
            )
            away_team = _team_for_event(
                team_lookup,
                d["away_team"],
                item_sport_key,
                team_id=item.get("_away_team_id"),
            )
            if home_team:
                d["home_team_data"] = _format_team_data(home_team)
            if away_team:
                d["away_team_data"] = _format_team_data(away_team)


#: Statuses whose caption this pass never touches. The pregame label is already
#: exclusive to unsettled rows (`get_highlight_label` answers "Close game" while
#: a game is live), so this is belt and braces rather than the gate — but a
#: caption pass that could reach a final is one status rename away from printing
#: two season records over a finished scoreline.
_RECORD_CAPTION_EXCLUDED_STATUSES = frozenset({"live", "completed", "closed"})


def apply_pregame_record_caption(feed_items: list[dict]) -> None:
    """Replace the bar-as-prose pregame caption with the two teams' records (#6567).

    MUST RUN AFTER :func:`enrich_event_team_data` and it is called immediately
    after it: the records this reads are attached by that pass, and an earlier
    call is not a weaker version of this one — it is a no-op that looks like a
    shipped fix.

    In place, and only ever over a caption this module put there itself: the
    replacement fires when the card's own pill AND its caption are both the
    bucket label, so a card that has already earned a specific sentence (a
    rivalry tag, a line move, a live claim) is never overwritten.

    #8853 — and over NO caption at all. A game that is not yet "starting soon"
    gets no bucket from `get_highlight_label`, so it arrives with an empty
    `headline` and no pill; the same card family printed records at 45 minutes
    and a blank at 4 hours. That arm is narrower on purpose: status must be
    exactly `scheduled` (a postponed or unknown-state row keeps its blank), and
    because the demotion predicate falls back to `headline` on a label-less card,
    a caption carrying one of its keywords is refused, so this cannot move rank.

    Per item, because a feed pass that raises loses the whole page and this one
    reads two nested dicts written by a different pass (gotcha #42).
    """
    for item in feed_items:
        try:
            if item.get("type") != "event":
                continue
            data = item.get("data") or {}
            headline = item.get("headline")
            label = (data.get("highlight") or {}).get("label")
            uncaptioned = not headline and not label
            if uncaptioned:
                if data.get("status") != "scheduled":
                    continue
            elif (
                headline != PREGAME_CLOSE_MATCHUP_LABEL
                or label != PREGAME_CLOSE_MATCHUP_LABEL
            ):
                continue
            if (data.get("status") or "") in _RECORD_CAPTION_EXCLUDED_STATUSES:
                continue
            away = data.get("away_team_data") or {}
            home = data.get("home_team_data") or {}
            caption = pregame_records_caption(
                away_label=away.get("abbreviation"),
                away_record=away.get("record"),
                home_label=home.get("abbreviation"),
                home_record=home.get("record"),
            )
            if caption and uncaptioned:
                lowered = caption.lower()
                if any(kw in lowered for kw in _DISCOVER_EVENT_EXCEPTION_KEYWORDS):
                    continue
            if caption:
                item["headline"] = caption
        except Exception:  # pragma: no cover - a caption never costs a page
            logger.exception("Feed: pregame record caption failed for one item")


def apply_discover_display_chain(
    items: list[dict],
    *,
    limit: int,
    ctx: "PersonalizationContext",
    event_pct: float | None,
    include_events: bool = True,
    my_teams_only: bool = False,
    sports_mode: bool = False,
    cold_start: bool | None = None,
    reviewed_keys: set | None = None,
    timing_cb=None,
    now: datetime | None = None,
) -> tuple[list[dict], dict]:
    """Everything ``get_feed`` does to an already-scored pool BEFORE paginating.

    Extracted from ``get_feed``'s inline block for #1923. This is the *display
    chain*: the sort, the Discover event demotion and its re-sort, the noise
    filter, the category-mix balance, the literal interleave
    (``_ensure_feed_diversity``), the first-page quota re-pick, the editorial
    tail, the bundle assemblers and lead composition. It changes ORDER and
    MEMBERSHIP; it does not score.

    **Why this exists as a function.** The ratification instrument for the
    interestingness blend (``/api/admin/interestingness-side-by-side``) ranked
    with ``_score_futures`` and then stopped at the sort — i.e. it reported
    deltas over a list no user is served in that order. The fix is not for the
    admin route to reproduce these eleven steps; it is for both callers to run
    the same one. A ratification artifact that has drifted from the page is
    worse than no artifact, because it carries Alex's authority while describing
    a build Discover does not do (#257's shared-payload lesson, one layer up).

    There is already a third, drifted copy in this module:
    ``_discover_rank_phase_trace`` re-implements a SUBSET (no noise filter, no
    category-mix balance, no bundles, no lead composition, no concept spacing)
    because it needs a rank reading *between* phases, which a single call cannot
    give. It is left alone deliberately — it is a per-phase probe, not a build —
    but it is the standing evidence that this chain grows copies when it is not
    a function.

    **This mutates the item dicts it is given, and callers that reuse a pool
    must copy.** ``_demote_non_exceptional_discover_events`` writes ``score`` and
    ``_rank_score`` on event items in place. Within one request that is
    invisible. Across two weights sharing one scored events pool it is not: the
    second weight would inherit the first's demotions. The demotion happens to
    be idempotent (``min(score, 35)``), which makes this the worst kind of
    hazard — currently harmless, silently wrong the first time any stage in the
    chain stops being. The events pool is deep-copied per pass by the admin
    caller for exactly this reason; the input LIST is copied here so at least
    the caller's ordering survives.

    Args:
        items: scored feed items (events + tournaments + deduped futures).
        limit: the page size the caller will slice to. Since #5101 the
            composition stages take the fixed ``DISCOVER_COMPOSITION_WINDOW``
            instead of sizing their windows from this, so the ORDER this
            function produces no longer depends on it; it remains part of the
            signature because the pagination slice and the probe path read it.
        ctx: personalization context — read for ``is_authenticated`` and, when
            ``cold_start`` is not given, ``discover_category_affinities``.
        event_pct: the caller's event ratio. ``< 0.3`` is Discover mode, ``< 0.2``
            additionally suppresses artificial event promotion. ``None`` means
            neither gate fires.
        include_events: whether an events pool was built at all.
        my_teams_only: My Stuff mode shows everything matching and skips the
            diversity work entirely.
        sports_mode: the games-led ``/sports`` surface — the caller's own
            ``mode=sports`` query value, passed in rather than derived. There
            are three surfaces here, not two, and they are NOT complements:
            ``not discover_mode`` is also true for My Stuff, so a Sports-only
            pass gated on it silently reorders My Stuff as well (CERT-2190).
            Defaults to ``False``, so the admin ratification caller and the
            disposition probe — both Discover-shaped — are unaffected.
        cold_start: override the derived cold-start flag. ``None`` derives it.
        reviewed_keys: when not ``None``, drop items whose ranking key is in this
            set at the same point ``get_feed`` does. The set must be loaded by
            the caller — this function does no I/O.
        timing_cb: optional ``fn(stage_name)`` called after ``ranking``,
            ``reviewed_filter``, ``bundles``, ``lead_composition``,
            ``final_seating``, ``first_page_quality_floor``, ``finished_rail_cap``,
            ``client_deletion_swap`` and
            ``live_first_page`` so ``get_feed`` keeps its per-stage timings. The
            exact list and its ORDER are pinned by
            ``test_discover_display_chain_shared.py`` —
            ``test_timing_callback_fires_for_every_recorded_stage`` is what
            catches a new stage added here and nowhere else.
        now: the request clock, read by ``_recent_marquee_final_ids`` (#4681) to
            ask whether a finished card is still inside the window the web
            client will render it in, by ``_imminent_marquee_kickoff_ids``
            (#4898) on the other side of kickoff, and by ``compose_lead``
            (T4-A1, #5099) when it decides which games lead. ``None`` means "use
            the real clock", which is what production does; a test passes it so
            those passes have a fixed anchor instead of branching on the wall
            clock (gotcha #44). It is threaded to EVERY clock-reading pass in
            the chain — this list was wrong once, and the pass it omitted was
            silently no-opping for every fixed-clock caller.

    Returns:
        ``(items, meta)``. ``meta['reviewed_filtered_count']`` is ``None`` when
        no reviewed filtering was requested — not ``0``, which would be
        indistinguishable from "requested and matched nothing" (gotcha #53).
    """

    def _tick(stage: str) -> None:
        if timing_cb is not None:
            timing_cb(stage)

    # Copy the list, not the dicts. See the mutation note above: this protects
    # the caller's ordering, and nothing else.
    items = list(items)

    surface_profile = resolve_surface_profile(
        sports_mode=sports_mode,
        my_teams_only=my_teams_only,
    )

    # #4818 — before anything ranks, caps or bundles: a golf winner market that
    # a tournament card in this pool already blends is the same question twice.
    items = _drop_futures_blended_into_tournaments(items)

    # === RANK ===
    # Sort by surface-shared score descending, then by recency as tiebreaker.
    # Discover uses `_rank_key` unmodified so Stage 1 frozen weights cannot drift.
    if surface_profile.surface == "discover":
        items.sort(key=_rank_key, reverse=True)
    else:
        items.sort(
            key=lambda item: (
                score_candidate_for_surface(item, surface_profile, now=now)[0],
                item.get("_sort_time", 0),
                _AscendingTieBreak(_canonical_item_key(item)),
            ),
            reverse=True,
        )

    # === DIVERSITY GUARANTEE ===
    # Ensure the feed has a mix of events and futures.
    # Without this, futures can dominate (they get "resolving soon" + "multi source"
    # bonuses that events don't have).
    # For anonymous users, enforce a stronger event bias (events are the core product).
    # Skip diversity enforcement for my_teams_only — show everything matching.
    # When event_pct is low (Discover mode), demote ordinary events so
    # interesting futures can compete. A routine playoff game scores 100
    # from live+close+tier but isn't more interesting than "Will China
    # invade Taiwan?" for a Discover audience. Only truly exceptional
    # events (strong EI or top-tier exception keywords) keep their score.
    #
    # Bound OUTSIDE the branch: the lead pass below reads this set, and it runs
    # unconditionally. Leaving it to the branch would be an `UnboundLocalError`
    # on every non-Discover surface (gotcha #7), and defaulting it at the read
    # site would put the empty case in two places instead of one.
    kept_kickoff_ids: set[int] = set()
    required_marquee_ids: set[int] = set()
    # #5100 — and `kept_final_ids` joins them for exactly the same reason, now
    # that the seating pass below reads it after this branch has closed. It was
    # assigned only inside the branch while its only readers were inside too.
    kept_final_ids: set[int] = set()
    if event_pct is not None and event_pct < 0.3:
        # #4681 — chosen BEFORE either pass and handed to both. The demotion
        # would cap these to 35 and the noise filter would delete them, and a
        # card that survives only one of the two is still not on the page.
        kept_final_ids = _recent_marquee_final_ids(items, now)
        # #4898 — the same shape on the other side of kickoff, and chosen here
        # for the same reason: both passes below would delete these cards, and
        # surviving one of the two is not being on the page.
        kept_kickoff_ids = _imminent_marquee_kickoff_ids(items, now)
        # The subset the edition is entitled to DEMAND in the lead, which is not
        # the same as the set that survives (CERT-2591). A pinned marquee concept
        # sits ahead of every game in `compose_lead`'s order, so it spends a lead
        # slot; demanding three games behind one pin is demanding a fourth slot.
        #
        # A prefix of `kept_kickoff_ids` by construction — same call, same
        # ordering — so the check can never require a game the passes below are
        # about to delete.
        required_marquee_ids = _imminent_marquee_kickoff_ids(
            items,
            now,
            lead_capacity=MAX_LEAD - sum(1 for it in items if it.get(MARQUEE_PIN_KEY)),
        )
        # D118 — and handed to a THIRD consumer, the browser.
        if game_reason_enabled():
            # Ruling 301: A (Nov 20, 2026, carrying out 190: C): single game
            # cards leave Discover unless one of their teams is followed by
            # the reader or an enabled stated-stake reason matches. Ends the
            # Sep 10 guaranteed first-page seat for finished games.
            items = apply_game_reasons(
                items,
                followed_team_ids=followed_team_ids_from_ctx(ctx),
            )
            _surviving = {
                (it.get("data") or {}).get("id") for it in items if it.get("type") == "event"
            }
            kept_final_ids = set()
            kept_kickoff_ids &= _surviving
            required_marquee_ids &= _surviving
            _stamp_marquee_finals(items, kept_final_ids)
        else:
            _stamp_marquee_finals(items, kept_final_ids)
            _demote_non_exceptional_discover_events(items, kept_final_ids, kept_kickoff_ids)
            items = _filter_discover_event_noise(items, kept_final_ids, kept_kickoff_ids)
        # Re-sort after demotion so demoted events fall below high-scoring futures
        items.sort(key=_rank_key, reverse=True)
        items = balance_discover_event_category_mix(items)

    # #2620 — after the last pass that deletes event cards, so a one-fight
    # concept only yields to an event card that is still going to be served.
    items = _drop_single_fight_concepts_shown_as_events(items)

    if not my_teams_only:
        if event_pct is not None and event_pct < 0.2:
            pass  # Discover mode: let scores decide, no artificial event promotion
        else:
            _epct = 0.6 if not ctx.is_authenticated else 0.4
            # #4921, then #5101 — the READER'S page, not the caller's page size.
            # This stage was the last one in the chain still sized from the raw
            # `limit`. Because `_ensure_feed_diversity` scales BOTH its event
            # quota and the span it rebuilds by interleaving from this number, a
            # caller asking for 250 got a different ORDER than a caller asking
            # for 40 — measured on production, limit=40 and limit=250 agreed on
            # 2 of 40 ranks (max move +87) with 0 cards carrying a different
            # score. Rank is not supposed to be a function of page size.
            #
            # #4921 spelled that as `min(20, limit)`, which made every size at or
            # above 20 agree and left every size below it still sized from the
            # caller. `DISCOVER_COMPOSITION_WINDOW` is that same rule carried to
            # the small pages: see the constant for why a fixed window costs no
            # extra query.
            items = _ensure_feed_diversity(
                items, DISCOVER_COMPOSITION_WINDOW, event_pct=_epct
            )

    # The Discover-mode gate is spelled once here. In `get_feed` the identical
    # three-clause expression appeared three times (first-page, bundles, lead)
    # and had to stay in sync by hand.
    discover_mode = not my_teams_only and (
        (event_pct is not None and event_pct < 0.3) or not include_events
    )

    if discover_mode:
        _is_cold_start = (
            (not ctx.discover_category_affinities) if cold_start is None else cold_start
        )
        items = diversify_discover_first_page(
            items,
            first_page_size=DISCOVER_COMPOSITION_WINDOW,
            cold_start=_is_cold_start,
        )
        items = backfill_discover_editorial_tail(
            items,
            window_size=min(50, len(items)),
            preserve_top=min(20, len(items)),
        )
    _tick("ranking")

    reviewed_filtered_count = None
    if reviewed_keys is not None:
        items, reviewed_filtered_count = _filter_reviewed_feed_items(
            items, reviewed_keys
        )
    _tick("reviewed_filter")

    if discover_mode:
        items = assemble_discover_comparison_bundles(items)
        items = assemble_deadline_family_bundles(items, now=now)
        items = assemble_geopolitics_theme_bundles(items)
        items = assemble_awards_theme_bundles(items)
        # #948 (slice 6): fold the biggest guarded 24h movers into one
        # "Today's biggest swings" bundle (Discover-mode only; in-feed fold).
        items = assemble_swings_theme_bundles(items)
    _tick("bundles")

    # === LEAD COMPOSITION: marquees, then tonight's games (C185) ===
    # ONE pass, deliberately. This was two — `_pin_marquee_items` (Queue #223
    # Item 2) followed by `lead_with_tonights_games` (Alex ruling
    # 2026-08-08(d)(1)) — and because BOTH write a prefix they composed as
    # last-writer-wins: the game pass hoisted a live/imminent game above the
    # marquee the pin had just placed. The Open / World Cup final lost the
    # top slot to a routine game, which is the precise failure class the
    # marquee pin exists to prevent.
    #
    # The comment that used to sit here asserted the opposite — that running
    # second let the marquee "keep the very top" — and that is why the defect
    # survived review. Reordering the two passes would not have fixed it; it
    # would only have swapped which one lost. Two prefix-writers cannot be
    # sequenced into the intended result, so the composition is single and
    # the ordering authority is C185's eight-case corpus
    # (tests/evals/fixtures/discover_lead_order_contract.json).
    #
    # PROMOTE, DO NOT UN-DEMOTE. The demotion above stays exactly as it is:
    # it is load-bearing for the rest of Discover, and #1091 is the standing
    # lesson that changing a feed cap is how the Sports tab got emptied. This
    # remains a pure stable reorder — no score touched, nothing dropped, the
    # list returned unchanged on any error (gotcha #42/#43).
    #
    # The marquee prefix is UNGATED (as it always was); only the tonight's-
    # games prefix is Discover-mode-only, so Sports mode never invokes it.
    #
    # `now` IS PASSED, and it was not before (T4-A1, #5099). This call took the
    # wall clock while `_imminent_marquee_kickoff_ids` above took the request's
    # `now`, so one selection decision was made against two clocks. In
    # production the two agree — `get_feed` derives `now` from the wall clock —
    # so this fixes nothing a reader can see today. What it fixes is every
    # caller that passes an explicit clock: the admin ratification instrument
    # and any fixed-clock test built a page whose lead pass had silently
    # no-opped, because the fixtures' kickoff times were computed from the fixed
    # clock and read against the real one. That is the drift this whole function
    # exists to prevent, and it made the T-6h/T-1h/live acceptance evidence
    # #5099 asks for impossible to write truthfully.
    items = compose_lead(
        items,
        now,
        include_tonights_games=discover_mode,
        protected_event_ids=kept_kickoff_ids,
    )
    _tick("lead_composition")

    # === A REQUIRED MARQUEE THAT DID NOT MAKE THE LEAD IS LOUD (T4-A1, #5099) ===
    #
    # "A missing required marquee is an explicit FAILED edition check, not
    # filler." The admission arm named the games required for this request; a
    # required game that is not in the lead means the page is not the page the
    # ship promises, and that must not read the same as a night with no marquee
    # game at all (gotcha #53 — an empty result and a failed one differ).
    #
    # COUNTS EXACTLY `required - seated`, and the first version did not
    # (CERT-2591). It asked whether ANY required id was seated, so one pinned
    # card plus three required fixtures reported a clean `shortfall=0` with a
    # required fixture sitting fourth. A partial miss is a miss: an all-or-
    # nothing check is green on precisely the crowded nights the edition matters
    # most, and the guard that would have caught it did not exist because the
    # test used enough pins to displace EVERY game.
    #
    # The count is taken from ACTUAL seating rather than from the capacity the
    # arm assumed, so it stays exact even when the pin count moved between
    # admission and composition.
    #
    # It REPORTS; it does not re-order. The lead is capped at MAX_LEAD and the
    # pinned prefix outranks games by C185's contract, so a marquee can be
    # squeezed out legitimately. Forcing it in here would be a second
    # composition authority — the exact thing this ship exists to remove.
    marquee_lead_shortfall = 0
    if required_marquee_ids:
        seated = {
            (it.get("data") or {}).get("id")
            for it in items[:MAX_LEAD]
            if it.get("type") == "event"
        }
        missing = required_marquee_ids - seated
        if missing:
            marquee_lead_shortfall = len(missing)
            logger.warning(
                "Discover lead composition: %d of %d required marquee game(s) "
                "did not reach the top %d — missing %s, lead holds %s",
                marquee_lead_shortfall,
                len(required_marquee_ids),
                MAX_LEAD,
                sorted(missing),
                [it.get("type") for it in items[:MAX_LEAD]],
            )

    # === LAST NIGHT'S RESULT IS FINDABLE THIS MORNING (#5100, #4681's other half) ===
    #
    # #4681 selects at most two finished marquee games and spares them from both
    # passes that would delete them. Measured on production 2026-09-11 10:26Z,
    # that is admission without placement: both selected finals were SERVED —
    # `discover_marquee_final: true` on each — at positions 133 and 134 of 135,
    # which is page seven at `FEED_PAGE_LIMIT = 20`.
    #
    # THE CAUSE IS NOT THE DEMOTION, which already exempts a kept final. It is
    # `apply_completed_freshness_decay` (#3484), applied back in `_score_events`
    # before this set can exist: past `COMPLETED_DECAY_HOURS` a finished game
    # keeps 0.45 of its score, and both specimens sat exactly on that floor —
    # pre-decay displays of ~93 and ~87 multiplied below the 132nd futures card.
    # A game ending at 03:26Z is 9.6h old at 6am Pacific, so a morning reader
    # meets the floor by construction, which is the window this ship is named for.
    #
    # PROMOTE, DO NOT UN-DECAY. Exempting a kept final from the decay would
    # restore ~93 and seat it in the top ten, above every live market — more than
    # "findable this morning" asks for, and the decay is load-bearing for every
    # finished game that is NOT one of the two. So no score is touched here.
    #
    # AFTER the lead, BEFORE the floor, and both boundaries are contracts:
    # `compose_lead` writes a prefix and two prefix writers compose as
    # last-writer-wins (the failure recorded in its own comment above), so
    # seating first would simply be overwritten; and the floor is last
    # "deliberately", because `boring-rate@20` is counted over the SERVED order —
    # seating after it would hand the reader two displaced slots it never
    # screened. `test_a_marquee_final_reaches_page_one_wiring_5100` reads the AST
    # rather than trusting this paragraph.
    #
    # It cannot disturb the lead check above: `MAX_LEAD` is 3 and the seat floor
    # is 10, so `items[:MAX_LEAD]` is untouched by construction.
    final_seating_meta = None
    if discover_mode:
        items, final_seating_meta = seat_marquee_finals(
            items,
            kept_final_ids,
            first_page_size=DISCOVER_COMPOSITION_WINDOW,
        )
    _tick("final_seating")

    # === FIRST-PAGE QUALITY FLOOR (#1958, Fable ruling (d)) ===
    #
    # LAST, deliberately. `boring-rate@20` / `ladder-rate@20` are counted over the
    # first twenty cards of the SERVED payload, so the only place a control can
    # match that target is the final order. Running it earlier would have been
    # wrong by a knowable amount: the bundle assemblers FOLD several cards into
    # one, which pulls later cards forward — a ladder sitting safely at 21 before
    # `assemble_swings_theme_bundles` is at 20 after it.
    #
    # It is a swap, not a filter: offenders trade places with the best clean card
    # beyond the window. Length is preserved, so this cannot empty a surface
    # (#1091/#43), and `compose_lead`'s prefix above is untouched unless the lead
    # card is itself the offender.
    first_page_floor_meta = None
    if discover_mode:
        # The why-now window is passed EXPLICITLY rather than inherited from
        # `first_page_size`. Clause (d) governs the first ten slots; screening it
        # over twenty turns page one into a futures monoculture (see
        # `FIRST_PAGE_WHY_NOW_WINDOW`). Two windows, two numbers, both stated.
        items, first_page_floor_meta = enforce_first_page_quality_floor(
            items,
            first_page_size=DISCOVER_COMPOSITION_WINDOW,
            why_now_window=FIRST_PAGE_WHY_NOW_WINDOW,
        )
        if first_page_floor_meta["unreplaced"]:
            # Not a silent cap: the page kept a boring card because the pool had
            # nothing clean left to swap in. That is a thin-slate fact about the
            # data, and it must not read the same as a clean pass.
            logger.warning(
                "Discover first-page quality floor: %d offender(s) kept on the "
                "first page — no clean replacement available (%d demoted, %d "
                "clean cards beyond the window)",
                first_page_floor_meta["unreplaced"],
                first_page_floor_meta["demoted"],
                first_page_floor_meta["clean_replacements_available"],
            )
    _tick("first_page_quality_floor")

    scroll_reason_floor_meta = None
    if discover_mode:
        items, scroll_reason_floor_meta = enforce_discover_scroll_reason_floor(
            items,
            preserve_prefix=DISCOVER_COMPOSITION_WINDOW,
            window_size=DISCOVER_VISIBLE_REASON_FLOOR_WINDOW,
        )
        if scroll_reason_floor_meta["unreplaced"]:
            logger.warning(
                "Discover scroll reason floor: %d offender(s) kept in slots %d..%d "
                "— no clean replacement available (%d demoted, %d clean cards "
                "beyond window)",
                scroll_reason_floor_meta["unreplaced"],
                scroll_reason_floor_meta["preserve_prefix"],
                scroll_reason_floor_meta["window_size"] - 1,
                scroll_reason_floor_meta["demoted"],
                scroll_reason_floor_meta["clean_replacements_available"],
            )
    _tick("scroll_reason_floor")

    # === SAME-DOMAIN CONCEPT CARDS DO NOT SIT SHOULDER TO SHOULDER (#2602) ===
    #
    # Editorial spacing, not eligibility: nothing is dropped, rescored or
    # re-keyed. AFTER the floor, deliberately, and for the floor's own reason —
    # it is the last writer of Discover order, so nothing downstream can undo the
    # spacing or re-form the run. It cannot disturb the floor, the seats or the
    # lead: it never reads or writes `items[:DISCOVER_COMPOSITION_WINDOW]`, and
    # every card those passes guarantee lives there. Discover only — Sports and
    # My Stuff never reach this branch (CERT-2190's three-surface rule). It runs
    # on the whole canonical list BEFORE the single pagination slice and reads no
    # `limit`/`offset`, so every page size slices the same order (#5101).
    concept_spacing_meta = None
    if discover_mode:
        items, concept_spacing_meta = space_discover_concept_families(
            items, protected_prefix=DISCOVER_COMPOSITION_WINDOW
        )
        if concept_spacing_meta["unresolved_adjacent"]:
            # Not silent (gotcha #53): the pool had no separator left within the
            # bound. A thin-slate fact, logged at info — it is expected at the
            # very end of a tail and on an all-one-domain list.
            logger.info(
                "Discover concept spacing: %d same-family adjacency(ies) kept — "
                "no separator within %d slots (%d card(s) moved)",
                concept_spacing_meta["unresolved_adjacent"],
                concept_spacing_meta["bound"],
                concept_spacing_meta["moved"],
            )
    _tick("concept_spacing")

    # === ONE STORY, NOT NINE CARDS, ON THE SPORTS FIRST PAGE (#3511) ===
    #
    # `diversify_discover_first_page` caps repeated archetypes at 3 and runs
    # under `if discover_mode:` only, so the games-led surface — whose cards are
    # ALL `sports_story`, i.e. all one archetype — has never had a repeat-rail
    # cap. On 2026-09-07 04:40Z that showed: ten finished games in twenty slots
    # and NINE of them headlined "Recent upset" over "Won as 33% underdog",
    # "Won as 17% underdog", and seven more of the same sentence.
    #
    # It is a swap, not a filter, and it counts only FINISHED cards — a live or
    # upcoming game is never counted and never displaced, so this cannot spend a
    # slot the hoist below is about to need. See the module docstring for the
    # three causes that were measured and cleared first (cache, decay, hoist).
    #
    # BEFORE the hoist, deliberately: that pass is Alex's P1 acceptance
    # criterion and must have the last word on first-page membership. It
    # displaces the worst window slots for live games, so running it after this
    # can only improve on what this leaves; running it first would let this
    # trade a hoisted live game away. `test_sports_first_page_rails_wiring_3511`
    # asserts the order rather than trusting this comment.
    # GATED ON THE CALLER'S OWN `mode=sports`, NOT ON `not discover_mode`
    # (CERT-2190). The three surfaces this function serves are Discover, Sports
    # and My Stuff, and they are not two complements: `discover_mode` is itself
    # `not my_teams_only and (...)`, so `not discover_mode` is TRUE for My
    # Stuff. Gated that way, this pass reordered My Stuff — six of nine
    # followed-team results moved behind later items — against the contract
    # spelled a hundred lines up that My Stuff "shows everything matching and
    # skips the diversity work entirely".
    #
    # `and not my_teams_only` is not redundant with the explicit signal. `mode`
    # and `my_teams_only` are INDEPENDENT query parameters, so
    # `?mode=sports&my_teams_only=true` is a reachable request, and it is a My
    # Stuff request. My Stuff's exemption from diversity work is absolute and is
    # spelled the same way everywhere else in this function, so it is spelled
    # that way here too rather than resting on the caller never combining them.
    finished_rail_cap_meta = None
    if sports_mode and not my_teams_only and surface_profile.surface == "sports":
        items, finished_rail_cap_meta = cap_repeated_finished_rails(
            items, first_page_size=DISCOVER_COMPOSITION_WINDOW
        )
        if finished_rail_cap_meta["unswapped"]:
            # Not a silent cap (gotcha #53). A page that kept a repeat because
            # the pool had nothing left to trade is a thin-slate fact about the
            # data, and it must not log the same as a page with no repeats.
            logger.warning(
                "Sports first-page rail cap: %d repeated finished card(s) kept "
                "— no admissible replacement beyond the window (%d swapped, "
                "%d replacements available, cap %d)",
                finished_rail_cap_meta["unswapped"],
                finished_rail_cap_meta["swapped"],
                finished_rail_cap_meta["replacements_available"],
                finished_rail_cap_meta["cap"],
            )
    _tick("finished_rail_cap")

    # === THE FIRST PAGE STOPS SPENDING SLOTS THE CLIENT THROWS AWAY (#3836) ===
    #
    # `frontend/lib/discover/feedFreshness.ts` deletes any completed/closed
    # event more than `COMPLETED_EVENT_MAX_AGE_HOURS = 8` past its
    # `commence_time`, and `/sports` applies it through
    # `applyFinishedCardGuard`. Nothing on this side knew that. Measured
    # 2026-09-07: four of twenty first-page slots (11, 13, 14, 15 — 15.3h,
    # 20.3h, 14.1h, 12.3h) went to cards the browser removed before paint, and
    # they are NOT recovered — `FEED_PAGE_LIMIT` is 20 and `nextFeedRequest`
    # marches 0 -> 20 -> 40 with no overlap, so the reader got a sixteen-card
    # page wearing a twenty-card budget.
    #
    # NOT A THIN SLATE: the same pull at limit=60 held 21 admissible cards
    # beyond the window. And NOT ALREADY COVERED BY THE CAP ABOVE — the window
    # held exactly three "Recent upset" cards, exactly the cap, so it never
    # fired and the page still lost four slots.
    #
    # AFTER the cap, so a replacement can take a rail the cap's own survivors
    # freed; BEFORE the hoist, for the reason spelled out above — that pass is
    # Alex's P1 criterion and keeps the last word on first-page membership.
    # `test_sports_first_page_rails_wiring_3511` asserts all three positions.
    #
    # Gated exactly as the cap is, and for the same CERT-2190 reason: `mode`
    # and `my_teams_only` are independent parameters, `not discover_mode` is
    # TRUE for My Stuff, and My Stuff's contract is to show everything matching
    # and skip this work entirely.
    client_deletion_swap_meta = None
    if sports_mode and not my_teams_only and surface_profile.surface == "sports":
        items, client_deletion_swap_meta = (
            swap_client_deleted_finished_off_first_page(
                items, first_page_size=DISCOVER_COMPOSITION_WINDOW
            )
        )
        if client_deletion_swap_meta["declined_to_keep_a_game"]:
            # #1091 — the pass refused itself rather than hand the reader a
            # gameless sports page. Loud, because "we did nothing on purpose"
            # and "there was nothing to do" are opposite facts (gotcha #53).
            logger.warning(
                "Sports first-page client-deletion swap DECLINED: swapping the "
                "%d doomed card(s) would have left the first page with no game "
                "the client renders; page returned unchanged",
                client_deletion_swap_meta["client_deleted_before"],
            )
        elif client_deletion_swap_meta["unswapped"]:
            logger.warning(
                "Sports first-page client-deletion swap: %d card(s) the client "
                "will delete kept on page one — no admissible replacement "
                "beyond the window (%d swapped, %d available, >%dh since "
                "commence)",
                client_deletion_swap_meta["unswapped"],
                client_deletion_swap_meta["swapped"],
                client_deletion_swap_meta["replacements_available"],
                client_deletion_swap_meta["max_age_hours"],
            )
    _tick("client_deletion_swap")

    # === THE GAMES-LED PAGE STOPS SPENDING A FIFTH OF ITSELF ON FUTURES (#4497) ===
    #
    # Measured 2026-09-09 23:34Z: `?mode=sports&limit=60` put four futures in
    # the first twenty slots — Super Bowl winner at 4, two title-belt questions
    # at 7 and 10, Women's FIBA at 13 — three of them in the top ten. The 20-slot
    # budget has no overlap (`nextFeedRequest` marches 0 -> 20 -> 40), so those
    # slots are never given back, and the tail held 21 event cards: not a thin
    # slate, just a page that never counted its own futures.
    #
    # A REORDER CANNOT FIX THIS and the module docstring records the replay that
    # proves it: demoting futures within the window leaves the same four inside
    # the same budget. Only a swap across the window boundary buys a game. The
    # same replay rules out flipping `include_tonights_games` on for Sports mode
    # — it leads with three routine MLS overtimes, one scoring 65 above four
    # score-98 games, and frees no budget either.
    #
    # Gated exactly as the two passes above are, and for the same CERT-2190
    # reason: `mode` and `my_teams_only` are independent parameters and
    # `not discover_mode` is TRUE for My Stuff, whose contract is to show
    # everything matching and skip this work entirely.
    #
    # BEFORE the hoist, like everything else in this chain — that pass is Alex's
    # P1 criterion and keeps the last word on first-page membership.
    futures_cap_meta = None
    if sports_mode and not my_teams_only and surface_profile.surface == "sports":
        items, futures_cap_meta = cap_futures_on_games_led_first_page(
            items, first_page_size=DISCOVER_COMPOSITION_WINDOW
        )
        if futures_cap_meta["unswapped"]:
            # Not a silent cap (gotcha #53). A page that kept a surplus futures
            # card because the tail had no game to trade is a fact about the
            # slate, and it must not read the same as a page under its cap.
            logger.warning(
                "Sports first-page futures cap: %d surplus futures card(s) kept "
                "on page one — no admissible game beyond the window (%d swapped, "
                "%d replacements available, cap %d)",
                futures_cap_meta["unswapped"],
                futures_cap_meta["swapped"],
                futures_cap_meta["replacements_available"],
                futures_cap_meta["cap"],
            )
    _tick("futures_first_page_cap")

    # === THE SOONER GAME OF A SERIES TAKES THE EARLIER SLOT (#9602) ===
    #
    # Measured 2026-09-29 11:12Z: tomorrow's NLWC Game 2 (Kalshi 51%, score 65)
    # sat 3rd and today's Game 1 of the same series (a 63/37 favorite, 45) sat
    # 15th. Both scores are honest; the order is not. Within each same-matchup
    # set of upcoming games, the slots they hold are refilled in kickoff order —
    # no score changes and no other card moves. BEFORE #9489's pass, which keeps
    # served order inside its two groups, so a series it touches stays in order.
    series_order_meta = None
    if sports_mode and not my_teams_only and surface_profile.surface == "sports":
        items, series_order_meta = order_series_games_by_kickoff(items)
    _tick("series_kickoff_order")

    # === TONIGHT'S MARQUEE GAME LEADS UPCOMING (#9489) ===
    #
    # Measured 2026-09-28 23:05Z, an hour before Monday Night Football: the
    # Sports first page served Eagles @ Bears (tier:1, score 48) fifth among
    # upcoming games, below four that start TOMORROW (87/70/55/52), and
    # `groupFeedIntoSections` never re-sorts, so "Upcoming" printed it fifth.
    # The score has no "starts in an hour" term and must not grow one (#4541's
    # pin-not-boost reasoning); this refills the upcoming-game slots with the
    # imminent marquee games first and touches no score and no other card.
    #
    # Gated exactly as the three passes above, for the same CERT-2190 reason.
    # AFTER them, so it reorders the upcoming slots they settled; BEFORE the
    # live hoist, which keeps the last word on first-page membership — and
    # which vacates the WORST window slots, i.e. the later-starting games this
    # pass has just moved behind tonight's.
    imminent_marquee_meta = None
    if sports_mode and not my_teams_only and surface_profile.surface == "sports":
        items, imminent_marquee_meta = lead_upcoming_with_imminent_marquee_games(
            items, now=now
        )
    _tick("imminent_marquee_upcoming")

    # === LIVE COMPLETENESS ON THE GAMES-LED SURFACES (#2709, Alex P1) ===
    #
    # The `include_tonights_games=discover_mode` gate above is correct and stays:
    # Discover's lead is `compose_lead`'s job. What it leaves uncovered is the
    # surface whose whole promise is games. On 2026-09-03 the served sports pool
    # held NINE live priced events and exactly ONE was inside the twenty-item
    # first paint; the other eight sat at slots 48 through 119, so "Live Now"
    # named one of nine US Open matches and the reader had to paginate six times
    # to find Osaka. Alex reported the harder version a day earlier: zero of six.
    #
    # It is not a scoring bug to be retuned. A finished MLB game scores 98 and a
    # live US Open match 95, so completed deterministically beats live, and the
    # `sort_time = now + 86400` live boost cannot intervene because `_rank_key`
    # spends it only on EXACT score ties (#141/Item 1 de-saturated the scores out
    # from under it — see that docstring).
    #
    # This runs LAST for the same reason the quality floor does: the window it
    # reasons about is the first page of the SERVED order, so the only place it
    # can be measured is the final one. It is a swap, not a filter — length is
    # preserved and nothing is dropped, so it cannot empty a surface (#1091/#43)
    # — and it is bounded at half the page, because the unbounded version is the
    # 2026-08-21 esports incident recorded in the candidate query below.
    live_first_page_meta = None
    if not discover_mode:
        items, live_first_page_meta = hoist_live_events_into_first_page(
            items, first_page_size=DISCOVER_COMPOSITION_WINDOW
        )
        if live_first_page_meta["unhoisted"]:
            # Not a silent cap. A live game the reader cannot see on page one is
            # the defect this pass exists to fix, so the case where the budget or
            # the pool ran out must not log the same as a clean pass.
            logger.warning(
                "Sports first-page live completeness: %d live game(s) left "
                "beyond the first page (%d hoisted, %d now in window, budget %d)",
                live_first_page_meta["unhoisted"],
                live_first_page_meta["hoisted"],
                live_first_page_meta["live_in_window_after"],
                live_first_page_meta["budget"],
            )
    _tick("live_first_page")

    ladder_refused_count = sum(
        1
        for it in items
        if it.get("_ladder_refused_group_head")
        or (
            not it.get("_ladder_refused")
            and it.get("type") == "futures"
            and ((it.get("data") or {}).get("discover_card") or {}).get(
                "ladder_treatment_refused"
            )
        )
    )

    return items, {
        "surface": surface_profile.surface,
        "reviewed_filtered_count": reviewed_filtered_count,
        "ladder_refused": ladder_refused_count,
        # None = the pass never ran (a non-Discover surface); a zero `seated`
        # means it ran and found nothing to seat. Opposite facts (gotcha #53).
        "final_seating": final_seating_meta,
        "first_page_quality_floor": first_page_floor_meta,
        "scroll_reason_floor": scroll_reason_floor_meta,
        # None = not Discover; `moved: 0` = ran and found nothing to space.
        "concept_spacing": concept_spacing_meta,
        "finished_rail_cap": finished_rail_cap_meta,
        "client_deletion_swap": client_deletion_swap_meta,
        "futures_first_page_cap": futures_cap_meta,
        "series_kickoff_order": series_order_meta,
        "imminent_marquee_upcoming": imminent_marquee_meta,
        "live_first_page": live_first_page_meta,
        # 0 = the check passed OR no marquee game was required this request.
        # The two are distinguished by `marquee_lead_required` beside it, so a
        # quiet night never reads as a passing check (gotcha #53).
        #
        # `required` counts what the edition may DEMAND (capacity-limited by
        # pins), not what survived — `marquee_lead_admitted` carries that, and
        # the gap between them is how many marquee games are on the page below
        # the lead by design rather than by failure (CERT-2591).
        "marquee_lead_shortfall": marquee_lead_shortfall,
        "marquee_lead_required": len(required_marquee_ids),
        "marquee_lead_admitted": len(kept_kickoff_ids),
    }


def _suppress_zero_probability_cards(feed_items: list[dict]) -> tuple[list[dict], int]:
    """Drop non-predictive futures/comparison cards — a guaranteed-interesting
    violation (#240 Item 4; extended by Queue 282 / C79).

    A LIVE prediction card must have at least one card-renderable outcome carrying
    a non-null, positive probability. Two failure modes are suppressed:

    * ALL-0% cards (#240 Item 4): typically stale/settled markets that leaked with
      status still 'open' (gotcha #33) — e.g. post-tournament golf FIELD markets
      where every non-winner outcome settled to 0 (Alex's "3 consecutive golf
      cards at 0%").
    * EMPTY / all-null cards (C79): an open tournament/concept envelope with no
      outcomes, or outcomes whose probabilities are all null, renders as a bare
      live card that predicts nothing. These are now dropped too (previously an
      unevaluable card was kept).

    Result-first SETTLED envelopes are preserved: a resolved concept/tournament
    intentionally renders its winner rather than a live probability, so a card
    marked ``resolved``/carrying a ``winner`` is never suppressed here. We do NOT
    treat a near-100% price as settlement authority — only the explicit resolved
    signal counts (C79 reject_price_only_settlement).

    Events are never suppressed here — a game at 0% home probability is a
    near-certain away win, still a real story.
    """
    kept: list[dict] = []
    dropped = 0
    for item in feed_items:
        if item.get("type") in ("futures", "comparison"):
            data = item.get("data") or {}
            # Result-first settled envelopes render a winner, not a live line.
            if data.get("resolved") or data.get("winner"):
                kept.append(item)
                continue
            # Probabilities live under either "outcomes" (comparison cards) or
            # "top_outcomes" (the standard futures serialization) — check both so
            # a valid top_outcomes card is never mistaken for empty.
            renderable = (data.get("outcomes") or []) + (
                data.get("top_outcomes") or []
            )
            leader = data.get("leader_probability")
            probs = [
                o.get("probability")
                for o in renderable
                if isinstance(o, dict) and o.get("probability") is not None
            ]
            has_positive = any((p or 0) > 0 for p in probs) or (
                leader is not None and leader > 0
            )
            # An open card with no renderable positive-probability outcome —
            # whether all-0%, all-null, or empty — predicts nothing: drop it.
            if not has_positive:
                dropped += 1
                continue
        kept.append(item)
    return kept, dropped


def _should_skip_futures_for_recent_dismissal(
    *,
    market,
    quality=None,
    ctx: PersonalizationContext,
    my_teams_only: bool,
) -> bool:
    """Propagate recent negative feedback across grouped/story-related futures."""
    if my_teams_only:
        return False

    if (
        ctx.recent_dismissed_group_ids
        and getattr(market, "group_id", None)
        and str(market.group_id) in ctx.recent_dismissed_group_ids
    ):
        return True

    return bool(
        quality
        and ctx.recent_dismissed_story_keys
        and quality.story_key
        and quality.story_key in ctx.recent_dismissed_story_keys
    )


def _drop_dismissed_keyed_items(
    items: list[dict],
    *,
    ctx: PersonalizationContext,
    my_teams_only: bool,
) -> list[dict]:
    """Drop the string-keyed cards this viewer has already swiped away (#5951).

    The sibling of the `recent_dismissed_event_ids` / `recent_dismissed_futures_ids`
    checks inside `_score_events` and `_score_futures` — the same feed-hygiene
    rule ("do not show a reader the exact card they just dismissed"), for the
    card types whose identity is a key rather than a row id. Hard-drop, like
    both siblings, and skipped under `my_teams_only` for the same reason they
    are: that surface's contract is "only what you follow", and it is filtered
    by the follow list rather than by swipe history.

    Applied HERE, on the built list, and deliberately not inside the tier
    builders. `_score_event_concepts` runs behind `_shared_get_or_build`, whose
    cache key is the sport filter and a time bucket and carries no viewer — so a
    filter applied in there would serve one reader's dismissals to everyone who
    landed in the same bucket. Per-viewer filtering belongs on this side of that
    cache.
    """
    if my_teams_only or not ctx.recent_dismissed_keys:
        return items

    def _keeps(item: dict) -> bool:
        data = item.get("data") or {}
        # TWO identities, because the clients genuinely send two. Native
        # identifies both card types by key (`DiscoverView.rawItemId`), and so
        # does web's concept card — but web's tournament card deliberately sends
        # the RAW NAME, because `itemId` doubles as the GA4 analytics identity
        # there and re-keying it would split every existing series on these
        # tournaments in two (`TournamentCard.tsx:108`). Matching the name as
        # well is what makes the rule true on that surface without touching that
        # decision. The two vocabularies cannot collide by accident: a key is a
        # slug (`event:f1:…`, `the_open`) and a name is display text.
        for identity in (data.get("key"), data.get("name")):
            # A card with no identity is not "the card whose key is the empty
            # string" — it is a card this rule cannot speak about, so it is
            # kept. Falling through to `""` would let one malformed entry in the
            # set silently suppress every keyless card in the tier.
            if not isinstance(identity, str) or not identity:
                continue
            if identity in ctx.recent_dismissed_keys:
                return False
        return True

    return [item for item in items if _keeps(item)]


def _filter_dismissed_bundle_items(
    items: list[dict],
    ctx: PersonalizationContext,
    *,
    my_teams_only: bool = False,
) -> list[dict]:
    """Drop bundled/grouped cards that this viewer dismissed (#13644)."""
    if my_teams_only or not ctx.recent_dismissed_keys:
        return items
    from app.utils.roundup_containers import _roundup_card_candidate_keys

    dismissed = {
        str(k).strip()
        for k in ctx.recent_dismissed_keys
        if isinstance(k, str) and str(k).strip()
    }
    if not dismissed:
        return items

    kept: list[dict] = []
    for item in items:
        if item.get("type") == "bundle" and (
            _roundup_card_candidate_keys(item) & dismissed
        ):
            continue
        kept.append(item)
    return kept


def _keyed_item_sport_identity(item: dict) -> tuple[str | None, str | None]:
    """``(sport_key, sport_category)`` for a string-keyed card, from the
    mappings that ALREADY name its sport — never from its title. #1927.

    * ``tournament``: ``data.tour`` → ``_TOUR_AFFINITY_KEYS`` (``pga`` →
      ``golf_pga`` …), the same table the old per-tour filter read. A
      tournament whose tour is unevidenced (``None``, UX-P185) has no key and
      no category here: it is NOT guessed to be the tour the reader picked,
      and it is not guessed to be the one they said Nah to either.
    * ``concept``: ``data.domain`` → the ``llm_sport_category`` its
      ``ConceptSource`` declares (``ufc`` → ``mma``, ``f1`` → ``motorsports``,
      ``cycling`` → ``cycling``). The one enumeration of the concept tier
      (``event_concept_population.CONCEPT_SOURCES``), read rather than copied.

    ``(None, None)`` means "this card's sport identity is not established", and
    the caller treats it as NEUTRAL — the limit the brief asks to be named
    rather than papered over with a title heuristic.
    """
    data = item.get("data") or {}
    item_type = item.get("type")
    if item_type == "tournament":
        tour = data.get("tour")
        key = _TOUR_AFFINITY_KEYS.get(tour) if isinstance(tour, str) else None
        return (key, None) if key else (None, None)
    if item_type == "concept":
        from app.utils.event_concept_population import CONCEPT_SOURCES

        domain = data.get("domain")
        for source in CONCEPT_SOURCES:
            if source.label == domain:
                return None, source.category
        return None, None
    return None, None


def _rank_keyed_items_by_sport_affinity(
    items: list[dict],
    *,
    ctx: PersonalizationContext,
    my_teams_only: bool,
) -> list[dict]:
    """Apply the reader's sport-affinity DIAL to concept and tournament cards —
    the same dial the event and futures scorers apply — as a rank multiplier
    and nothing else. #1927, wide half.

    Why here and not in the tier builders: the sibling of
    `_drop_dismissed_keyed_items` for the same reason it gives — the concept
    build runs behind `_shared_get_or_build`, whose key carries no viewer, so
    anything per-reader written inside it would be served to the next reader
    in the bucket. This pass runs on the built list, per principal, and returns
    NEW dicts for the cards it touches so the shared artifact is never mutated.

    Why at all: before this ship a golf tournament in a tour the reader had
    said Nah to — or in any tour, for a reader whose affinities simply lacked
    golf — was DELETED by `_score_golf_tournaments`'s per-tour filter, while a
    UFC card had no preference term of any kind. Both now read the one dial:
    ranked down (`NAH_AFFINITY_PENALTY`), ranked up (`HIGH_AFFINITY_BONUS`),
    never removed. There is no admission floor on these card types for the
    penalty to leak into; `_rank_key` reads `score` for them, so that is the
    number scaled. Marquee pins are left alone — a pin is a position, not a
    score.

    Skipped under `my_teams_only` exactly as the dismissal pass is: that
    surface's contract is the follow list, not the sport dial. Neutral for a
    card whose sport identity `_keyed_item_sport_identity` cannot establish.

    NEGATIVE SIDE ONLY (Brief24A). Before #1927's wide half a loved tour was
    simply KEPT at its own score and a UFC card carried no preference term at
    all — no keyed card type had a positive ranking policy. The first cut of
    this pass applied the dial's boost too, which multiplied every loved
    tournament and concept by `1 + HIGH_AFFINITY_BONUS` (×1.5) — a new positive
    policy nobody asked for, riding a repair whose whole subject is that a
    negative signal must rank and never exclude. So the dial's boost is not
    applied here: a card the reader loves is served exactly as the anonymous
    reader sees it (no `personalized` mark, pre-Brief24 behaviour), and only
    the negative terms — Nah (`NAH_AFFINITY_PENALTY`) and "if it's wild"
    (`LOW_AFFINITY_PENALTY`) — scale the score. Events and futures keep their
    existing `sport_boost` in their own scorers; the shared helper is
    unchanged, this call site declines its positive side.
    """
    if my_teams_only or not ctx or not ctx.sport_affinities:
        return items

    ranked: list[dict] = []
    for item in items:
        sport_key, sport_category = _keyed_item_sport_identity(item)
        if not sport_key and not sport_category:
            ranked.append(item)
            continue
        p_result = compute_sport_affinity_multiplier(
            ctx, sport_key=sport_key, sport_category=sport_category
        )
        if not p_result.is_personalized or p_result.multiplier >= 1.0:
            # Neutral, or the dial's POSITIVE side — declined here (see above).
            ranked.append(item)
            continue
        try:
            base_score = float(item.get("score", 0) or 0)
        except (TypeError, ValueError):
            ranked.append(item)
            continue
        scaled = max(1, min(98, int(base_score * p_result.multiplier)))
        updated = {
            **item,
            "score": scaled,
            "personalized": True,
            "base_score": int(base_score),
            "multiplier": round(p_result.multiplier, 2),
            "personalization_reasons": list(p_result.reasons),
        }
        if "_rank_score" in item:
            try:
                updated["_rank_score"] = max(
                    1.0, float(item["_rank_score"]) * p_result.multiplier
                )
            except (TypeError, ValueError):
                pass
        ranked.append(updated)
    return ranked


def _dedupe_futures_by_group_id(
    futures_items: list[dict],
    *,
    now: datetime | None = None,
) -> list[dict]:
    """Deduplicate futures by group_id, keeping the highest-scoring per group.

    Polymarket sub-markets sharing a group_id (e.g., 10 nominee markets for
    "Who wins Best Picture?") should appear as one card, not 10.  Markets
    without a group_id pass through unchanged.
    """
    # A withdrawn leader must not become the representative or a saved sibling.
    # The bundle assemblers apply their minimum to the candidates that remain.
    futures_items = [
        item for item in futures_items
        if not has_limited_field_price_coverage(item.get("data") or {})
    ]
    if any(
        item.get("_q8_family_only_admission")
        or any(
            sub.get("_q8_family_only_admission")
            for sub in (item.get("_grouped_members") or [])
            if isinstance(sub, dict)
        )
        for item in futures_items
    ):
        groups_by_key: dict[tuple[str, str], list[dict]] = {}
        for item in futures_items:
            data = item.get("data") or {}
            source = str(data.get("source") or "").strip().lower()
            group_id = str(data.get("group_id") or "").strip()
            if source and group_id:
                bucket = groups_by_key.setdefault((source, group_id), [])
                bucket.append(item)
                for sub in item.get("_grouped_members") or []:
                    if isinstance(sub, dict):
                        bucket.append(sub)

        verified_q8_groups: set[tuple[str, str]] = set()
        for key, group_items in groups_by_key.items():
            if not any(it.get("_q8_family_only_admission") for it in group_items):
                continue
            seen_ids: set[Any] = set()
            child_contracts: list[dict] = []
            scored_now = now
            for it in group_items:
                if scored_now is None and it.get("_q8_scored_now"):
                    scored_now = it.get("_q8_scored_now")
                it_data = it.get("data") or {}
                mid = it_data.get("id")
                if mid in seen_ids:
                    continue
                if mid is not None:
                    seen_ids.add(mid)
                if (
                    str(it_data.get("group_type") or "").strip().lower()
                    != "polymarket_event"
                    and isinstance(it_data.get("deadline_member"), dict)
                ):
                    child_contracts.append(it_data["deadline_member"])
            if len(child_contracts) < 2:
                continue
            family, err = verify_and_select_deadline_family(
                child_contracts, now=scored_now
            )
            if family is not None and err is None:
                verified_q8_groups.add(key)

        filtered_items: list[dict] = []
        for item in futures_items:
            data = item.get("data") or {}
            key = (
                str(data.get("source") or "").strip().lower(),
                str(data.get("group_id") or "").strip(),
            )
            if key in verified_q8_groups:
                filtered_items.append(item)
                continue
            kept_subs = [
                sub
                for sub in (item.get("_grouped_members") or [])
                if isinstance(sub, dict) and not sub.get("_q8_family_only_admission")
            ]
            if item.get("_q8_family_only_admission"):
                for sub in kept_subs:
                    filtered_items.append(sub)
                continue
            if "_grouped_members" in item:
                updated = dict(item)
                if kept_subs:
                    updated["_grouped_members"] = kept_subs
                else:
                    updated.pop("_grouped_members", None)
                filtered_items.append(updated)
            else:
                filtered_items.append(item)
        futures_items = filtered_items

    sorted_items = sorted(
        futures_items,
        key=_rank_key,
        reverse=True,
    )
    survivor_idx_by_group: dict[str, int] = {}
    seen_member_keys_by_group: dict[str, set[str]] = {}
    kept: list[dict] = []

    def _member_dedupe_key(entry: dict) -> str:
        entry_data = entry.get("data") if isinstance(entry.get("data"), dict) else {}
        mid = entry_data.get("id")
        return f"{entry.get('type')}:{mid}" if mid is not None else f"obj:{id(entry)}"

    for item in sorted_items:
        data = item.get("data") or {}
        group_id = data.get("group_id")
        if group_id is not None:
            gid_str = str(group_id)
            survivor_idx = survivor_idx_by_group.get(gid_str)
            if survivor_idx is not None:
                # Preserve the dropped same-group sibling on the surviving card
                # under a private key so the Discover-mode awards theme bundler
                # (assemble_awards_theme_bundles) can reconstruct the full race.
                # Clone survivor + list before mutating so dual-pool scoring never
                # mutates a shared item dict across passes or repeats a market (#13805).
                survivor = kept[survivor_idx]
                seen_keys = seen_member_keys_by_group[gid_str]
                members_copy = list(survivor.get("_grouped_members") or [])
                candidates = [item] + [
                    sub
                    for sub in (item.get("_grouped_members") or [])
                    if isinstance(sub, dict)
                ]
                for cand in candidates:
                    ckey = _member_dedupe_key(cand)
                    if ckey in seen_keys:
                        continue
                    seen_keys.add(ckey)
                    cand_copy = dict(cand)
                    cand_copy.pop("_grouped_members", None)
                    members_copy.append(cand_copy)
                survivor["_grouped_members"] = members_copy
                continue

            survivor_copy = dict(item)
            existing_subs = [
                sub
                for sub in (item.get("_grouped_members") or [])
                if isinstance(sub, dict)
            ]
            skey = _member_dedupe_key(survivor_copy)
            seen_keys = {skey}
            deduped_subs: list[dict] = []
            for sub in existing_subs:
                sub_key = _member_dedupe_key(sub)
                if sub_key in seen_keys:
                    continue
                seen_keys.add(sub_key)
                sub_copy = dict(sub)
                sub_copy.pop("_grouped_members", None)
                deduped_subs.append(sub_copy)
            if deduped_subs:
                survivor_copy["_grouped_members"] = deduped_subs
            else:
                survivor_copy.pop("_grouped_members", None)
            survivor_idx_by_group[gid_str] = len(kept)
            seen_member_keys_by_group[gid_str] = seen_keys
            kept.append(survivor_copy)
            continue
        kept.append(item)
    return kept


def _seasonless_canonical_prefix(key: str | None) -> str | None:
    """`baseball:MLB:championship` for a key whose SEASON segment is empty, else None.

    #4799 — `compute_canonical_market_key` writes `{sport}:{league}:{category}:{season}`
    and leaves the last segment empty when the row carries no season, so a market whose
    title has no year is stored as `baseball:MLB:championship:` and can never share a key
    with the venue row that says `baseball:MLB:championship:2026`.
    """
    if not key:
        return None
    parts = str(key).split(":")
    if len(parts) != 4 or parts[3]:
        return None
    return ":".join(parts[:3])


def _leader_outcome_name(data: dict) -> str:
    """The name the card prints beside its hero number, casefolded for comparison."""
    outcomes = data.get("top_outcomes") or []
    if not outcomes:
        return ""
    return str((outcomes[0] or {}).get("name") or "").strip().casefold()


def _canonical_dedupe_keys(futures_items: list[dict]) -> list[str | None]:
    """One dedupe key per item, in feed order: the stored key, unless a card that
    names NO season is the unique seasoned sibling's question wearing an empty key.

    THE READER'S SIDE (#4799). Discover page one served "MLB World Series Winner"
    (`baseball:MLB:championship:`, odds_api, Dodgers 29%) beside "MLB World Series
    Champion 2026" (`baseball:MLB:championship:2026`, Kalshi+Polymarket, Dodgers 32%),
    six deals out of six, with the web client's own three-word grouping folding them into
    ONE card headed "2 markets": one question, one leader, two numbers, in one card. That
    is the standing ruling read backwards — the blend is the product, one number per
    question — and the audit target is `duplicate-family-rate@20=0`.

    WHY THE KEY CANNOT SIMPLY BE COMPLETED. The obvious repair is to fill the empty
    segment from the row and let the existing pass do the rest, and it is inert: the
    seasonless rows are odds_api rows and `resolution_date` is NULL on every one of them
    (measured on both page-one specimens, ids 1 and 86832), so `detect_season` — which
    reads the title, then the date — has nothing left to read. The ingest half, which is
    where a season could be stamped, is #4800 and is the matcher's under D35.

    SO THE RULE IS ADOPTION, NOT COMPLETION, AND IT IS DELIBERATELY REFUSABLE:

    * the card names no season, and shares `sport:league:category` with a card that does;
    * EXACTLY ONE seasoned key with that prefix is in this feed. Two would mean guessing
      an edition — `baseball:MLB:championship` alone holds open rows for 2024, 2026, 2027
      and 2028 — and this pass refuses rather than guesses;
    * both cards LEAD WITH THE SAME OUTCOME. This arm is stricter than the exact-key pass
      it extends, on the principle the cross-source matcher states about display: a
      deduper that over-pairs DELETES a card the reader wanted. Same-leader is also
      exactly the duplication the reader sees — both cards printed "Los Angeles Dodgers
      lead at …" — so a pair that disagrees on who leads is left on the page as two cards
      rather than silently resolved to one by rank.

    The existing `_outcomes_overlap` gate in the caller still applies on top, and the
    survivor is still the better-ranked row. Nothing that folds today stops folding: the
    stored key is returned unchanged for every card that fails any clause above, including
    the 22 open markets that share `soccer::championship:` and already fold against each
    other under it.
    """
    stored = [
        (item.get("data") or {}).get("canonical_market_key") for item in futures_items
    ]

    seasoned_by_prefix: dict[str, set[str]] = {}
    leaders_by_key: dict[str, set[str]] = {}
    for item, key in zip(futures_items, stored):
        if not key or _seasonless_canonical_prefix(key) is not None:
            continue
        parts = str(key).split(":")
        if len(parts) != 4:
            continue
        seasoned_by_prefix.setdefault(":".join(parts[:3]), set()).add(str(key))
        leaders_by_key.setdefault(str(key), set()).add(
            _leader_outcome_name(item.get("data") or {})
        )

    keys: list[str | None] = []
    for item, key in zip(futures_items, stored):
        prefix = _seasonless_canonical_prefix(key)
        siblings = seasoned_by_prefix.get(prefix or "", set())
        if prefix is not None and len(siblings) == 1:
            sibling_key = next(iter(siblings))
            leader = _leader_outcome_name(item.get("data") or {})
            if leader and leader in leaders_by_key.get(sibling_key, set()):
                keys.append(sibling_key)
                continue
        keys.append(key)
    return keys


def _dedupe_futures_by_canonical(futures_items: list[dict]) -> list[dict]:
    """Deduplicate futures by canonical key using the feed's existing rules."""
    from app.utils.registered_futures_pairs import get_registered_futures_pair

    data_by_id = {
        data.get("id"): data for item in futures_items if (data := item.get("data"))
    }
    seen_canonical: dict[str, dict] = {}
    deduped: list[dict] = []
    for fitem, key in zip(futures_items, _canonical_dedupe_keys(futures_items)):
        data = fitem.get("data") or {}
        pair = get_registered_futures_pair(data.get("id"))
        if pair is not None and data.get("id") == pair.alias.market_id:
            canonical = data_by_id.get(pair.canonical.market_id)
            if (
                canonical is not None
                and canonical.get("source") == pair.canonical.source
                and data.get("source") == pair.alias.source
            ):
                continue
        if key is None or not _canonical_key_identifies_one_question(key):
            deduped.append(fitem)
            continue
        if key not in seen_canonical:
            seen_canonical[key] = fitem
        elif _rank_key(fitem) > _rank_key(seen_canonical[key]):
            if _outcomes_overlap(seen_canonical[key], fitem):
                seen_canonical[key] = fitem
            else:
                deduped.append(fitem)
        else:
            if not _outcomes_overlap(seen_canonical[key], fitem):
                deduped.append(fitem)
    deduped.extend(seen_canonical.values())
    return deduped


# #6517 — SINGLE HOME. This predicate used to live here as
# `_canonical_key_safe_for_dedupe`, named for its only caller. It moved to
# `app/utils/canonical_market_key.py` when it gained its second one (the
# interestingness precompute task, which is the writer that actually owns the
# ranking number), and is named for the property it tests rather than for who
# asks. Re-exported under a module-private alias so this file's call sites read
# unchanged.
_canonical_key_identifies_one_question = canonical_key_identifies_one_question


_EXTERNAL_CURATOR_RECALL_SCORE_BONUS = 25


def _apply_external_curator_recall_score(
    score: float,
    reasons: list[str],
    *,
    is_external_curator_recall: bool,
) -> float:
    """Give reviewed external-curator matches a bounded recall lift."""
    if not is_external_curator_recall:
        return score
    boosted = min(98, score + _EXTERNAL_CURATOR_RECALL_SCORE_BONUS)
    if boosted != score:
        delta = boosted - score
        delta_label: int | float = int(delta) if float(delta).is_integer() else delta
        reasons.append(f"external_curator_recall:+{delta_label}")
    return boosted


def _name_tokens_for_dedupe(name: str | None) -> set[str]:
    if not name:
        return set()
    return {
        token.lower()
        for token in re.findall(r"[A-Za-z][A-Za-z0-9']{2,}", name)
        if token.lower() not in _DEDUP_NAME_STOPWORDS
    }


def _binary_names_compatible_for_dedupe(item_a: dict, item_b: dict) -> bool:
    """Prevent generic Yes/No outcomes from collapsing unrelated stories."""
    data_a = item_a.get("data", {})
    data_b = item_b.get("data", {})
    story_a = item_a.get("_quality_story_key")
    story_b = item_b.get("_quality_story_key")
    if story_a and story_b:
        return story_a == story_b

    tokens_a = _name_tokens_for_dedupe(data_a.get("name"))
    tokens_b = _name_tokens_for_dedupe(data_b.get("name"))
    if not tokens_a or not tokens_b:
        return True
    overlap = tokens_a & tokens_b
    smaller = min(len(tokens_a), len(tokens_b))
    return len(overlap) >= 2 or (smaller > 0 and len(overlap) / smaller >= 0.5)


def _ei_label(score: int) -> str:
    """Short EI label for feed display."""
    if score >= 90:
        return "Incredible"
    if score >= 81:
        return "Must-Watch"
    if score >= 71:
        return "Exciting"
    if score >= 61:
        return "Engaging"
    if score >= 51:
        return "Competitive"
    return "Steady"


# Backward-compatible alias
_pulse_label = _ei_label


# Tags that don't change: sport, league, tier, class, level, gender, category,
# source. These are SQL-pushable and are the ONLY tags that key the shared
# candidate base; everything else is filtered inline per request.
_STATIC_TAG_NAMESPACES = {
    "sport",
    "league",
    "tier",
    "class",
    "level",
    "gender",
    "category",
    "source",
}


class FeedTagFilterError(ValueError):
    """A structurally invalid ``tags`` payload — mapped to 400, never a 500."""


def _split_tag_filter(
    tags: Optional[str],
) -> tuple[Optional[list], list[str], list[str]]:
    """Parse the ``tags`` JSON query param into (all, static, dynamic) filters.

    Legacy-permissive where it always was: a missing param, unparseable JSON, or
    a non-list payload means "no tag filter" (not an error), so existing clients
    are unaffected. But a list whose *elements* are not strings used to reach
    ``t.split(":")`` and raise an uncaught ``AttributeError`` — a 500 on a public
    endpoint for input like ``?tags=[{":":1}]``. Those now raise
    ``FeedTagFilterError`` so the route can answer 400.
    """
    if not tags:
        return None, [], []
    try:
        parsed = _json_module.loads(tags)
    except (ValueError, TypeError):
        return None, [], []
    if not isinstance(parsed, list):
        return None, [], []

    static_tags: list[str] = []
    dynamic_tags: list[str] = []
    for tag in parsed:
        if not isinstance(tag, str):
            raise FeedTagFilterError(
                f"tag filter entries must be strings, got {type(tag).__name__}"
            )
        namespace = tag.split(":")[0] if ":" in tag else ""
        if namespace in _STATIC_TAG_NAMESPACES:
            static_tags.append(tag)
        else:
            dynamic_tags.append(tag)

    # Static tags key the process- and Redis-shared candidate base, so they are
    # bounded HERE — the one admission point — rather than letting the identity
    # builder raise deeper in the request (which would surface as a 500).
    if len(static_tags) > _cb_limits.MAX_STATIC_TAGS:
        raise FeedTagFilterError(
            f"tag filter carries more than {_cb_limits.MAX_STATIC_TAGS} static tags "
            f"({len(static_tags)})"
        )
    for tag in static_tags:
        if len(tag) > _cb_limits.MAX_TAG_LENGTH:
            raise FeedTagFilterError(
                f"static tag exceeds {_cb_limits.MAX_TAG_LENGTH} characters "
                f"({len(tag)})"
            )
    return parsed, static_tags, dynamic_tags


FEED_STALE_REFRESH_ENV = "FEED_STALE_REFRESH_ENABLED"
_FEED_STALE_REFRESH_MAX_CONCURRENT = 2
_FEED_STALE_REFRESH_LOCK_TTL_SECONDS = 20
_FEED_STALE_REFRESH_TIMEOUT_SECONDS = 15.0
_STALE_REFRESH_LOG_MODES = {"discover": "discover", "sports": "sports"}
_FEED_STALE_REFRESH_INFLIGHT: set[str] = set()
_FEED_STALE_REFRESH_TASKS: set[asyncio.Task] = set()
_STALE_REFRESH_SESSION_FACTORY: Any = None


def feed_stale_refresh_enabled() -> bool:
    """Rollback kill-switch for anonymous stale_hit background refresh (#13573)."""
    raw = os.environ.get(FEED_STALE_REFRESH_ENV, "1").strip().lower()
    return raw not in {"0", "false", "no", "off"}


def _is_postgres_async_session(db: Any) -> bool:
    if not isinstance(db, AsyncSession):
        return False
    for candidate in (
        db,
        getattr(db, "_session", None),
        getattr(db, "base", None),
        getattr(db, "sync_session", None),
    ):
        bind = getattr(candidate, "bind", None) if candidate is not None else None
        dialect = getattr(bind, "dialect", None)
        if getattr(dialect, "name", None) == "postgresql":
            return True
    return False


def _schedule_anonymous_stale_feed_refresh(
    cache_key: str,
    *,
    request: Request,
    db: Any,
    shared_redis: Any,
    rebuild_kwargs: dict[str, Any],
) -> bool:
    """Schedule a bounded singleflight background rebuild behind anonymous
    ``stale_hit`` / ``page_base_stale_hit`` responses (#13573).
    """
    from app.utils import request_cache as _rc

    if not feed_stale_refresh_enabled() or not cache_key:
        return False
    if cache_key in _FEED_STALE_REFRESH_INFLIGHT:
        return False
    if len(_FEED_STALE_REFRESH_INFLIGHT) >= _FEED_STALE_REFRESH_MAX_CONCURRENT:
        return False

    session_factory = _STALE_REFRESH_SESSION_FACTORY
    if session_factory is None:
        if not _is_postgres_async_session(db):
            return False
        from app.services.database import async_session_maker

        session_factory = async_session_maker

    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return False

    _FEED_STALE_REFRESH_INFLIGHT.add(cache_key)
    kw = dict(rebuild_kwargs)
    tier = "page_base" if cache_key.startswith("feed_cache:pagebase:") else "response"
    mode_label = _STALE_REFRESH_LOG_MODES.get(
        str(kw.get("mode") or "discover").strip().lower(), "other"
    )
    limit_val = int(kw["limit"])
    offset_val = int(kw["offset"])
    has_sport = 1 if kw.get("sport") else 0
    has_category = 1 if kw.get("category") else 0
    has_tags = 1 if kw.get("tags") else 0
    machinery_label = (
        "1"
        if str(kw.get("machinery") or "").strip().lower() in {"1", "true", "yes"}
        else "0"
    )

    async def _run() -> None:
        started_at = time.monotonic()
        outcome = "failed"
        err_type = "none"
        try:
            if shared_redis is not None and callable(getattr(shared_redis, "set", None)):
                lock_res = await _rc.bounded_redis_call(
                    lambda: shared_redis.set(
                        f"{cache_key}:bg_refresh",
                        "1",
                        ex=_FEED_STALE_REFRESH_LOCK_TTL_SECONDS,
                        nx=True,
                    )
                )
                if lock_res.is_failure:
                    outcome = "failed"
                    err_type = "redis_lock_error"
                    return
                if not lock_res.is_ok or not lock_res.value:
                    outcome = "lock_held"
                    return

            bg_request = build_feed_prewarm_request(
                allow_machinery=machinery_label == "1"
            )
            async with session_factory() as bg_db:
                await asyncio.wait_for(
                    get_feed(
                        response=Response(),
                        request=bg_request,
                        limit=kw["limit"],
                        offset=kw["offset"],
                        sport=kw["sport"],
                        category=kw["category"],
                        include_events=kw["include_events"],
                        include_futures=kw["include_futures"],
                        my_teams_only=False,
                        mode=kw["mode"],
                        tags=kw["tags"],
                        event_pct=kw["event_pct"],
                        edition=None,
                        debug=False,
                        debug_ground_truth=False,
                        debug_personalization=False,
                        exclude_reviewed=False,
                        reviewer=None,
                        reviewed_surface=None,
                        machinery=kw["machinery"],
                        secret=None,
                        db=bg_db,
                        user=None,
                    ),
                    timeout=_FEED_STALE_REFRESH_TIMEOUT_SECONDS,
                )
            outcome = "rebuilt"
        except asyncio.TimeoutError:
            outcome = "timed_out"
            err_type = "TimeoutError"
        except Exception as exc:  # noqa: BLE001 — background refresh never escapes
            outcome = "failed"
            err_type = type(exc).__name__
            logger.warning(
                "Feed stale_hit background refresh failed for %s (%s)",
                cache_key,
                err_type,
            )
        finally:
            _FEED_STALE_REFRESH_INFLIGHT.discard(cache_key)
            elapsed_ms = round((time.monotonic() - started_at) * 1000.0, 1)
            logger.info(
                "Feed stale_hit background refresh outcome=%s elapsed_ms=%.1f "
                "tier=%s mode=%s limit=%d offset=%d sport=%d category=%d tags=%d "
                "machinery=%s key=%s err_type=%s",
                outcome,
                elapsed_ms,
                tier,
                mode_label,
                limit_val,
                offset_val,
                has_sport,
                has_category,
                has_tags,
                machinery_label,
                cache_key,
                err_type,
            )

    task = loop.create_task(_run())
    _FEED_STALE_REFRESH_TASKS.add(task)
    task.add_done_callback(_FEED_STALE_REFRESH_TASKS.discard)
    return True


#: Hard Postgres statement bound for ``_load_live_sports_size_scores`` so a
#: slow pregame lookup can never stall ``GET /api/feed`` (#11937, #14094).
LIVE_SPORTS_SIZE_LOOKUP_TIMEOUT_MS = 250
#: Once a live game starts (`commence_time <= now`), its pregame sportsbook
#: count (`captured_at <= commence_time`) is immutable, so repeat Sports builds
#: read it in one Redis MGET instead of re-querying `odds_snapshots` (#14094).
LIVE_SPORTS_PREGAME_CACHE_TTL_SECONDS = 43200
#: Short cache TTL when a started live game resolved to 0 pregame sportsbooks,
#: preventing repeated cold DB scans on every Sports feed build while still
#: allowing late-backfill recovery (#14259).
LIVE_SPORTS_PREGAME_ZERO_CACHE_TTL_SECONDS = 300
#: Hard per-request cap on cold DB pregame-bookmaker misses inside
#: ``_load_live_sports_size_scores`` so a busy 400+ live-game slate drains via
#: <=50-event DB batches under the 250ms statement timeout instead of timing
#: out and scoring 0 live games (#14259).
LIVE_SPORTS_PREGAME_MAX_DB_MISSES_PER_REQUEST = 50
_LIVE_SPORTS_PREGAME_CACHE_PREFIX = "sports_live_pregame_books:v2:"
_LIVE_SPORTS_PREGAME_REDIS_DEADLINE_MS = 50


def _commence_timestamp(value: object) -> int | None:
    """Normalize a datetime or ISO string to UTC epoch seconds, or ``None``."""
    import datetime as _dt_mod

    if value is None:
        return None
    if isinstance(value, _dt_mod.datetime):
        dt = value
    elif isinstance(value, str):
        raw = value.strip()
        if not raw:
            return None
        try:
            dt = _dt_mod.datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    else:
        dt = dt.astimezone(timezone.utc)
    return int(dt.timestamp())


def _live_pregame_cache_key(event_id: int, commence_time: object) -> str | None:
    """Cache key scoped by ``(event_id, commence_ts)`` so rescheduled starts miss (#14094)."""
    if isinstance(commence_time, int) and not isinstance(commence_time, bool):
        ts: int | None = commence_time
    else:
        ts = _commence_timestamp(commence_time)
    if ts is None:
        return None
    return f"{_LIVE_SPORTS_PREGAME_CACHE_PREFIX}{int(event_id)}:{ts}"


async def _read_cached_live_pregame_counts(
    commence_ts_by_id: dict[int, int],
) -> dict[int, int]:
    """Best-effort fail-open batch read of cached started-game pregame counts.

    Accepts non-negative integer counts (>= 0) so both positive pregame counts
    and short-TTL zero counts reuse cache while negative/corrupt entries are ignored.
    """
    keyed_ids: list[tuple[int, str]] = []
    for eid, ts in commence_ts_by_id.items():
        key = _live_pregame_cache_key(eid, ts)
        if key is not None:
            keyed_ids.append((int(eid), key))
    if not keyed_ids:
        return {}
    from app.utils import request_cache as _rc

    try:
        redis = await _rc.get_shared_async_redis()
    except Exception:
        return {}
    if redis is None or not callable(getattr(redis, "mget", None)):
        return {}

    keys = [key for _eid, key in keyed_ids]
    result = await _rc.bounded_redis_call(
        lambda: redis.mget(keys),
        deadline_ms=_LIVE_SPORTS_PREGAME_REDIS_DEADLINE_MS,
    )
    if not result.is_ok or not isinstance(result.value, (list, tuple)):
        return {}
    cached: dict[int, int] = {}
    for (eid, _key), raw in zip(keyed_ids, result.value):
        if raw is None:
            continue
        try:
            text_val = raw.decode() if isinstance(raw, (bytes, bytearray)) else str(raw)
            parsed = int(text_val)
        except (TypeError, ValueError, UnicodeDecodeError):
            continue
        if parsed >= 0:
            cached[eid] = parsed
    return cached


async def _write_cached_live_pregame_counts(
    entries: dict[int, tuple[int, int]],
) -> None:
    """Best-effort fail-open write of non-negative started-game pregame counts."""
    writable: list[tuple[str, str, int]] = []
    for eid, (ts, cnt) in entries.items():
        count_int = int(cnt)
        if count_int < 0:
            continue
        key = _live_pregame_cache_key(eid, ts)
        if key is not None:
            ttl = (
                LIVE_SPORTS_PREGAME_CACHE_TTL_SECONDS
                if count_int > 0
                else LIVE_SPORTS_PREGAME_ZERO_CACHE_TTL_SECONDS
            )
            writable.append((key, str(count_int), ttl))
    if not writable:
        return
    from app.utils import request_cache as _rc

    try:
        redis = await _rc.get_shared_async_redis()
    except Exception:
        return
    if redis is None:
        return

    async def _store() -> None:
        if callable(getattr(redis, "pipeline", None)):
            pipe = redis.pipeline(transaction=False)
            for key, val, ttl in writable:
                pipe.set(
                    key,
                    val,
                    ex=ttl,
                )
            await pipe.execute()
            return
        if callable(getattr(redis, "set", None)):
            for key, val, ttl in writable:
                await redis.set(
                    key,
                    val,
                    ex=ttl,
                )

    await _rc.bounded_redis_call(
        _store,
        deadline_ms=_LIVE_SPORTS_PREGAME_REDIS_DEADLINE_MS,
    )


async def _load_live_sports_size_scores(
    db: AsyncSession,
    feed_items: list[dict],
    *,
    timeout_ms: int = LIVE_SPORTS_SIZE_LOOKUP_TIMEOUT_MS,
) -> dict[int, float]:
    """Compute stored #11937 game size scores for live event cards on Sports 'All'.

    Isolated inside a database savepoint with a strict Postgres
    ``statement_timeout`` and explicit rollback in ``finally`` so:
    1) A failed or timed-out query can NEVER abort the outer session's
       transaction and break ``_attach_feed_venue_settlement`` afterwards.
    2) ``SET LOCAL statement_timeout`` never leaks onto subsequent queries on
       clean exit (gotcha #42 / #7807 savepoint GUC rule).
    """
    from types import SimpleNamespace
    from sqlalchemy import text as sa_text

    now_utc = datetime.now(timezone.utc)
    now_ts = int(now_utc.timestamp())
    live_ids: list[int] = []
    started_feed_commence_ts: dict[int, int] = {}
    seen: set[int] = set()
    for item in feed_items:
        if item.get("type") != "event":
            continue
        data = item.get("data")
        if not isinstance(data, dict):
            continue
        status = str(data.get("status") or "").strip().lower()
        if status not in ("live", "in_progress"):
            continue
        eid = data.get("id")
        if isinstance(eid, int) and not isinstance(eid, bool) and eid not in seen:
            seen.add(eid)
            live_ids.append(eid)
            feed_ts = _commence_timestamp(data.get("commence_time"))
            if feed_ts is not None and feed_ts <= now_ts:
                started_feed_commence_ts[eid] = feed_ts
    if db is None:
        return {}
    if not live_ids:
        logger.info(
            "sports_live_size_lookup path=no_live_events live_count=0 scored=0 cache_hits=0 cache_misses=0 elapsed_ms=0.0"
        )
        return {}

    from app.utils import size_score as _size_score_mod
    from app.utils.size_score import _is_postgres_session

    started = time.monotonic()
    # Read immutable pregame bookmaker counts before opening the DB savepoint so
    # Redis round-trips never extend the Postgres savepoint lifetime (#14094).
    raw_cached_pregame = (
        await _read_cached_live_pregame_counts(started_feed_commence_ts)
        if started_feed_commence_ts
        else {}
    )

    nested = None
    scores: dict[int, float] = {}
    new_pregame_to_cache: dict[int, tuple[int, int]] = {}
    lookup_succeeded = False
    stage = "events_fetch"
    cache_hits = 0
    cache_misses = 0

    try:
        if hasattr(db, "begin_nested"):
            nested = await db.begin_nested()
        if _is_postgres_session(db):
            await db.execute(
                sa_text("SELECT set_config('statement_timeout', CAST(:ms AS text), true)"),
                {"ms": f"{int(timeout_ms)}ms"},
            )
        rows = (
            await db.execute(
                select(
                    Event.id,
                    Event.sport_id,
                    Sport.key.label("sport_key"),
                    Event.home_team_name,
                    Event.away_team_name,
                    Event.win_probability_sources,
                    Event.espn_win_prob_home,
                    Event.commence_time,
                )
                .outerjoin(Sport, Sport.id == Event.sport_id)
                .where(Event.id.in_(live_ids))
            )
        ).all()
        if not rows:
            elapsed_ms = (time.monotonic() - started) * 1000.0
            logger.info(
                "sports_live_size_lookup path=stored_empty live_count=%d scored=0 cache_hits=0 cache_misses=0 elapsed_ms=%.1f",
                len(live_ids),
                elapsed_ms,
            )
            return {}

        db_now_utc = datetime.now(timezone.utc)
        sport_keys_by_id: dict[int, str] = {}
        started_db_ts: dict[int, int] = {}
        events = []
        for r in rows:
            eid = int(r.id)
            if r.sport_id is not None and r.sport_key:
                sport_keys_by_id[int(r.sport_id)] = str(r.sport_key)
            ct = r.commence_time
            if ct is not None:
                ct_utc = ct.replace(tzinfo=timezone.utc) if ct.tzinfo is None else ct
                if ct_utc <= db_now_utc:
                    ts = _commence_timestamp(ct_utc)
                    if ts is not None:
                        started_db_ts[eid] = ts
            events.append(
                SimpleNamespace(
                    id=eid,
                    sport_id=r.sport_id,
                    sport_key=r.sport_key,
                    home_team_name=r.home_team_name,
                    away_team_name=r.away_team_name,
                    win_probability_sources=r.win_probability_sources,
                    espn_win_prob_home=r.espn_win_prob_home,
                    commence_time=r.commence_time,
                )
            )

        usable_cached = {
            eid: cnt
            for eid, cnt in raw_cached_pregame.items()
            if (
                cnt >= 0
                and eid in started_db_ts
                and started_feed_commence_ts.get(eid) == started_db_ts[eid]
            )
        }
        cache_hits = len(usable_cached)
        uncached_events = [ev for ev in events if ev.id not in usable_cached]
        cache_misses = len(uncached_events)
        deferred_ids: set[int] = set()
        if len(uncached_events) > LIVE_SPORTS_PREGAME_MAX_DB_MISSES_PER_REQUEST:
            prioritized_uncached = sorted(
                uncached_events,
                key=lambda ev: (
                    0
                    if (
                        isinstance(ev.win_probability_sources, dict)
                        and "betting" in ev.win_probability_sources
                    )
                    or ev.espn_win_prob_home is not None
                    else 1
                ),
            )
            deferred_ids = {
                ev.id
                for ev in prioritized_uncached[LIVE_SPORTS_PREGAME_MAX_DB_MISSES_PER_REQUEST:]
            }
        lookup_pregame_counts = dict(usable_cached)
        for eid in deferred_ids:
            lookup_pregame_counts[eid] = 0
        resolved_pregame: dict[int, int] = {}

        stage = "size_scores"
        scores = await _size_score_mod.compute_game_size_scores(
            db,
            events,
            sport_keys_by_id=sport_keys_by_id,
            pregame_counts=lookup_pregame_counts or None,
            out_pregame_counts=resolved_pregame,
        )
        new_pregame_to_cache = {
            eid: (started_db_ts[eid], int(cnt))
            for eid, cnt in resolved_pregame.items()
            if (
                eid in started_db_ts
                and eid not in usable_cached
                and eid not in deferred_ids
                and int(cnt) >= 0
            )
        }
        lookup_succeeded = True
    except Exception as exc:
        elapsed_ms = (time.monotonic() - started) * 1000.0
        logger.warning(
            "sports_live_size_lookup path=fallback stage=%s live_count=%d cache_hits=%d cache_misses=%d elapsed_ms=%.1f error=%s",
            stage,
            len(live_ids),
            cache_hits,
            cache_misses,
            elapsed_ms,
            str(exc)[:200],
        )
        return {}
    finally:
        if nested is not None:
            try:
                await nested.rollback()
            except Exception:  # noqa: BLE001 — unwind savepoint GUC + clean any aborted state
                pass

    if lookup_succeeded and new_pregame_to_cache:
        await _write_cached_live_pregame_counts(new_pregame_to_cache)

    elapsed_ms = (time.monotonic() - started) * 1000.0
    logger.info(
        "sports_live_size_lookup path=stored live_count=%d scored=%d cache_hits=%d cache_misses=%d elapsed_ms=%.1f",
        len(live_ids),
        len(scores),
        cache_hits,
        cache_misses,
        elapsed_ms,
    )
    return scores


@router.get("")
async def get_feed(
    response: Response,
    request: Request,
    limit: int = Query(
        200, description="Number of feed items to return", ge=1, le=5000
    ),
    offset: int = Query(0, description="Offset for pagination", ge=0),
    sport: Optional[str] = Query(
        None, description="Filter by sport category (e.g., basketball, football)"
    ),
    category: Optional[str] = Query(
        None,
        description=(
            "Browse one category exactly (the /categories/<slug> surface). "
            "Matches llm_sport_category with equality — unlike `sport`, which is "
            "a substring match — and includes head-to-head matchup markets, "
            "which Discover's curation excludes."
        ),
    ),
    include_events: bool = Query(True, description="Include game events in feed"),
    include_futures: bool = Query(True, description="Include futures markets in feed"),
    my_teams_only: bool = Query(
        False, description="Filter to only the user's followed teams"
    ),
    mode: Optional[str] = Query(
        None,
        description=(
            "Feed mode: 'discover' (default) runs full editorial scoring; "
            "'sports' skips expensive Discover pools and returns events + "
            "top sports futures sorted by tier/volume, 10x faster."
        ),
    ),
    tags: Optional[str] = Query(
        None,
        description='Filter by taxonomy tags (JSON array, e.g., ["sport:basketball"])',
    ),
    event_pct: Optional[float] = Query(
        None,
        description="Override event percentage floor (0.0-1.0). Discover uses 0.15.",
    ),
    edition: Optional[str] = Query(
        None,
        max_length=64,
        description=(
            "T4-B2/#5102 browsing edition. Pass the `edition` token a previous "
            "page returned and this page is served in THAT list's order, with "
            "current prices — so a card does not move or vanish while you "
            "scroll. The reply's `edition_status` says what happened: `pinned`, "
            "`expired` (lease ran out), `superseded` (different build or a "
            "sign-in), or `invalidated` (a pinned card left the feed). Only "
            "`pinned` reorders; the rest serve the current list and the client "
            "should restart from page one rather than merge two orders."
        ),
    ),
    debug: bool = Query(
        False, description="Include admin-only feed quality diagnostics"
    ),
    debug_ground_truth: bool = Query(
        True,
        description=(
            "When debug=true, include slower ground-truth recall diagnostics. "
            "Disable for fast admin labeling/debug-card loads."
        ),
    ),
    debug_personalization: bool = Query(
        False,
        description=(
            "When debug=true, keep authenticated personalization/seen state. "
            "Default debug mode is global for admin labeling."
        ),
    ),
    exclude_reviewed: bool = Query(
        False,
        description=(
            "Admin/debug labeling helper: exclude cards already present in "
            "ranking_judgments for the reviewer/surface."
        ),
    ),
    reviewer: Optional[str] = Query(
        None,
        description="Reviewer key used when exclude_reviewed=true.",
    ),
    reviewed_surface: Optional[str] = Query(
        None,
        description="Optional ranking_judgments surface filter for reviewed exclusion.",
    ),
    machinery: Optional[str] = Query(
        None,
        description=(
            "Ruling 252: A (#12288) — opt in (`machinery=1`) for website and iOS 1.0.7+ "
            "public machinery groupings, or `machinery=preview` (#13097) to include "
            "stage='preview' groupings before public promotion. Omitted by iOS 1.0.6."
        ),
    ),
    secret: Optional[str] = Query(
        None, description="Admin secret for debug diagnostics"
    ),
    db: AsyncSession = Depends(get_db),
    user: Optional[User] = Depends(get_optional_user),
):
    """
    Get a unified ranked feed of interesting events and futures.

    When authenticated, scores are personalized based on:
    - Favorite teams (follow, local, alma_mater, rival relationships)
    - Sport affinities (boost/suppress by sport preference)
    - Pinned items (boosted in feed)
    - Rival schadenfreude (rival losing = extra boost)

    Returns a single list where each item has:
    - type: "event" or "futures"
    - score: 0-100 interestingness (personalized if authenticated)
    - reason: human-readable explanation
    - headline: short label for badges
    - data: full event or futures payload
    - personalized: whether score was personalized (only present if true)
    """
    _started_at = time.perf_counter()
    _previous_at = _started_at
    _timings: list[dict[str, float | str]] = []

    # --- One absolute request deadline (Queue 280 / #1459) ---
    # A single monotonic budget measured from THIS admission timestamp. Every
    # later consumer — the singleflight coalesce wait, cold-compute admission, and
    # the DB-bound futures scoring pass — draws only the time *remaining* under it
    # (never a fresh per-round deadline), so the whole request stays below the 30s
    # Heroku router H12 cutoff. Zero/negative remainder means "no budget": callers
    # must serve bounded last-good / truthful unavailable instead of launching work.
    def _feed_budget_remaining_s() -> float:
        elapsed_ms = (time.perf_counter() - _started_at) * 1000
        return max(0.0, (_rc.FEED_TOTAL_BUDGET_MS - elapsed_ms) / 1000.0)

    # Queue 281 (#1475): the golf-base tier that served this request, surfaced as
    # ONE identity-free provenance value on the observability rail (see the leader
    # finalizer). None until the golf stage runs (skipped / non-leader paths).
    _golf_provenance: str | None = None

    # #2143: which principal-INDEPENDENT build artifacts this request REUSED
    # rather than rebuilt. Fixed allowlisted names only (see
    # `principal_independent_cache.SHARED_ARTIFACT_NAMES`) — surfaced on
    # X-Feed-Shared so the share can be confirmed still working in production
    # without a timing argument.
    _shared_reuse: list[str] = []
    # LAT-P103 (#2143 residual): WHICH tier served the reuse — `local` (this
    # worker built it earlier) or `cross_worker` (another worker built it and
    # this one read it out of Redis). Two different claims: the first was true
    # before this change, only the second closes the residual, and only a header
    # can tell them apart in production without a timing argument.
    _shared_tiers: list[str] = []
    # LAT-P230 (#3144): how old each shared artifact this request consumed already
    # was. Artifact age and response age ADD, and until now only the second term
    # was visible to `feed_response_cache_ttls` — so a live payload could pass a
    # 60s response TTL while carrying 60s-old inputs. This is the missing term;
    # `live_total_age_headroom_s()` is the arithmetic that spends it.
    _shared_origins: list[float] = []
    # #1480 (N-strict): the origins of the shared GAME READINGS only
    # (`STRICT_AGE_NAMESPACES`). Their age is spent on non-live pages too, at
    # the two seams where this build publishes, so a page with no live card
    # stays within the 300 s stale window of the readings it shows.
    _strict_origins: list[float] = []
    # Bind it as this request's ambient sink. The second shared artifact
    # (`canonical_counts`) is resolved three frames down inside `_score_futures`;
    # a contextvar avoids threading a diagnostic through a scoring signature,
    # which is how the stage headers ended up missing from five return paths and
    # had to be re-centralized in Queue 275. Each request runs in its own task
    # and therefore its own context copy, so the binding does not need an
    # explicit reset to stay request-scoped.
    _bind_shared_reuse_sink(_shared_reuse, _shared_tiers, _shared_origins)
    _pic.bind_strict_age_sink(_strict_origins)

    if (debug or exclude_reviewed) and not await _check_admin_auth(secret, request, db):
        _set_feed_timing_header(response, _started_at)
        raise HTTPException(status_code=403, detail="Admin access required")

    # #240 Item 4: server-side Discover default. The native default tab calls
    # GET /api/feed?limit=50 with NO mode/event_pct and was served the RAW,
    # unranked candidate pool (WNBA flood, obscure games, stale 0% cards) —
    # while web/DiscoverView pass event_pct=0.15 and get the full editorial feed.
    # A client must be UNABLE to request an unranked feed: an unparameterized
    # main-feed request now defaults to the same Discover ranking web receives
    # (quality caps, diversity, story caps, personalization, 0% suppression).
    #
    # Guarded so we only touch the MAIN feed request. Content-type-scoped
    # requests are left raw: the sports-mode feed, single-sport/tag/category
    # browses, my-teams, and the events-only backfill (include_futures=false)
    # that feeds the native Live Now / Upcoming sections — demoting/removing its
    # events would empty the live tab (#1091, CLAUDE.md: game events are never
    # capped into an empty tab).
    #
    # #7007 — `category` was the one browse scope missing from that list, and
    # the omission emptied its surface rather than merely re-ranking it. A
    # `/categories/<slug>` request carries no `event_pct`, no `sport` and no
    # `tags`, so it fell through here and was served as Discover: `event_pct`
    # 0.15 opens the branch in `_rank_and_compose`, `_demote_non_exceptional_
    # discover_events` caps every ordinary game at 35, and the noise filter's
    # `< 45` check then deletes it. The cap sits strictly below that floor, so
    # the wipe is arithmetic rather than marginal — no game can outrank any
    # market on a category page. Measured on production 2026-09-18: 67 of 73
    # games dropped, 5 of 7 categories emptied to zero, `/categories/football`
    # serving 0 of 8 on an NFL Friday.
    #
    # The sibling browse is the proof it was never intended: `sport=football`
    # is in this list and serves its 8 events, `category=football` was not and
    # served none — two spellings of one claim disagreeing on identical rows.
    # The adjacent gates already read `category` as a browse (the golf tier at
    # `category not in GOLF_TIER_SPORTS` and the concept tier's
    # `concept_filter_for_category`, both Q472/CERT-542); this is the third and
    # last gate to hear it. A reader who tapped Browse → Football is not a
    # Discover audience — they asked for football.
    if (
        event_pct is None
        and (mode or "").lower() != "sports"
        and sport is None
        and category is None
        and tags is None
        and not my_teams_only
        and include_events
        and include_futures
    ):
        event_pct = 0.15
        if mode is None:
            mode = "discover"

    session_id = _session_id_from_request(request)
    # LAT-P001: internal pre-warm marker. Read from the ASGI *scope*, never from a
    # header or query param, so it is unreachable from HTTP — an outside caller
    # cannot force cold rebuilds (that would be a free DoS lever on the most
    # expensive endpoint we have). Only the in-process beat, which constructs its
    # own Request, can set it.
    _prewarm_rebuild = bool(
        getattr(request, "scope", None) and request.scope.get(FEED_PREWARM_SCOPE_KEY)
    )

    async def _finish_feed_payload(payload: dict) -> dict:
        if not payload.get("items"):
            return payload
        from app.routes.title_feed_projection import (
            project_registered_futures_cards,
            project_super_bowl_card,
        )

        items = await project_registered_futures_cards(payload["items"])
        if (mode or "").lower() == "sports":
            wait_seconds = min(5.0, _feed_budget_remaining_s()) if _prewarm_rebuild else 0.0
            items = await project_super_bowl_card(items, db, wait_seconds=wait_seconds)
        return {**payload, "items": items} if items is not payload["items"] else payload

    # --- LAT-P271 (#2143): the warm rail refreshes its inputs, it does not
    # inherit them -------------------------------------------------------------
    #
    # This request is the warmer's own rebuild, and what it publishes has to
    # outlive the gap to the next one. Page one does (the rail does not spend the
    # artifact age on it, #3841); the PAGE BASE published further down does spend
    # it, so a build assembled from one-cycle-old shared artifacts hands page two
    # a base with less life than the period that is meant to replace it. Measured
    # on production: `artifact_age_s: 31.3` against a 60 s ceiling, so 28.7 s of
    # base life under a 30 s period — and two of ten `offset=100` probes paid a
    # full ~2 s cold build while page one stayed warm.
    #
    # 🔴 A BOUND ON THE READ, NEVER A DELETION. The refused artifact stays in
    # both tiers and stays valid for every request that is not this one; this
    # build simply rebuilds it and republishes it on its normal TTL, so the
    # sibling shapes later in the same pass consume the YOUNGER one. Spelling it
    # as `drop_entries_older_than` — the shape the over-ceiling path uses — would
    # invalidate the artifact fleet-wide every 30 s and turn a refresh into a
    # herd on the most expensive endpoint we have.
    #
    # Request-scoped by the same argument as the reuse sinks above: each request
    # runs in its own task and therefore its own context copy.
    if _prewarm_rebuild:
        _pic.bind_max_shared_age(warm_rail_max_shared_artifact_age_s())
    debug_global = debug and not debug_personalization and not my_teams_only
    feed_user = None if debug_global else user
    feed_session_id = None if debug_global else session_id
    # --- Redis response cache (anon 60s, auth/session 5s, my_teams 30s) ---
    # Queue 271 (#1459/#1197): reads go through the process-SHARED async client +
    # a hard-bounded op (no per-request pool churn, no unbounded await). A Redis
    # *failure* (stall/connect error) serves a process-local last-good payload
    # instead of forcing a cold recompute, so a Redis blip can never turn into a
    # cold-compute miss-storm. Malformed cache is treated as a typed miss, never a
    # crash. See app/utils/request_cache.py + the C55 contract.
    from app.utils import request_cache as _rc

    _cache_key = None
    _cache_shape = None

    # --- T4-B2 / #5102: the browsing edition ---------------------------------
    # Normalized ONCE, here, so every downstream test is `if _edition_request`
    # and an empty `?edition=` can never be mistaken for a pin request. The
    # policy fingerprint binds a pin to the build it was minted from AND to the
    # principal — a sign-in changes it, which is the design's "auth change = new
    # edition" and is why this is derived where the principal is already known.
    _edition_request = (edition or "").strip() or None
    _edition_status = None

    # --- #5105: the seated opening ---------------------------------------------
    # ONE policy value drives the cache shape (response, shared and page-base
    # keys) AND the edition fingerprint, so a seated page, base and manifest name
    # one list. ONE request clock serves the lease and every lifecycle judgement
    # — on the build, the page base and a coalesced waiter alike — because a
    # dated tournament crosses its start with every card field unchanged.
    _opening_seating = _feed_opening_seating_policy(
        mode=mode,
        sport=sport,
        category=category,
        tags=tags,
        my_teams_only=my_teams_only,
        include_events=include_events,
        include_futures=include_futures,
    )
    _request_now = _feed_request_clock() if _opening_seating else None

    def _edition_policy_for(principal):
        return edition_policy_fingerprint(
            sport=sport,
            limit=limit,
            include_events=include_events,
            include_futures=include_futures,
            tags=tags,
            event_pct=event_pct,
            my_teams_only=my_teams_only,
            mode=mode,
            category=category,
            principal=principal,
            opening_seating=_opening_seating,
        )

    _edition_policy = _edition_policy_for(
        f"u:{feed_user.id}"
        if feed_user
        else (f"s:{feed_session_id}" if feed_session_id else None)
    )

    async def _read_edition_manifest():
        """The requested edition's ordered membership, or ``None``.

        Fails closed on absolutely everything — no Redis, a bounded-call
        timeout, a malformed blob — because the failure mode of a pin is
        "serve the current list and say `expired`", which is exactly today's
        behaviour plus one honest field. A pin must never be able to turn a
        feed read into an error (gotcha #39: the call is bounded).
        """
        if not _edition_request or _shared_redis is None:
            return None
        try:
            raw = await _rc.bounded_redis_call(
                lambda: _shared_redis.get(
                    edition_manifest_cache_key(
                        token=_edition_request, policy=_edition_policy
                    )
                )
            )
        except Exception:
            return None
        value = getattr(raw, "value", raw)
        if not value:
            return None
        return _safe_cache_payload(value)

    # Session/user feeds change as impressions are recorded. Keep anonymous
    # no-session cache warmer, but make per-session Discover refreshes respond
    # quickly to "already seen" suppression.
    _cache_ttl = feed_response_cache_ttl(
        my_teams_only=my_teams_only,
        identified=bool(feed_user or feed_session_id),
    )
    _shared_redis = None
    _cache_status = "disabled"

    def _safe_cache_payload(raw):
        try:
            value = _json_module.loads(raw)
        except Exception:
            return None
        return value if isinstance(value, dict) else None

    def _live_ttls(payload, *, oldest_artifact_age_s=None, strict_artifact_age_s=0.0):
        """#2216: the ``(fresh, stale)`` TTLs THIS payload actually earns.

        ``_cache_ttl`` above is the principal's baseline and is computed before
        a payload exists, which is exactly why the live bug could not be fixed
        there: the route cannot know a page holds an in-progress game until it
        has the page. So liveness is re-derived from the payload at every point
        the TTL is used — the same shape as the detail route storing
        ``event.status`` beside its cached response.

        ``oldest_artifact_age_s`` (CERT-1864) is the age the payload has already
        spent. The publish seam passes it explicitly because it decides whether
        the payload may be served AT ALL from one reading of the age and must
        spend that same reading on the TTLs, or the decision and the number
        stamped on the response come from two different instants — which is how
        a payload judged to have 1 second of headroom gets published with a
        zero-second TTL.

        🔴 #4013: WHEN IT IS NOT PASSED, THE PAYLOAD'S OWN ORIGIN ANSWERS —
        NOT THE SINK. A payload SERVED FROM A PRIOR BUILD carries its own age,
        and this request's artifact sink knows nothing about it: on every read
        tier the sink has consumed nothing, so it answers 0.0 and hands a page
        that is already most of a minute old a brand-new full-length window.
        That is not hypothetical. It was measured on production 2026-09-08:
        the LAT-P089 inert share below republished a `shared_hit` whose content
        was already 19.5s old under the private key with `stale_ttl=60`, and the
        returning visitor read that mirror at 61.1s and 73.5s of content age
        against a 60s ceiling — the whole of #4013.

        The default is the safe answer rather than a thing nine call sites must
        each remember, on the same reasoning that backdates `built_at` at one
        origin instead of threading a parallel age field through every hop: a
        tier added later inherits the bound instead of having to know about it.
        The sink remains the fallback for a payload with NO origin — a
        pre-CERT-409 entry, or one whose `cache` block was deliberately stripped
        (the page base) — which is exactly the pre-#4013 behaviour, so an
        unknown age is no weaker than it was and never stronger.
        """
        if oldest_artifact_age_s is None:
            _own_origin = _payload_built_at(payload)
            oldest_artifact_age_s = (
                max(0.0, time.time() - _own_origin)
                if isinstance(_own_origin, (int, float))
                else _pic.oldest_consumed_artifact_age_s(_shared_origins)
            )
        return feed_response_cache_ttls(
            my_teams_only=my_teams_only,
            identified=bool(feed_user or feed_session_id),
            live=payload_contains_live_event(payload),
            # LAT-P230: the age the payload's INPUTS had already spent.
            oldest_artifact_age_s=oldest_artifact_age_s,
            # #1480: passed only by the build seam that consumed them.
            strict_artifact_age_s=strict_artifact_age_s,
            live_stale_ceiling_s=live_stale_ceiling_seconds(payload),
        )

    def _payload_built_at(payload):
        """The epoch this payload's CONTENT was computed, if it says (CERT-409).

        Returns ``None`` for a payload published before this field existed — a
        rollout window and a legitimate unknown. ``None`` makes
        ``remember_last_good`` fall back to read-time, which is the pre-fix
        behaviour: the ceiling is no weaker than it was for those, and becomes
        exact as soon as the entry is rebuilt (60s for a live page).
        """
        if not isinstance(payload, dict):
            return None
        cache_meta = payload.get("cache")
        if not isinstance(cache_meta, dict):
            return None
        built_at = cache_meta.get("built_at")
        return built_at if isinstance(built_at, (int, float)) else None

    def _live_ceiling_already_spent(payload, built_at):
        """#4013: has this LIVE payload already spent the whole live ceiling?

        The write side computes a TTL and trusts Redis to expire the entry on
        time. That is one number bounding another number computed elsewhere,
        which is the shape this file already names as the #2236 defect — so the
        ceiling gets a second, independent enforcement at the point of SERVE,
        where the only inputs are the payload in hand and the clock.

        It is a backstop and is expected never to fire once the TTLs above are
        right. It exists because the TTL is only as good as the last hop that
        remembered to derive it, and the entry it protects against is the one
        already sitting in Redis when a fix deploys — up to a full ceiling of
        over-long private mirrors that no code change can retroactively shorten.

        `None` for `built_at` does NOT refuse. A payload with no origin is a
        pre-CERT-409 entry or a legitimate unknown, and refusing on an unknown
        would trade a page that is probably fine for a guaranteed cold build.
        Non-live payloads are untouched: this is the LIVE ceiling, and a page of
        futures is allowed to be older than a page holding an in-progress score.
        """
        if not isinstance(built_at, (int, float)):
            return False
        if not payload_contains_live_event(payload):
            return False
        return (time.time() - built_at) >= live_stale_ceiling_seconds(payload)

    def _live_bounded_last_good(key):
        """Process-local last-good, with the live ceiling applied (#2216).

        Unbounded last-good is defensible for a page of futures and is not
        defensible for an in-progress score, so a LIVE payload past
        ``FEED_LAST_GOOD_MAX_AGE_LIVE_SECONDS`` is refused and the caller falls
        through to a real build. Liveness has to be read off the payload BEFORE
        the age bound can be chosen, which is why this recalls twice rather
        than passing ``max_age_s`` on the first call — two dict lookups, no I/O.

        #5105: a SEATED request admits no last-good. It is one offset's page,
        and a page proves neither that its opening is still compliant at this
        request's clock nor what the current replacement would be. Each caller
        then takes its existing no-last-good branch (build, or a truthful
        `unavailable` the client answers by keeping its accepted deck).
        """
        if _opening_seating:
            return None
        lg = _rc.recall_last_good(key)
        if isinstance(lg, dict) and payload_contains_live_event(lg):
            _lg_max_age_s = (
                FEED_RESPONSE_STALE_TTL_LIVE_GROUPING_ONLY_SECONDS
                if payload_is_live_only_via_grouping(lg)
                else FEED_LAST_GOOD_MAX_AGE_LIVE_SECONDS
            )
            lg = _rc.recall_last_good(key, max_age_s=_lg_max_age_s)
        return lg

    def _identity_anonymous_base_key():
        """#11259: the page base key for a waiter that is anonymous by IDENTITY.

        A waiter returns before the personalization context is loaded, so it
        cannot ask the base's own question (``ctx == PersonalizationContext()``).
        A request with no user and no session always loads exactly that empty
        context (LAT-P113), so for it the answer is already known. Any other
        waiter gets ``None`` and keeps its existing terminal. Same exclusion as
        the base read below; ``test_feed_shared_last_good_11259.py`` pins that a
        waiter and its leader name the same key.
        """
        if (
            _cache_shape is None
            or my_teams_only
            or feed_user is not None
            or feed_session_id
            or not feed_page_base_enabled()
        ):
            return None
        return feed_page_base_cache_key(
            **{
                k: v
                for k, v in _cache_shape.items()
                if k not in ("offset", "edition", "machinery")
            }
        )

    _opening_reader_kind = (
        "prewarm"
        if _prewarm_rebuild
        else (
            "user"
            if feed_user is not None
            else ("session" if feed_session_id else "anonymous")
        )
    )
    _opening_log_shape = _declared_opening_request_shape(
        mode=mode,
        event_pct=event_pct,
        limit=limit,
        offset=offset,
        edition_requested=bool(_edition_request),
    )

    async def _serve_shared_last_good(base_key, reason, *, singleflight, **finalize):
        """#11259: the base's durable copy, served as THIS page, or ``None``.

        Read only by a terminal that would otherwise serve ``unavailable`` —
        never as a read tier — after process-local last-good came up empty.
        The copy is the base's own body, so it is rendered exactly as the
        page-base read tier renders a base: sliced, or — for a SEATED request —
        composed at THIS request's clock first. #5105 refuses an offset page
        because a page cannot prove its opening still holds; a full deck
        composed now can, which is why the base tier may serve seated readers
        and so may this. ``None`` (the caller keeps its existing terminal) for:
        a request that is not the anonymous build, the warmer (it must
        genuinely build, LAT-P001), an unseated pinned request, a deck the
        composer will not vouch for, any Redis failure, and any copy
        ``base_from_last_good`` refuses. No DB work: the session may be the one
        a deadline cancelled. Not remembered process-locally either: that store
        has no age bound for a page without a live game, and this copy's must
        hold.
        """
        if (
            not base_key
            or _shared_redis is None
            or _prewarm_rebuild
            or (_edition_request and not _opening_seating)
        ):
            return None
        _read_at = time.perf_counter()
        try:
            raw = await _rc.bounded_redis_call(
                lambda: _shared_redis.get(feed_page_base_last_good_key(base_key))
            )
        except Exception:
            return None
        if not getattr(raw, "is_ok", False):
            return None
        _now = time.time()
        base, origin = base_from_last_good(raw.value, now=_now)
        if base is None:
            return None
        if _opening_seating:
            _lg_opening = compose_opening_edition(
                base["items"],
                await _read_edition_manifest() if _edition_request else None,
                requested_token=_edition_request,
                requested_policy=_edition_policy,
                now=_request_now,
            )
            _log_opening_outcome(
                _lg_opening,
                path="shared_copy",
                input_count=len(base["items"]),
                request_now=_request_now,
                request_shape=_opening_log_shape,
                reader_kind=_opening_reader_kind,
                request_obj=request,
            )
            if not _lg_opening.usable:
                return None
            page = render_feed_page_from_base(
                {**base, "items": _lg_opening.items, "total": len(_lg_opening.items)},
                limit=limit,
                offset=offset,
            )
            if page is None:
                return None
            _apply_opening_envelope(
                page, _lg_opening, requested=bool(_edition_request)
            )
        else:
            page = render_feed_page_from_base(base, limit=limit, offset=offset)
            if page is None:
                return None
        _record_feed_timing(_timings, _started_at, _read_at, "cache_shared_last_good")
        _fresh_ttl, _stale_ttl = _live_ttls(
            page, oldest_artifact_age_s=max(0.0, _now - origin)
        )
        page["cache"] = build_feed_cache_metadata(
            "last_good",
            ttl_seconds=_fresh_ttl,
            stale_ttl_seconds=_stale_ttl,
            reason=reason,
            live=payload_contains_live_event(page),
            built_at=origin,
        )
        _finalize_feed_response(
            response,
            cache_status="last_good",
            singleflight=singleflight,
            timings=_timings,
            started_at=_started_at,
            counts=_feed_obs_counts(
                page.get("items"),
                total=page.get("total", 0),
                returned=len(page.get("items") or []),
            ),
            **finalize,
        )
        return await _finish_feed_payload(sanitize_feed_response_images(page))

    def _opening_refusal(reason, *, singleflight="none"):
        """#5105: the seated route's truthful availability refusal.

        Served when no compliant deck can be shown at this request's clock —
        the current full deck is unsupported by opening seating, or a coalesced
        page cannot be confirmed. It is the existing `unavailable` shape, so a
        client keeps the deck it already accepted (`decideFeedPage`) rather than
        painting a noncompliant opening or a blank one. Nothing is published.
        """
        _finalize_feed_response(
            response,
            cache_status="unavailable",
            singleflight=singleflight,
            timings=_timings,
            started_at=_started_at,
            counts=_feed_obs_counts([], total=0, returned=0),
        )
        return {
            "items": [],
            "total": 0,
            "limit": limit,
            "offset": offset,
            "has_more": False,
            "cache": build_feed_cache_metadata(
                "unavailable",
                ttl_seconds=0,
                stale_ttl_seconds=0,
                reason=reason,
            ),
        }

    async def _admit_coalesced_opening(leader_payload):
        """#5105: may a SEATED waiter serve its leader's page? A copy or ``None``.

        The leader composed at ITS clock; this waiter's clock is later. Same key
        means same principal, offset and requested edition, so re-composing the
        leader's raw full deck at this waiter's clock — under the policy the
        leader resolved — reproduces the leader's page exactly when the outcome
        (usable, token, boundary, status) is unchanged. Any difference, or a
        payload without the deck, is refused: a waiter never builds.
        """
        carried = leader_payload.get(_OPENING_LEADER_DECK_KEY)
        if not isinstance(carried, dict) or not isinstance(carried.get("items"), list):
            return None
        nonlocal _edition_policy
        _edition_policy = carried.get("policy") or _edition_policy
        outcome = compose_opening_edition(
            carried["items"],
            await _read_edition_manifest() if _edition_request else None,
            requested_token=_edition_request,
            requested_policy=_edition_policy,
            now=_request_now,
        )
        _log_opening_outcome(
            outcome,
            path="waiting_request",
            input_count=len(carried["items"]),
            request_now=_request_now,
            request_shape=_opening_log_shape,
            reader_kind=_opening_reader_kind,
            request_obj=request,
        )
        if not (
            outcome.usable
            and outcome.token == leader_payload.get(FEED_EDITION_FIELD)
            and outcome.continuation_start == leader_payload.get("continuation_start")
            and (outcome.edition_status if _edition_request else None)
            == leader_payload.get(FEED_EDITION_STATUS_FIELD)
        ):
            return None
        admitted = dict(leader_payload)
        admitted.pop(_OPENING_LEADER_DECK_KEY, None)
        return admitted

    # Q467: both checks are BEFORE the cache read, so a refused request never
    # mints a cache entry.
    if category is not None:
        # Bounded for the same reason a static tag is (`MAX_TAG_LENGTH`): the
        # category is a cache-key input, and an unbounded one is unbounded key
        # cardinality on a Redis instance shared with the Celery broker.
        if len(category) > _cb_limits.MAX_TAG_LENGTH:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"category exceeds {_cb_limits.MAX_TAG_LENGTH} characters "
                    f"({len(category)})"
                ),
            )
        if mode == "sports":
            # Sports mode takes a different, faster futures path that has no
            # category filter. Serving it would answer a category browse with
            # the whole sports feed under that category's heading — a wrong
            # answer wearing a 200, which is worse than a refusal.
            raise HTTPException(
                status_code=400,
                detail="category is not supported with mode=sports",
            )

    from app.utils.feed_collections import (
        FINGERPRINT_UNAVAILABLE,
        add_feed_collections,
        feed_collections_cache_fingerprint,
        feed_collections_enabled,
    )

    _collections_enabled = feed_collections_enabled(
        mode=mode,
        include_events=include_events,
        include_futures=include_futures,
        my_teams_only=my_teams_only,
        debug=debug or exclude_reviewed,
    )
    # Publication/revocation is live authority. A collection-bearing page is
    # cached ONLY under the publication state it was built from (#10003): the
    # fingerprint joins the cache shape, so every tier keyed from it —
    # response, stale, last-good, page base, the LAT-P089 shared key — misses
    # within five seconds of a hub publication or membership change. Under
    # #13350 (`325: B`), a slow or failing fingerprint read falls back to LKG
    # and never switches the Discover cache off (`unverified` isolated key if no
    # LKG exists yet). Flag-off requests pass None and keep byte-identical keys.
    _collections_fingerprint = None
    if _collections_enabled and not debug and not exclude_reviewed:
        _collections_fingerprint = await feed_collections_cache_fingerprint(
            db, max_age_seconds=0.0 if _prewarm_rebuild else 5.0
        )
    # #9925: a theme card's `collection_ref` is publication-bound the same way.
    # The published themes join the same key part (unchanged while none is
    # published) and are what the build checks each target's revision against.
    # None = could not tell: no unverified links are emitted, and under #13350
    # the feed cache stays active under an isolated `unverified` key until read
    # recovery. The read runs on its own session and bounded by the remaining budget.
    from app.utils.theme_collection_ref import (
        attach_theme_collection_refs,
        compose_collections_fingerprint,
        read_published_themes,
        theme_collection_refs_enabled,
    )

    _theme_refs_enabled = theme_collection_refs_enabled(
        mode=mode, include_futures=include_futures
    )
    _published_themes = None
    if _theme_refs_enabled:
        _published_themes = await read_published_themes(
            max_age_seconds=0.0 if _prewarm_rebuild else 5.0,
            budget_seconds=_feed_budget_remaining_s(),
        )
    _machinery_raw = (
        str(machinery).strip().lower()
        if isinstance(machinery, (str, int))
        else ""
    )
    _allow_stale_refresh_machinery = bool(
        getattr(request, "scope", None)
        and request.scope.get(FEED_STALE_REFRESH_ALLOW_MACHINERY_SCOPE_KEY)
    )
    _include_machinery_preview = _machinery_raw == "preview" and not _prewarm_rebuild
    _include_machinery_feed = _include_machinery_preview or (
        _machinery_raw in {"1", "true", "yes"}
        and (not _prewarm_rebuild or _allow_stale_refresh_machinery)
    )
    _machinery_cache_mode: bool | str = (
        "preview" if _include_machinery_preview else _include_machinery_feed
    )
    if not debug and not exclude_reviewed:
        _cache_status = "miss"
        _effective_collections_fp = (
            _collections_fingerprint
            if _collections_fingerprint is not None
            else (FINGERPRINT_UNAVAILABLE if _collections_enabled else None)
        )
        _collections_key = compose_collections_fingerprint(
            _effective_collections_fp,
            _published_themes,
            theme_unavailable=(_theme_refs_enabled and _published_themes is None),
        )
        # LAT-P089: the request SHAPE, held once. The private key and the
        # principal-independent key differ only in the principal, so deriving
        # both from one dict is what stops them drifting apart — the same class
        # of silent defect LAT-P001 closed between the route and the warmer.
        from app.utils.discover_fun_tags import is_discover_fun_admission_enabled

        _fun_admission_enabled = bool(
            not category
            and not sport
            and not tags
            and not my_teams_only
            and (mode or "discover") == "discover"
            and is_discover_fun_admission_enabled()
        )
        _cache_shape = dict(
            sport=sport,
            limit=limit,
            offset=offset,
            include_events=include_events,
            include_futures=include_futures,
            tags=tags,
            event_pct=event_pct,
            my_teams_only=my_teams_only,
            mode=mode,
            category=category,
            edition=_edition_request,
            collections=_collections_key,
            opening_seating=_opening_seating,
            machinery=_machinery_cache_mode,
            fun_admission=_fun_admission_enabled,
        )
        # LAT-P001: shared key builder — the pre-warm beat writes through the
        # SAME function, so a warmed key can never drift from the read key.
        _cache_key = feed_response_cache_key(
            user_id=feed_user.id if feed_user else None,
            session_id=feed_session_id,
            **_cache_shape,
        )
        if _prewarm_rebuild:
            # Hand the RESOLVED key back to the in-process warmer. The warmer
            # publishes under exactly the key this request derived — after the
            # server-side Discover defaulting above has already rewritten
            # event_pct/mode — so a warmed key cannot drift from the read key even
            # if that defaulting changes later.
            request.scope[FEED_PREWARM_KEY_SCOPE_KEY] = _cache_key
        try:
            _shared_redis = await _rc.get_shared_async_redis()
            # LAT-P001: the pre-warm beat must actually BUILD. Going through the
            # normal read would short-circuit on the 300s :stale mirror and return
            # without rebuilding — the warmer would re-publish the same ageing
            # payload forever and never refresh it, which looks identical from the
            # outside to a warmer that works. So the warmer skips only the READ; the
            # publication below is unchanged. This also means live traffic keeps
            # being served the existing fresh/stale entry at ~15ms while the rebuild
            # runs underneath it, instead of being exposed to a cold window.
            #
            # #5105: a SEATED request does not admit the per-offset tiers either.
            # An offset page is a window cut from a deck composed at an earlier
            # clock; it cannot show the opening is still compliant now (a dated
            # tournament crosses its start with unchanged fields) nor carry the
            # full deck a replacement must be composed from. Treated as a clean
            # miss, so it continues to the full-deck page base or a build.
            if _prewarm_rebuild:
                _fresh, _stale = _rc.RedisResult(_rc.MISS), _rc.RedisResult(_rc.MISS)
            elif _opening_seating:
                _fresh, _stale = _rc.RedisResult(_rc.MISS), _rc.RedisResult(_rc.MISS)
            else:
                _fresh, _stale = await _read_feed_cache_pair(_shared_redis, _cache_key)
            if _fresh.is_ok:
                payload = _safe_cache_payload(_fresh.value)
                # CERT-409 [P1]: read provenance BEFORE the metadata below
                # overwrites it, and re-emit it, so the age survives both
                # this hop and any later republication.
                _hit_built_at = _payload_built_at(payload)
                # #4013: a live entry that has already spent the ceiling is not
                # served from this tier. Falling through is cheap and does NOT
                # mean a cold build — the LAT-P089 share below reads the shared
                # entry, which the warm rail keeps under the ceiling, so the
                # ordinary outcome is a `shared_hit` with FRESHER content than
                # the entry just refused. Only a reader whose shared entry is
                # also gone pays a build, which is what #2216 asks for.
                if payload is not None and _live_ceiling_already_spent(
                    payload, _hit_built_at
                ):
                    payload = None
                if payload is not None:
                    _rc.remember_last_good(
                        _cache_key, payload, built_at=_hit_built_at
                    )
                    _hit_live = payload_contains_live_event(payload)
                    _hit_fresh_ttl, _hit_stale_ttl = _live_ttls(payload)
                    payload["cache"] = build_feed_cache_metadata(
                        "hit",
                        ttl_seconds=_hit_fresh_ttl,
                        stale_ttl_seconds=_hit_stale_ttl,
                        live=_hit_live,
                        built_at=_hit_built_at,
                    )
                    _previous_at = _record_feed_timing(
                        _timings, _started_at, _previous_at, "cache_hit"
                    )
                    _finalize_feed_response(
                        response,
                        cache_status="hit",
                        singleflight="none",
                        timings=_timings,
                        started_at=_started_at,
                        counts=_feed_obs_counts(
                            payload.get("items"),
                            total=payload.get("total", 0),
                            returned=len(payload.get("items") or []),
                        ),
                    )
                    return await _finish_feed_payload(sanitize_feed_response_images(payload))
                # Malformed fresh value → typed miss; fall through to stale/build.
            # Stale fallback: serve old data if primary cache expired.
            if _stale.is_ok:
                payload = _safe_cache_payload(_stale.value)
                _stale_built_at = _payload_built_at(payload)
                # #4013, and this is the tier the breach was MEASURED on: the
                # private `:stale` mirror served content at 61.1s and 73.5s
                # against a 60s ceiling on production 2026-09-08. Same
                # fall-through as the fresh tier above.
                if payload is not None and _live_ceiling_already_spent(
                    payload, _stale_built_at
                ):
                    payload = None
                if payload is not None:
                    _rc.remember_last_good(
                        _cache_key, payload, built_at=_stale_built_at
                    )
                    _stale_live = payload_contains_live_event(payload)
                    _stale_fresh_ttl, _stale_stale_ttl = _live_ttls(payload)
                    payload["cache"] = build_feed_cache_metadata(
                        "stale_hit",
                        ttl_seconds=_stale_fresh_ttl,
                        stale_ttl_seconds=_stale_stale_ttl,
                        live=_stale_live,
                        built_at=_stale_built_at,
                    )
                    _previous_at = _record_feed_timing(
                        _timings, _started_at, _previous_at, "cache_stale_hit"
                    )
                    _finalize_feed_response(
                        response,
                        cache_status="stale_hit",
                        singleflight="none",
                        timings=_timings,
                        started_at=_started_at,
                        counts=_feed_obs_counts(
                            payload.get("items"),
                            total=payload.get("total", 0),
                            returned=len(payload.get("items") or []),
                        ),
                    )
                    if (
                        feed_user is None
                        and feed_session_id is None
                        and not _prewarm_rebuild
                        and not my_teams_only
                        and not _edition_request
                        and not _include_machinery_preview
                        and not debug
                        and not exclude_reviewed
                    ):
                        _schedule_anonymous_stale_feed_refresh(
                            _cache_key,
                            request=request,
                            db=db,
                            shared_redis=_shared_redis,
                            rebuild_kwargs={
                                "limit": limit,
                                "offset": offset,
                                "sport": sport,
                                "category": category,
                                "include_events": include_events,
                                "include_futures": include_futures,
                                "mode": mode,
                                "tags": tags,
                                "event_pct": event_pct,
                                "machinery": machinery,
                            },
                        )
                    return await _finish_feed_payload(sanitize_feed_response_images(payload))
            if _fresh.is_failure or _stale.is_failure:
                # Redis stalled/errored (NOT a clean miss). Serve process-local
                # last-good before paying a cold compute — a Redis blip must not
                # become a stampede of cold builds (the #1459 driver).
                _cache_status = "error"
                _lg = _live_bounded_last_good(_cache_key)
                if isinstance(_lg, dict):
                    out = dict(_lg)
                    _lg_fresh_ttl, _lg_stale_ttl = _live_ttls(_lg)
                    out["cache"] = build_feed_cache_metadata(
                        "last_good",
                        ttl_seconds=_lg_fresh_ttl,
                        stale_ttl_seconds=_lg_stale_ttl,
                        reason="redis_unavailable",
                        live=payload_contains_live_event(_lg),
                    )
                    _previous_at = _record_feed_timing(
                        _timings, _started_at, _previous_at, "cache_last_good"
                    )
                    _finalize_feed_response(
                        response,
                        cache_status="last_good",
                        singleflight="none",
                        timings=_timings,
                        started_at=_started_at,
                        counts=_feed_obs_counts(
                            out.get("items"),
                            total=out.get("total", 0),
                            returned=len(out.get("items") or []),
                        ),
                    )
                    return await _finish_feed_payload(sanitize_feed_response_images(out))
        except Exception:
            _cache_status = "error"
            _lg = _live_bounded_last_good(_cache_key)
            if isinstance(_lg, dict):
                out = dict(_lg)
                _lg_fresh_ttl, _lg_stale_ttl = _live_ttls(_lg)
                out["cache"] = build_feed_cache_metadata(
                    "last_good",
                    ttl_seconds=_lg_fresh_ttl,
                    stale_ttl_seconds=_lg_stale_ttl,
                    reason="redis_unavailable",
                    live=payload_contains_live_event(_lg),
                )
                _finalize_feed_response(
                    response,
                    cache_status="last_good",
                    singleflight="none",
                    timings=_timings,
                    started_at=_started_at,
                    counts=_feed_obs_counts(
                        out.get("items"),
                        total=out.get("total", 0),
                        returned=len(out.get("items") or []),
                    ),
                )
                return await _finish_feed_payload(sanitize_feed_response_images(out))
    elif debug:
        _cache_status = "disabled_debug"
    elif exclude_reviewed:
        _cache_status = "disabled_reviewed_filter"

    # #5105: a seated build scores and composes at the ONE request clock.
    now = _request_now if _opening_seating else datetime.now(timezone.utc)

    # Parse tag filter — static tags (SQL-pushable) key the shared candidate
    # base; dynamic tags (status, signal, timing, ei, importance) are filtered
    # inline per request.
    try:
        tag_filter, static_tag_filter, dynamic_tag_filter = _split_tag_filter(tags)
    except FeedTagFilterError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    # my_teams_only requires authentication
    if my_teams_only and not feed_user:
        # Observability only: cache_status=None keeps X-Feed-Cache byte-for-byte
        # unset on this empty early return (it never set it), while still
        # reporting an honest empty coverage + singleflight=none.
        _finalize_feed_response(
            response,
            cache_status=None,
            singleflight="none",
            timings=_timings,
            started_at=_started_at,
            counts=_feed_obs_counts([], total=0, returned=0),
        )
        return {
            "items": [],
            "total": 0,
            "limit": limit,
            "offset": offset,
            "has_more": False,
            "my_teams_only": True,
            "requires_auth": True,
        }

    # --- Singleflight: coalesce identical concurrent cold builds (Queue 271) ---
    # Only ONE cold build runs per cache key per process; other identical requests
    # await the leader's payload instead of each paying the full multi-second
    # compute. This is what stops the concurrent-cold-build stampede that tips
    # /api/feed over the 30s router cutoff (#1459). Per-process (not a Redis lock)
    # so it works even while Redis is the thing that is flaky (#1197).
    #
    # Single-owner invariant (Queue 280): a live leader is the SOLE owner of its
    # key. A waiter coalesces onto the leader within the time remaining under the
    # one absolute request budget; if that budget runs out before the leader
    # finishes, the waiter serves bounded last-good or the truthful degraded
    # response — it NEVER displaces the still-running leader or starts a second
    # build (that stampede duplicated the expensive DB/futures pass). The slot
    # self-heals for the next request once the leader resolves/clears it.
    _sf_future = None
    _is_build_leader = False
    if _cache_key and _cache_status in ("miss", "error"):
        _is_build_leader, _sf_future = _rc.begin_build(_cache_key)
        if not _is_build_leader:
            _coalesced = None
            _wait_s = _feed_budget_remaining_s()
            if _wait_s > 0:
                try:
                    _coalesced = await _rc.run_with_deadline(
                        asyncio.shield(_sf_future),
                        deadline_ms=int(_wait_s * 1000),
                    )
                except Exception:
                    _coalesced = None
            if _opening_seating and isinstance(_coalesced, dict):
                _coalesced = await _admit_coalesced_opening(_coalesced)
                if _coalesced is None:
                    return _opening_refusal(
                        "opening_unverified", singleflight="waiter_unavailable"
                    )
            if isinstance(_coalesced, dict):
                out = dict(_coalesced)
                _co_fresh_ttl, _co_stale_ttl = _live_ttls(_coalesced)
                out["cache"] = build_feed_cache_metadata(
                    "coalesced",
                    ttl_seconds=_co_fresh_ttl,
                    stale_ttl_seconds=_co_stale_ttl,
                    live=payload_contains_live_event(_coalesced),
                )
                _previous_at = _record_feed_timing(
                    _timings, _started_at, _previous_at, "cache_coalesced"
                )
                _finalize_feed_response(
                    response,
                    cache_status="coalesced",
                    singleflight="coalesced",
                    timings=_timings,
                    started_at=_started_at,
                    counts=_feed_obs_counts(
                        out.get("items"),
                        total=out.get("total", 0),
                        returned=len(out.get("items") or []),
                    ),
                )
                return await _finish_feed_payload(sanitize_feed_response_images(out))
            # Budget exhausted / leader produced nothing usable — serve bounded
            # process-local last-good before ever paying (or duplicating) a build.
            _lg = _live_bounded_last_good(_cache_key)
            if isinstance(_lg, dict):
                out = dict(_lg)
                _lg_fresh_ttl, _lg_stale_ttl = _live_ttls(_lg)
                out["cache"] = build_feed_cache_metadata(
                    "last_good",
                    ttl_seconds=_lg_fresh_ttl,
                    stale_ttl_seconds=_lg_stale_ttl,
                    reason="leader_unavailable",
                    live=payload_contains_live_event(_lg),
                )
                _finalize_feed_response(
                    response,
                    cache_status="last_good",
                    singleflight="waiter_last_good",
                    timings=_timings,
                    started_at=_started_at,
                    counts=_feed_obs_counts(
                        out.get("items"),
                        total=out.get("total", 0),
                        returned=len(out.get("items") or []),
                    ),
                )
                return await _finish_feed_payload(sanitize_feed_response_images(out))
            # #11259: no process-local last-good — this dyno may have just
            # started — so the anonymous base's durable copy comes before an
            # empty page. Same bounds and label; still no build of its own.
            _shared_lg = await _serve_shared_last_good(
                _identity_anonymous_base_key(),
                "leader_unavailable",
                singleflight="waiter_last_good",
            )
            if _shared_lg is not None:
                return _shared_lg
            # No last-good and no budget left: truthful, empty degraded response
            # below the router cutoff. A waiter never becomes a second build owner.
            _previous_at = _record_feed_timing(
                _timings, _started_at, _previous_at, "cache_unavailable"
            )
            _finalize_feed_response(
                response,
                cache_status="unavailable",
                singleflight="waiter_unavailable",
                timings=_timings,
                started_at=_started_at,
                counts=_feed_obs_counts([], total=0, returned=0),
            )
            return {
                "items": [],
                "total": 0,
                "limit": limit,
                "offset": offset,
                "has_more": False,
                "cache": build_feed_cache_metadata(
                    "unavailable",
                    ttl_seconds=_cache_ttl,
                    reason="leader_unavailable",
                ),
            }

    # --- Leader ownership guard (Queue 277 / #1475) ---------------------
    # Only the (original / taken-over / force-owned) build leader reaches
    # here; waiters returned above. Guarantee the singleflight slot is
    # resolved and removed on EVERY exit — success, exception, AND
    # cancellation — so a dead leader can never leave an unresolved future
    # that poisons the slot and hangs the next request.
    try:
        # Ranking settings only affect a build. Cached cards are already ranked;
        # do not make their delivery wait for an unrelated Redis config read.
        discover_config = await _load_discover_runtime_config()
        if debug:
            discover_config = {
                **discover_config,
                "interaction_suppression_enabled": False,
            }
        # Load personalization context (one DB query for all user data)
        try:
            ctx = await _load_personalization_context(
                db,
                feed_user,
                session_id=feed_session_id,
                config=discover_config,
            )
        except Exception:
            logger.exception("Personalization context failed — falling back to anonymous")
            ctx = PersonalizationContext()
        _previous_at = _record_feed_timing(
            _timings, _started_at, _previous_at, "personalization"
        )
        _defer_odd_for_new_reader = bool(
            (mode or "discover").strip().lower() == "discover"
            and not my_teams_only
            and sport is None
            and category is None
            and tags is None
            and not debug
            and not exclude_reviewed
            and include_events
            and include_futures
            and is_new_discover_reader(ctx)
        )

        # --- T4-B2 / #5102: an INERT session reads the ANONYMOUS edition ------
        #
        # CERT-2704's BLOCK, and it is the documented native path rather than an
        # edge case. The native surface sends a persistent per-install session
        # id, so `feed_session_id` is set — but its personalization context is
        # usually EMPTY, and LAT-P089 (just below) therefore serves it the
        # ANONYMOUS shared payload. That payload carries the anonymous build's
        # edition token, whose manifest was minted under the ANONYMOUS policy.
        #
        # Fingerprinting this reader by its session id meant page two looked up
        # a session-keyed manifest that had never existed, read `expired`, and
        # served the unpinned order. Measured on the shipped helpers: anonymous
        # policy `0c75c691ef78f06c`, session policy `0d4d2a908842c71a`,
        # `session_manifest_exists=False`. The pin was dead for exactly the
        # readers it was built for, and it failed SILENTLY — `expired` is a
        # legitimate answer, so nothing anywhere would have gone red.
        #
        # The predicate is LAT-P089's own, not a new one: `ctx ==
        # PersonalizationContext()` is structural equality and is already what
        # licenses serving this reader the shared list. If the shared LIST may be
        # served to them, the shared ORDER over that list may be too — they are
        # the same cards, and an order carries strictly less than the payload it
        # orders.
        #
        # 🔴 THE ISOLATION DIRECTION IS THE WHOLE RISK. A genuinely personalized
        # reader must never resolve the anonymous manifest, or one reader's
        # ranking is pinned onto another's session. That is why this narrows only
        # under the equality test and why `my_teams_only` is refused outright,
        # exactly as the page base refuses it: a followed-teams page must not be
        # reachable from a shared list even when the context happens to be empty.
        # NOT gated on `_edition_request`. The narrowing has to move the MINT as
        # well as the lookup, or an inert session that builds page one itself
        # stamps a session-keyed manifest and then cannot find it one request
        # later — the same failure, arrived at from the other side. An inert
        # session's build IS the anonymous build; that is LAT-P089's premise, and
        # this just says so for the manifest too.
        if (
            (feed_user or feed_session_id)
            and not my_teams_only
            and ctx == PersonalizationContext()
        ):
            _edition_policy = _edition_policy_for(None)

        # --- LAT-P089 (Q407 Item 1): the inert principal must not pay a private
        # cold build ---------------------------------------------------------
        #
        # The native Discover surface sends a persistent per-install
        # ``x-session-id`` on every request, so `feed_response_cache_key` gives
        # it `s:<uuid>` and it can NEVER hit the key the pre-warm beat keeps
        # warm — the beat can only warm `anon`. Measured on production
        # 2026-08-25 at the client's exact first-paint shape, one fresh session
        # per request: `miss` 3.47s and 3.32s, against a hard, non-retryable 6s
        # client budget (`DiscoverViewModel.retryBudget`). That is the
        # DeadlineExceeded Alex sees, and the two-card feed is his client
        # settling to disk last-good afterwards.
        #
        # Why reading the anonymous entry here is SOUND rather than merely
        # cheap: the principal reaches this build through exactly one value —
        # `ctx`. Nothing downstream reads `feed_user`/`feed_session_id` outside
        # `my_teams_only`, which is already part of the key. So when `ctx`
        # equals a default-constructed context, this build is byte-identical to
        # the anonymous build of the same shape. Not similar — equal.
        #
        # The test is structural equality, deliberately, not a bespoke "has this
        # session any interactions" query: a personalization field added later
        # is covered without anyone remembering a predicate, and anything that
        # cannot be compared makes the check fail CLOSED (build as before).
        # `tests/test_feed_inert_principal_share_p089.py` pins that premise
        # directly so the shortcut cannot outlive its own justification.
        #
        # `FEED_INERT_PRINCIPAL_SHARE=0` disables the whole block process-wide.
        # The correctness argument above is sound but it is an EQUALITY
        # argument, and the operator lever for "identified users are getting
        # anonymous content" has to be faster than a deploy cycle.
        if (
            _cache_key
            and _cache_shape is not None
            and _shared_redis is not None
            and (feed_user or feed_session_id)
            and inert_principal_share_enabled()
            and ctx == PersonalizationContext()
            # #5105: the shared entry is an offset page too — a seated inert
            # reader takes the full-deck base below instead.
            and not _opening_seating
        ):
            _shared_cache_key = feed_response_cache_key(
                user_id=None, session_id=None, **_cache_shape
            )
            if _shared_cache_key != _cache_key:
                _shared_raw, _shared_status = await _read_shared_feed_cache(
                    _shared_redis, _shared_cache_key
                )
                _shared_payload = (
                    _safe_cache_payload(_shared_raw)
                    if _shared_raw is not None
                    else None
                )
                if _shared_payload is not None:
                    _shared_built_at = _payload_built_at(_shared_payload)
                    _rc.remember_last_good(
                        _cache_key, _shared_payload, built_at=_shared_built_at
                    )
                    # #2216: the live ceiling binds here too, and this is the
                    # path Alex was actually on — My Stuff is an IDENTIFIED
                    # request with a default personalization context, so it
                    # takes the LAT-P089 share and republishes under the
                    # private key. Leaving this site on the principal TTL would
                    # have fixed the bug everywhere except the surface that
                    # reported it.
                    #
                    # 🔴 #4013: AND SO DOES THE AGE THE SHARED ENTRY HAS
                    # ALREADY SPENT. This is the site that broke the ceiling.
                    # `_live_ttls` now reads `_shared_payload`'s own
                    # `cache.built_at` (set two lines up as `_shared_built_at`),
                    # so a 19.5s-old shared entry earns a 40s mirror here, not a
                    # 60s one, and the private key dies AT the ceiling rather
                    # than 19.5s past it. Nothing else on this path changed:
                    # this is the same `min`-only clamp #2216 applies, given the
                    # term it was never handed.
                    _inert_live = payload_contains_live_event(_shared_payload)
                    _inert_fresh_ttl, _inert_stale_ttl = _live_ttls(_shared_payload)
                    _shared_payload["cache"] = build_feed_cache_metadata(
                        _shared_status,
                        ttl_seconds=_inert_fresh_ttl,
                        stale_ttl_seconds=_inert_stale_ttl,
                        reason="inert_principal",
                        live=_inert_live,
                        built_at=_shared_built_at,
                    )
                    if _is_build_leader and _sf_future is not None:
                        _rc.finish_build(_cache_key, _sf_future, result=_shared_payload)
                    # Backfill the PRIVATE key only. The next open from this
                    # install then short-circuits at the top-of-route read and
                    # never reaches the DB context load at all. The shared entry
                    # is the warmer's to publish — a request republishing it
                    # would extend its life indefinitely and turn a bounded
                    # staleness window into an unbounded one.
                    #
                    # #4013: a zero TTL means the shared entry has ALREADY spent
                    # the whole live ceiling, and `live_total_age_headroom_s`
                    # defines that as "not cached at all, so the next reader
                    # rebuilds" — #2216's "past the ceiling the page is REBUILT,
                    # not served older". Publishing it anyway is both the wrong
                    # answer and an error: `SETEX` rejects a non-positive
                    # expiry, and the raise would land inside the detached
                    # background task where the `except` below cannot see it.
                    #
                    # 🔴 THE DELIBERATE LIMIT, NAMED RATHER THAN GLOSSED: this
                    # caller is still SERVED the payload, even at zero headroom,
                    # so a shared entry somehow past the ceiling is served past
                    # the ceiling once. The private tiers above refuse in that
                    # state; this one does not, and the asymmetry is the point.
                    # Beneath a private tier sits this share — a cheaper source
                    # of FRESHER content — so refusing there costs one Redis
                    # read. Beneath this share sits nothing but a cold build
                    # (2.30s p50), and the only way to reach here over-age is
                    # for the anon entry's own bound to have already failed —
                    # i.e. exactly the moment when refusing would hand every
                    # reader a simultaneous cold build. That is the #1459
                    # stampede this route is built to avoid, traded for one
                    # stale page. Not republishing it is what stops the state
                    # from spreading to a key the warm rail cannot reach.
                    # `test_a_shared_entry_that_has_spent_the_ceiling_is_not_republished`
                    # pins both halves so neither can be changed by accident.
                    if _inert_fresh_ttl > 0 and _inert_stale_ttl > 0:
                        try:
                            _shared_json = dumps_feed_cache(_shared_payload)

                            async def _publish_inert_private(
                                _client=_shared_redis,
                                _json=_shared_json,
                                _key=_cache_key,
                                _fresh_ttl=_inert_fresh_ttl,
                                _stale_ttl=_inert_stale_ttl,
                            ):
                                await _rc.bounded_redis_call(
                                    lambda: _client.setex(_key, _fresh_ttl, _json)
                                )
                                await _rc.bounded_redis_call(
                                    lambda: _client.setex(
                                        f"{_key}:stale",
                                        _stale_ttl,
                                        _json,
                                    )
                                )

                            _rc.schedule_background(_publish_inert_private())
                        except Exception:
                            # Swallowed on purpose. This backfill is an
                            # OPTIMISATION — it saves the next open from this
                            # install a DB context load — and the caller has
                            # already been handed a complete payload above.
                            # Failing the request because a speculative cache
                            # write could not be scheduled would trade a served
                            # page for a cold one. The next open simply takes
                            # the shared read again.
                            pass
                    _previous_at = _record_feed_timing(
                        _timings, _started_at, _previous_at, "cache_shared_hit"
                    )
                    _finalize_feed_response(
                        response,
                        cache_status=_shared_status,
                        singleflight="leader" if _is_build_leader else "none",
                        timings=_timings,
                        started_at=_started_at,
                        counts=_feed_obs_counts(
                            _shared_payload.get("items"),
                            total=_shared_payload.get("total", 0),
                            returned=len(_shared_payload.get("items") or []),
                        ),
                    )
                    return await _finish_feed_payload(sanitize_feed_response_images(_shared_payload))

        # --- LAT-P141: page 2 is the same build as page 1 --------------------
        #
        # Everything above this line is keyed on ``offset``. The BUILD below it
        # is not: ``offset`` reaches it at exactly one expression, the
        # ``feed_items[offset : offset + limit]`` slice near the end. So a
        # request for page 2 re-runs the pools, the scoring and the whole
        # display chain to produce a list it already produced for page 1, and
        # then throws the first ``offset`` items away.
        #
        # Nothing warms an offset > 0 key and nothing can: the warmer would have
        # to run the identical build once per page. Measured on production
        # 2026-08-30, fresh session per sample, native Discover shape —
        # offset=0 46 ms shared_hit, offset=50 1,329 ms MISS, offset=100
        # 1,232 ms MISS; web offset=20 1,033 ms, offset=40 1,164 ms.
        #
        # The base is that list, stored whole under a key with no offset in it,
        # so ONE build serves every page — including the warmer's, which now
        # warms the whole scroll at no extra cost to itself.
        #
        # 🔴 THE ELIGIBILITY PREDICATE IS LAT-P089'S, NOT A NEW ONE. The base is
        # the anonymous list. It may be read or written only when this build is
        # PROVABLY the anonymous build — ``ctx == PersonalizationContext()``,
        # structural equality, which is the same test that already licenses the
        # inert-principal share above and is pinned by
        # ``test_feed_inert_principal_share_p089.py``. A personalized reader
        # fails closed to the build. ``my_teams_only`` is refused outright even
        # though a default ctx would already exclude it: a followed-teams page
        # must never be reachable from a shared list, and stating that costs one
        # clause.
        #
        # 🔴 `not _prewarm_rebuild` IS LOAD-BEARING, AND IT IS LAT-P001'S RULE
        # AGAIN. The warmer must genuinely BUILD; a warmer that reads any cache
        # tier republishes the same ageing payload forever and looks, from
        # outside, exactly like a warmer that works. The per-offset read above
        # already skips for the warmer and this tier has to skip for the same
        # reason — the base is the tier the warmer is FOR, so a warmer served
        # from it would refresh nothing at all.
        # `tests/integration/test_route_feed_prewarm.py::
        # test_a_stale_entry_serves_requests_but_does_not_satisfy_the_warmer`
        # caught the first draft of this block doing exactly that.
        _page_base_key = None
        if (
            _cache_key
            and _cache_shape is not None
            and _shared_redis is not None
            and feed_page_base_enabled()
            and not my_teams_only
            and ctx == PersonalizationContext()
        ):
            # Derived from `_cache_shape` BY EXCLUSION, never re-typed. A build
            # input added to the response key is then automatically in the base
            # key too; re-typing the list would mean the next new field keys the
            # pages but not the base, and page 2 would come off the wrong list —
            # a wrong answer that no latency measurement would notice.
            # ``offset`` and ``edition`` are excluded for the SAME reason and it
            # is not "they are unimportant": neither is a build input. An offset
            # is a window onto the built list; an edition is an ORDER over it,
            # minted from a build that already happened. Two readers pinned to
            # two different editions of one build must still share one base —
            # keying a base per edition would mint a fresh build per reader and
            # turn a memory saver into a load multiplier.
            # `test_feed_page_base_p141.py` pins both exclusions structurally.
            _page_base_shape = {
                k: v
                for k, v in _cache_shape.items()
                if k not in ("offset", "edition", "machinery")
            }
            _page_base_key = feed_page_base_cache_key(**_page_base_shape)
            if _prewarm_rebuild:
                _base_raw, _base_status, _base_body = None, None, None
                _used_machinery_page_base = False
            else:
                _base_raw, _base_status, _base_body = None, None, None
                _used_machinery_page_base = False
                _candidate_pb_keys = [_page_base_key] + [
                    feed_page_base_cache_key(
                        **{**_page_base_shape, "limit": _fb_limit}
                    )
                    for _fb_limit in feed_page_base_fallback_limits(
                        limit=limit,
                        include_events=include_events,
                        include_futures=include_futures,
                    )
                ]
                for _cand_pb_key in _candidate_pb_keys:
                    if _include_machinery_feed and not _include_machinery_preview:
                        _mach_pb_key = feed_machinery_page_base_key(_cand_pb_key)
                        _base_raw, _base_status = await _read_shared_feed_cache(
                            _shared_redis, _mach_pb_key
                        )
                        _base_body = (
                            _safe_cache_payload(_base_raw)
                            if _base_raw is not None
                            else None
                        )
                        if _base_body is not None:
                            _used_machinery_page_base = True
                            break
                    _base_raw, _base_status = await _read_shared_feed_cache(
                        _shared_redis, _cand_pb_key
                    )
                    _base_body = (
                        _safe_cache_payload(_base_raw)
                        if _base_raw is not None
                        else None
                    )
                    if _base_body is not None:
                        break
            if (
                _base_body is not None
                and _include_machinery_feed
                and not _used_machinery_page_base
                and isinstance(_base_body.get("items"), list)
            ):
                from app.utils.roundup_containers import (
                    ROUNDUP_READ_BUDGET_SECONDS,
                    _is_machinery_roundup_item,
                    add_roundup_feed_items,
                    roundup_feed_enabled,
                )

                if roundup_feed_enabled(
                    mode=mode,
                    include_events=include_events,
                    include_futures=include_futures,
                    my_teams_only=my_teams_only,
                    debug=debug or exclude_reviewed,
                    category=category,
                    sport=sport,
                ):
                    _spliced_items = await add_roundup_feed_items(
                        db,
                        list(_base_body["items"]),
                        page_window=DISCOVER_COMPOSITION_WINDOW,
                        budget_seconds=_feed_budget_remaining_s(),
                        stage_budget_seconds=ROUNDUP_READ_BUDGET_SECONDS,
                        now=_request_now,
                        include_machinery=True,
                        machinery_only=True,
                        include_preview=_include_machinery_preview or _include_machinery_feed,
                        apply_opening_mix=bool(_opening_seating),
                        defer_odd_from_first_three=_defer_odd_for_new_reader,
                    )
                    _base_body = {
                        **_base_body,
                        "items": _spliced_items,
                        "total": len(_spliced_items),
                    }
                    if not _include_machinery_preview and any(
                        _is_machinery_roundup_item(it) for it in _spliced_items
                    ):
                        try:
                            _mach_pb_key = feed_machinery_page_base_key(_page_base_key)
                            _pb_origin = feed_page_base_built_at(_base_body)
                            _pb_age_s = (
                                max(0.0, time.time() - _pb_origin)
                                if isinstance(_pb_origin, (int, float))
                                else 0.0
                            )
                            _mpb_fresh, _mpb_stale = _live_ttls(
                                _base_body,
                                oldest_artifact_age_s=_pb_age_s,
                            )
                            _mpb_json = dumps_feed_cache(_base_body)

                            async def _publish_spliced_mach_page_base(
                                _client=_shared_redis,
                                _json=_mpb_json,
                                _key=_mach_pb_key,
                                _fresh_ttl=_mpb_fresh,
                                _stale_ttl=_mpb_stale,
                            ):
                                await _rc.bounded_redis_call(
                                    lambda: _client.setex(_key, _fresh_ttl, _json)
                                )
                                await _rc.bounded_redis_call(
                                    lambda: _client.setex(f"{_key}:stale", _stale_ttl, _json)
                                )

                            _rc.schedule_background(_publish_spliced_mach_page_base())
                        except Exception:
                            logger.debug(
                                "machinery page-base background publish failed",
                                exc_info=True,
                            )
            # T4-B2 / #5102. The base is the WHOLE current list, which is
            # precisely what a pin needs: reorder it into the requested
            # edition's order and slice that, so the reader keeps their place
            # and every price on the card is the current one. Only a `pinned`
            # verdict reorders — `expired` / `superseded` / `invalidated` all
            # fall through to the unpinned render below, which is today's
            # behaviour plus the status field saying so.
            _base_pinned_items = None
            # #5105: a SEATED base stores the RAW full deck (see the publish
            # below), so every read composes it at THIS request's clock — the
            # pin is held, or retired whole and replaced from this current deck;
            # never an old opening over a new tail. A base the slicer would not
            # vouch for (truncated / legacy) falls through to a build, exactly
            # as it does unseated. An unsupported current deck is refused.
            _base_opening = None
            if _opening_seating and _base_body is not None:
                _base_deck = _base_body.get("items")
                _base_total = _base_body.get("total")
                if not (
                    isinstance(_base_deck, list)
                    and isinstance(_base_total, int)
                    and _base_total == len(_base_deck)
                ):
                    _base_body = None
                else:
                    _base_opening = compose_opening_edition(
                        _base_deck,
                        await _read_edition_manifest() if _edition_request else None,
                        requested_token=_edition_request,
                        requested_policy=_edition_policy,
                        now=_request_now,
                        defer_odd_from_first_three=_defer_odd_for_new_reader,
                    )
                    _log_opening_outcome(
                        _base_opening,
                        path="cached_deck",
                        input_count=len(_base_deck),
                        request_now=_request_now,
                        request_shape=_opening_log_shape,
                        reader_kind=_opening_reader_kind,
                        request_obj=request,
                    )
                    if not _base_opening.usable:
                        if _is_build_leader and _sf_future is not None:
                            _rc.finish_build(_cache_key, _sf_future, result=None)
                        return _opening_refusal(
                            "opening_unsupported",
                            singleflight="leader" if _is_build_leader else "none",
                        )
            elif _edition_request and _base_body is not None:
                _pin_items, _edition_status = apply_pinned_edition(
                    _base_body.get("items"),
                    await _read_edition_manifest(),
                    requested_policy=_edition_policy,
                    now=time.time(),
                )
                if _edition_status == EDITION_STATUS_PINNED:
                    _base_pinned_items = _pin_items
            if _base_opening is not None:
                _base_page = render_feed_page_from_base(
                    {
                        **_base_body,
                        "items": _base_opening.items,
                        "total": len(_base_opening.items),
                    },
                    limit=limit,
                    offset=offset,
                )
                if _base_page is not None:
                    _apply_opening_envelope(
                        _base_page, _base_opening, requested=bool(_edition_request)
                    )
            elif _base_pinned_items is not None:
                # Rendered through the same pure slicer, off a base whose items
                # and total are the PINNED list — not the current one — so
                # `has_more` ends the scroll where the pinned edition ends
                # rather than running past it into cards the reader's edition
                # never contained.
                _base_page = render_feed_page_from_base(
                    {
                        **_base_body,
                        "items": _base_pinned_items,
                        "total": len(_base_pinned_items),
                    },
                    limit=limit,
                    offset=offset,
                )
            else:
                if (
                    _defer_odd_for_new_reader
                    and _base_body is not None
                    and isinstance(_base_body.get("items"), list)
                ):
                    from app.utils.discover_odd_filter import (
                        defer_odd_cards_from_first_seats,
                    )

                    _deferred_base_items = defer_odd_cards_from_first_seats(
                        _base_body["items"]
                    )
                    _base_page = render_feed_page_from_base(
                        {
                            **_base_body,
                            "items": _deferred_base_items,
                            "total": len(_deferred_base_items),
                        },
                        limit=limit,
                        offset=offset,
                    )
                else:
                    _base_page = (
                        render_feed_page_from_base(_base_body, limit=limit, offset=offset)
                        if _base_body is not None
                        else None
                    )
            if _base_page is not None and _edition_status is not None:
                _base_page[FEED_EDITION_STATUS_FIELD] = _edition_status
                if _base_pinned_items is not None:
                    # 🔴 The served token must be the edition the reader is
                    # ACTUALLY looking at. The base carries the CURRENT build's
                    # token, and passing that through on a pinned serve would
                    # hand the client a token it did not ask for — the client
                    # compares tokens for equality (#4110) and would read the
                    # difference as "the list changed", re-rendering the very
                    # scroll the pin exists to hold still. The pin would then
                    # cause the bug it fixes.
                    _base_page[FEED_EDITION_FIELD] = _edition_request
            if _base_page is not None:
                _pb_status = (
                    "page_base_hit"
                    if _base_status == "shared_hit"
                    else "page_base_stale_hit"
                )
                # Off the BASE, not the page: CERT-409 provenance travels with
                # the stored list, and `render_feed_page_from_base` strips it so
                # it cannot leak into the response shape.
                _pb_built_at = feed_page_base_built_at(_base_body)
                # Liveness is re-derived from the PAGE, not the base: the ttl
                # reported to this caller describes what this caller was handed.
                _pb_live = payload_contains_live_event(_base_page)
                # #4013: passed EXPLICITLY, and this is the one read tier that
                # has to. `render_feed_page_from_base` strips `cache` off the
                # rendered page by design, so the payload cannot answer for its
                # own age and `_live_ttls` would fall through to the sink — the
                # 0.0 that hands an aged base a full-length window. The base's
                # provenance lives on the stored LIST, which is where
                # `_pb_built_at` just read it from.
                _pb_age_s = (
                    max(0.0, time.time() - _pb_built_at)
                    if isinstance(_pb_built_at, (int, float))
                    else 0.0
                )
                if _shared_origins:
                    _pb_age_s = max(
                        _pb_age_s,
                        _pic.oldest_consumed_artifact_age_s(_shared_origins),
                    )
                if _pb_live and _pb_age_s >= live_stale_ceiling_seconds(_base_page):
                    _base_page = None
            if _base_page is not None:
                _rc.remember_last_good(
                    _cache_key, _base_page, built_at=_pb_built_at
                )
                _pb_fresh_ttl, _pb_stale_ttl = _live_ttls(
                    _base_page, oldest_artifact_age_s=_pb_age_s
                )
                _base_page["cache"] = build_feed_cache_metadata(
                    _pb_status,
                    ttl_seconds=_pb_fresh_ttl,
                    stale_ttl_seconds=_pb_stale_ttl,
                    reason="page_base",
                    live=_pb_live,
                    built_at=_pb_built_at,
                )
                if _is_build_leader and _sf_future is not None:
                    _rc.finish_build(
                        _cache_key,
                        _sf_future,
                        result=(
                            _with_opening_leader_deck(
                                _base_page, _base_body["items"], _edition_policy
                            )
                            if _base_opening is not None
                            else _base_page
                        ),
                    )
                # #5105: a seated read that COMPOSED an edition other than the
                # one the base's build already minted FILLS its manifest if it
                # is missing, or the reader's next page could only read
                # `expired` (a tournament that crossed its start since the build
                # moves the token). A HELD pin never writes: re-minting it would
                # renew the lease it is being judged under. The base itself is
                # still not rewritten.
                #
                # A READ IS NEVER A MINT. The raw base keeps its build's token
                # after a crossing, so every later read of it — the retired
                # token again, or an unpinned reader — composes the SAME
                # replacement, which may already be minted and already pinned
                # by someone. So the write is one atomic SET NX EX: it lands
                # only where no manifest exists, the first landed publisher
                # wins, and an existing replacement keeps its original
                # `built_at` and Redis TTL. Never read-then-write (two
                # overlapping readers would both see "absent"). Genuine expiry
                # still remints: the key's TTL is the lease, so once it lapses
                # the next read's NX lands. The token check below is only a
                # shortcut that skips a write the build's own mint makes moot.
                if (
                    _base_opening is not None
                    and _base_opening.status == OPENING_EDITION_COMPOSED
                    and _base_opening.manifest is not None
                    and _base_opening.token != _base_body.get(FEED_EDITION_FIELD)
                ):
                    try:
                        _composed_json = dumps_feed_cache(_base_opening.manifest)

                        async def _publish_composed_manifest(
                            _client=_shared_redis,
                            _json=_composed_json,
                            _key=edition_manifest_cache_key(
                                token=_base_opening.token, policy=_edition_policy
                            ),
                        ):
                            await _rc.bounded_redis_call(
                                lambda: _client.set(
                                    _key, _json, ex=EDITION_LEASE_SECONDS, nx=True
                                )
                            )

                        _rc.schedule_background(_publish_composed_manifest())
                    except Exception:
                        pass
                # Deliberately republishes NOTHING. LAT-P089 backfills the
                # private key because its share saves a whole DB context load on
                # the next open; here the next open is already ~10 ms and a
                # per-page-view write would put the base's own lifetime in the
                # hands of its readers, which is the unbounded-staleness shape
                # that block warns about.
                _previous_at = _record_feed_timing(
                    _timings, _started_at, _previous_at, "cache_page_base_hit"
                )
                _finalize_feed_response(
                    response,
                    cache_status=_pb_status,
                    singleflight="leader" if _is_build_leader else "none",
                    timings=_timings,
                    started_at=_started_at,
                    counts=_feed_obs_counts(
                        _base_page.get("items"),
                        total=_base_page.get("total", 0),
                        returned=len(_base_page.get("items") or []),
                    ),
                )
                if (
                    _pb_status == "page_base_stale_hit"
                    and _page_base_key
                    and feed_user is None
                    and feed_session_id is None
                    and not _prewarm_rebuild
                    and not my_teams_only
                    and not _edition_request
                    and not _include_machinery_preview
                    and not debug
                    and not exclude_reviewed
                ):
                    _schedule_anonymous_stale_feed_refresh(
                        _page_base_key,
                        request=request,
                        db=db,
                        shared_redis=_shared_redis,
                        rebuild_kwargs={
                            "limit": limit,
                            "offset": 0,
                            "sport": sport,
                            "category": category,
                            "include_events": include_events,
                            "include_futures": include_futures,
                            "mode": mode,
                            "tags": tags,
                            "event_pct": event_pct,
                            "machinery": machinery,
                        },
                    )
                return await _finish_feed_payload(sanitize_feed_response_images(_base_page))

        # Build team name set once (used by both scoring functions + response).
        # Only uses Team.name (full ESPN display name like "Brown Bears"), NOT
        # alternate_names (short forms like "Bears", "Brown") which cause false
        # positives: "bears" matching "chicago bears", "brown" matching "browns".
        my_team_names: list[str] = []
        # Map team name -> set of sport categories the user follows that team in.
        # Used by futures matching (BR53) to prevent cross-sport false positives
        # like "Aliya Boston" (WNBA) matching "Boston Bruins" (NHL).
        my_team_sport_categories: dict[str, set[str]] = {}
        # Map team name -> set of exact Sport.key values the user follows that
        # team in, so name matching for events never leaks e.g. Notre Dame
        # basketball games to a user following only Notre Dame football.
        my_team_sport_keys: dict[str, set[str]] = {}
        if my_teams_only and feed_user and ctx.team_relations:
            team_ids = list(ctx.team_relations.keys())
            team_name_result = await db.execute(
                select(Team.name, Sport.key)
                .where(Team.id.in_(team_ids))
                .join(Sport, Team.sport_id == Sport.id)
            )
            for name, sport_key in team_name_result.all():
                if name:
                    my_team_names.append(name)
                    if sport_key:
                        my_team_sport_keys.setdefault(name, set()).add(sport_key)
                    cat = _personalization_category_from_sport_key(sport_key)
                    if cat:
                        my_team_sport_categories.setdefault(name, set()).add(cat)

        # --- An incomplete build's ONE terminal (#10530, shared by #10534) ----
        # A mandatory stage that did not finish inside the request budget —
        # event scoring, its team enrichment, or human review — leaves a build
        # that is not this page. It goes nowhere: not to this caller, not to the
        # coalesced waiters, not to process last-good, not to Redis. Both halves
        # are defined once so the stages cannot drift apart.
        async def _release_incomplete_build(
            reason: str, *, session_cancelled: bool
        ) -> None:
            # Waiters first: they hold their own deadlines and must not spend
            # them on this session's cleanup. `result=None` is the existing "the
            # leader produced nothing usable" contract and sends each of them to
            # its own bounded last-good / truthful-unavailable terminal.
            if _is_build_leader and _sf_future is not None:
                _rc.finish_build(_cache_key, _sf_future, result=None)
            if session_cancelled:
                await _release_cancelled_review_session(db, stage=reason)

        async def _serve_incomplete_build(reason: str, *, durable: bool = True) -> dict:
            # This is the input-age ceiling's terminal (below) with one
            # difference — the prior payload is bounded by the ordinary live
            # ceiling only, as every other last-good tier is, because nothing
            # here proved the world holds an in-progress game. No DB work: the
            # session may be the one the deadline just cancelled.
            _incomplete_capture = display_capture_from_request(request)
            if _incomplete_capture is not None:
                _incomplete_capture.abandon(reason)
            # #5105: a seated request admits no offset-page last-good (see
            # `_live_bounded_last_good`), so it reaches the truthful refusal.
            _prior, _prior_origin = (
                _rc.recall_last_good_entry(_cache_key)
                if _cache_key and not _opening_seating
                else (None, None)
            )
            if isinstance(_prior, dict) and payload_contains_live_event(_prior):
                _prior, _prior_origin = _rc.recall_last_good_entry(
                    _cache_key, max_age_s=FEED_LAST_GOOD_MAX_AGE_LIVE_SECONDS
                )
            if isinstance(_prior, dict):
                _prior_out = dict(_prior)
                # The STORE's origin, never now: a fallback keeps the age it has
                # already spent, so it cannot earn a fresh window by being served.
                _prior_age_s = (
                    max(0.0, time.time() - _prior_origin)
                    if isinstance(_prior_origin, (int, float))
                    else 0.0
                )
                _prior_fresh_ttl, _prior_stale_ttl = _live_ttls(
                    _prior, oldest_artifact_age_s=_prior_age_s
                )
                _prior_out["cache"] = build_feed_cache_metadata(
                    "last_good",
                    ttl_seconds=_prior_fresh_ttl,
                    stale_ttl_seconds=_prior_stale_ttl,
                    reason=reason,
                    live=payload_contains_live_event(_prior),
                    built_at=_prior_origin,
                )
                _finalize_feed_response(
                    response,
                    cache_status="last_good",
                    singleflight="none",
                    timings=_timings,
                    started_at=_started_at,
                    counts=_feed_obs_counts(
                        _prior_out.get("items"),
                        total=_prior_out.get("total", 0),
                        returned=len(_prior_out.get("items") or []),
                    ),
                    golf_provenance=_golf_provenance,
                    shared_reuse=_shared_reuse,
                    shared_tiers=_shared_tiers,
                )
                return await _finish_feed_payload(_prior_out)
            # #11259: this process holds nothing (a release wipes every dyno's
            # store), so the anonymous base's durable copy before an empty page.
            # `durable=False` is the one caller whose build FINISHED but whose
            # deck cannot be seated: that is a content outcome, not a missed
            # budget, and keeps its existing refusal.
            _shared_lg = await _serve_shared_last_good(
                _page_base_key if durable else None,
                reason,
                singleflight="none",
                golf_provenance=_golf_provenance,
                shared_reuse=_shared_reuse,
                shared_tiers=_shared_tiers,
            )
            if _shared_lg is not None:
                return _shared_lg
            _finalize_feed_response(
                response,
                cache_status="unavailable",
                singleflight="none",
                timings=_timings,
                started_at=_started_at,
                counts=_feed_obs_counts([], total=0, returned=0),
                golf_provenance=_golf_provenance,
                shared_reuse=_shared_reuse,
                shared_tiers=_shared_tiers,
            )
            return {
                "items": [],
                "total": 0,
                "limit": limit,
                "offset": offset,
                "has_more": False,
                "cache": build_feed_cache_metadata(
                    "unavailable",
                    ttl_seconds=0,
                    stale_ttl_seconds=0,
                    reason=reason,
                ),
            }

        feed_items = []

        # === SCORE EVENTS, inside the one request budget (#10534) ===
        # Event scoring and the team enrichment right after it are the build's
        # events half, on this request's session, and were awaited with no
        # deadline: a stalled query held the whole response past the budget.
        # Both now draw the time REMAINING under the same absolute budget, the
        # way the review stage does (#10530):
        #   * nothing left  -> the stage is not started;
        #   * time runs out -> the deadline cancels it, the waiters are released,
        #     the session gets a finite rollback-or-invalidate, and the request
        #     ends at the incomplete-build terminal — no golf, concepts,
        #     futures, review, ranking or DB work follows on that session.
        # The deadline is NOT an ordinary scoring failure: it never reaches the
        # catch-and-log below, which would publish a partial build. Ordinary
        # errors keep that policy. An outer request cancellation is not a
        # timeout and propagates as itself. A stage with nothing to do (events
        # excluded; no event cards to enrich) creates no budget condition.
        _event_stage_incomplete: str | None = None
        if include_events:
            _events_budget_s = _feed_budget_remaining_s()
            if _events_budget_s <= 0:
                _event_stage_incomplete = "events_budget"
            else:
                _events_deadline = asyncio.timeout(_events_budget_s)
                try:
                    async with _events_deadline:
                        event_items = await _score_events(
                            db,
                            now,
                            # A category browse narrows the EVENTS half too, or
                            # /categories/table-tennis would list every live game on
                            # the site under a table-tennis heading. Events have no
                            # `llm_sport_category`, so the category is applied through
                            # the existing `Sport.key` filter — the same substring match
                            # `sport=` has always used on this half.
                            sport or category,
                            ctx,
                            my_teams_only=my_teams_only,
                            my_team_names=my_team_names,
                            my_team_sport_keys=my_team_sport_keys,
                            tag_filter=dynamic_tag_filter or None,
                            static_tag_filter=static_tag_filter or None,
                            sports_mode=(mode or "").lower() == "sports",
                            # #1480: reuse the reader-independent game readings.
                            share_inputs=True,
                            # #11931: reuse the reader-independent scored events pool.
                            share_scored_events=not debug and not exclude_reviewed,
                            # #11295: the optional pair read is bounded inside
                            # what is left of this budget.
                            projection_budget_s=_feed_budget_remaining_s,
                            timing_records=_timings,
                            timing_started_at=_started_at,
                        )
                    feed_items.extend(event_items)
                except Exception as e:
                    if not _events_deadline.expired():
                        logger.error(
                            "Feed: event scoring failed, returning partial feed: %s", e
                        )
                # Read off the deadline, not the exception: this also catches a
                # cancellation something inside swallowed — the stage returned,
                # but it did not finish inside the budget.
                if _events_deadline.expired():
                    _event_stage_incomplete = "events_timeout"
        if _event_stage_incomplete is not None:
            logger.warning(
                "Feed: event scoring did not finish inside the request budget "
                "(%s) — serving last-good or unavailable, never a partial build "
                "(#10534)",
                _event_stage_incomplete,
            )
            await _release_incomplete_build(
                _event_stage_incomplete,
                session_cancelled=_event_stage_incomplete == "events_timeout",
            )
        _previous_at = _record_feed_timing(_timings, _started_at, _previous_at, "events")
        if _event_stage_incomplete is not None:
            return await _serve_incomplete_build(_event_stage_incomplete)

        # === ENRICH EVENTS WITH TEAM DATA, inside the same budget (#10534) ===
        # Not cosmetic: `_filter_discover_event_noise` drops live games with no
        # team data, so an unenriched pool is a different population, not
        # plainer cards. No event cards means nothing to enrich and no budget
        # condition. No ordinary catch here: a non-deadline error keeps its
        # existing path to the leader guard.
        if any(item.get("type") == "event" for item in feed_items):
            _enrich_budget_s = _feed_budget_remaining_s()
            if _enrich_budget_s <= 0:
                _event_stage_incomplete = "enrichment_budget"
            else:
                _enrich_deadline = asyncio.timeout(_enrich_budget_s)
                try:
                    async with _enrich_deadline:
                        await enrich_event_team_data(db, feed_items)
                except TimeoutError:
                    if not _enrich_deadline.expired():
                        raise
                if _enrich_deadline.expired():
                    _event_stage_incomplete = "enrichment_timeout"
            if _event_stage_incomplete is not None:
                logger.warning(
                    "Feed: team enrichment did not finish inside the request "
                    "budget (%s) — serving last-good or unavailable, never the "
                    "unenriched build (#10534)",
                    _event_stage_incomplete,
                )
                await _release_incomplete_build(
                    _event_stage_incomplete,
                    session_cancelled=_event_stage_incomplete == "enrichment_timeout",
                )
                _previous_at = _record_feed_timing(
                    _timings, _started_at, _previous_at, "team_enrichment"
                )
                return await _serve_incomplete_build(_event_stage_incomplete)
        # #6567 — and immediately after it, because the records the caption
        # prints are what that pass just attached.
        apply_pregame_record_caption(feed_items)
        _previous_at = _record_feed_timing(
            _timings, _started_at, _previous_at, "team_enrichment"
        )

        # ux/1070 item 1 — MY STUFF'S CONTENT CONTRACT, read ONCE for both of
        # the tiers below.
        #
        # The events half of this build is filtered to the viewer's teams and
        # the futures half to the same. The two tiers that follow — golf
        # tournaments and event concepts — were appended to the SAME item list
        # with no personalization gate whatsoever, so the page that promises
        # "only what you follow" served a cycling grand tour in Live Now and a
        # Formula 1 Grand Prix in Upcoming to a viewer who follows Boston teams,
        # PGA golf and tennis (Alex, 2026-09-04 7:00am shop). Nothing leaked
        # through a follow: neither tier ever asked what he follows.
        #
        # Empty is a real answer here. On My Stuff a viewer with no high sport
        # affinity gets NO concept tier and NO golf tier, rather than the global
        # one — the opposite default from a `sport:` tag or a category slug,
        # which narrow a tier that is legitimately global elsewhere.
        _my_stuff_follows: set[str] = set()
        if my_teams_only:
            from app.utils.personalization import followed_sport_categories

            _my_stuff_follows = followed_sport_categories(ctx.sport_affinities)

        # === SCORE GOLF TOURNAMENTS ===
        # Skip golf tournaments if a non-golf sport tag is active
        _skip_golf = not include_events
        if my_teams_only and "golf" not in _my_stuff_follows:
            _skip_golf = True
        if static_tag_filter:
            sport_tags = [t for t in static_tag_filter if t.startswith("sport:")]
            if sport_tags and "sport:golf" not in sport_tags:
                _skip_golf = True
        # Q472 (CERT-542): a category browse is the same claim in a different
        # parameter, and this gate could not hear it. `/categories/economics`
        # ran the golf tier with `sport=None`, appended the tournaments
        # DIRECTLY to `feed_items`, and nothing downstream filters by category —
        # so the page heading stopped describing its own content. Category
        # eligibility is a route-wide contract, not a futures-pool one.
        if category is not None and category not in GOLF_TIER_SPORTS:
            _skip_golf = True
        # #10574 (#1459): inside the one request budget, ended the way the
        # events half is (#10534) — nothing left -> not started; time runs out
        # -> cancelled, waiters released, incomplete-build terminal, nothing
        # after it. The golf base never runs SQL on this request's session (a
        # cold fill owns an isolated session and closes it as it unwinds), so
        # an expiry here needs no rollback of `db`.
        _golf_stage_incomplete: str | None = None
        if not _skip_golf:
            _golf_budget_s = _feed_budget_remaining_s()
            if _golf_budget_s <= 0:
                _golf_stage_incomplete = "golf_budget"
            else:
                _golf_deadline = asyncio.timeout(_golf_budget_s)
                try:
                    _golf_prov_sink: dict = {}
                    async with _golf_deadline:
                        tournament_items = await _score_golf_tournaments(
                            # `sport or category` — the same precedence the
                            # events half already uses, and it makes the
                            # scorer's own refusal agree with the gate above by
                            # construction rather than by the gate being right.
                            # Two layers reading ONE vocabulary
                            # (`GOLF_TIER_SPORTS`); neither is load-bearing alone.
                            db, now, sport or category, ctx, stages=_timings,
                            provenance_sink=_golf_prov_sink,
                        )
                    _golf_provenance = _golf_prov_sink.get("golf")
                    tournament_items = _drop_dismissed_keyed_items(
                        tournament_items, ctx=ctx, my_teams_only=my_teams_only
                    )
                    # #1927 — the reader's golf affinities RANK the tournaments
                    # here (per principal, after the build) where they used to be
                    # a per-tour delete inside the builder.
                    tournament_items = _rank_keyed_items_by_sport_affinity(
                        tournament_items, ctx=ctx, my_teams_only=my_teams_only
                    )
                    if tournament_items:
                        feed_items.extend(tournament_items)
                except asyncio.CancelledError:
                    # A cold fill is shared across feed keys: when ANOTHER
                    # request's deadline cancels the fill leader, a waiter here
                    # is handed that cancellation through the shared future.
                    # Nobody cancelled THIS request, so it is the leader's
                    # failure, not ours — golf is unavailable this time, as
                    # for any leader that produced nothing. A real cancellation
                    # of this request propagates.
                    _current = asyncio.current_task()
                    if _current is None or _current.cancelling():
                        raise
                    logger.warning(
                        "Feed: the shared golf fill this request waited on was "
                        "cancelled — continuing without golf (#10574)"
                    )
                    _golf_provenance = "unavailable"
                except Exception as e:
                    if not _golf_deadline.expired():
                        logger.error(
                            "Feed: golf scoring failed, returning partial feed: %s", e
                        )
                # Read off the deadline, not the exception (see #10534 above).
                if _golf_deadline.expired():
                    _golf_stage_incomplete = "golf_timeout"
        if _golf_stage_incomplete is not None:
            logger.warning(
                "Feed: golf did not finish inside the request budget (%s) — "
                "serving last-good or unavailable, never a partial build (#10574)",
                _golf_stage_incomplete,
            )
            await _release_incomplete_build(
                _golf_stage_incomplete, session_cancelled=False
            )
        _previous_at = _record_feed_timing(_timings, _started_at, _previous_at, "golf")
        if _golf_stage_incomplete is not None:
            return await _serve_incomplete_build(_golf_stage_incomplete)

        # === SCORE EVENT CONCEPTS (UFC cards, …) ===  #999 B3 / L2-84
        # Additive candidate plumbing — UFC cards surface on the sports tab/feed as
        # rankable concepts (the "UFC 329 wasn't bubbling" gap). Gated on
        # include_events, so the futures-only feed audit never sees them.
        _skip_concepts = not include_events
        _concept_sport_filter: tuple[str, ...] | None = None
        if static_tag_filter:
            # UX-P177: this gate used to be the WHOLE tag story. It decided
            # whether to RUN the tier — against a hand-written allowlist that had
            # already lost `cycling` — and then built the tier with no filter at
            # all, so the concept stream was gated by the sport tag and never
            # filtered by it. Measured on production 2026-08-29:
            # `?tags=["sport:mma"]` served 16 concepts of which 5 were foreign,
            # `?tags=["sport:motorsports"]` served the SAME 16 of which 12 were,
            # and `?tags=["sport:cycling"]` served 0 while the Vuelta sat on the
            # other two. Both halves are now one function, derived from
            # `CONCEPT_SOURCES`, so the alias vocabulary cannot fork again.
            #
            # The cache key already carried the tag tuple, so it was never the
            # bug and is unchanged — the BUILDER is what ignored the tag.
            from app.utils.event_concept_population import concept_filter_for_tags

            _tag_skip, _concept_sport_filter = concept_filter_for_tags(
                static_tag_filter
            )
            _skip_concepts = _skip_concepts or _tag_skip
        if category is not None:
            # Q472 (CERT-542): the gate above was the whole category story too,
            # and it said nothing — so `/categories/economics` built the concept
            # tier with NO filter and appended UFC cards and grand tours to an
            # economics page. Asked of the module that owns the vocabulary, for
            # the reason the paragraph above gives: `feed.py` is where a second
            # copy of this list goes to lose `cycling`.
            from app.utils.event_concept_population import (
                concept_filter_for_category,
                narrow_concept_filters,
            )

            _cat_skip, _cat_concept_filter = concept_filter_for_category(category)
            if _cat_skip:
                _skip_concepts = True
            else:
                # Both a tag and a category may have spoken. A category page
                # carrying a sport tag admits only what BOTH name; an empty
                # intersection is a page with no concept tier, never the union
                # of two filters.
                #
                # Q474 (CERT-561): that intersection was written here over the
                # two filters' LITERAL STRINGS, and `CONCEPT_SOURCES` registers
                # two names for one source on purpose — `category=mma` against
                # `tags=["sport:ufc"]` intersected `("mma",)` with `("ufc",)` to
                # empty and skipped the tier for a request whose halves name the
                # same UFC source. Asked of the module that owns the vocabulary,
                # which resolves both sides to source IDENTITY before comparing
                # them, for the same reason the paragraph above gives: an alias
                # is a way of saying a source, not the source.
                _narrow_skip, _concept_sport_filter = narrow_concept_filters(
                    _concept_sport_filter, _cat_concept_filter
                )
                _skip_concepts = _skip_concepts or _narrow_skip
        if my_teams_only:
            # ux/1070 item 1: My Stuff's follow list is a third claim about this
            # tier, and it is the one that closes by default — see
            # `_my_stuff_follows` above. Narrowed through the same
            # source-identity intersection the tag and category claims use, so a
            # viewer who follows MMA gets the UFC source and nothing else, and a
            # viewer who follows neither MMA nor motorsports nor cycling gets no
            # concept tier at all rather than the global one.
            from app.utils.event_concept_population import (
                concept_filter_for_follows,
                narrow_concept_filters as _narrow_concept_filters,
            )

            _follow_skip, _follow_filter = concept_filter_for_follows(
                _my_stuff_follows
            )
            if _follow_skip:
                _skip_concepts = True
            else:
                _narrow_skip, _concept_sport_filter = _narrow_concept_filters(
                    _concept_sport_filter, _follow_filter
                )
                _skip_concepts = _skip_concepts or _narrow_skip
        # #10574 (#1459): inside the same budget. Unlike golf, the concept
        # build runs inline on THIS request's session (under the shared
        # cache's lock), so an expiry — while waiting on another request's
        # build, reading Redis, building, or publishing — ends with the same
        # finite rollback-or-invalidate as the events half, and the session is
        # never used again. Another request's build is never cancelled by
        # ours; an artifact it (or we) finished before the expiry may stay in
        # the shared cache — that is plain shared data, not this page.
        _concept_stage_incomplete: str | None = None
        _concepts_budget_s = _feed_budget_remaining_s() if not _skip_concepts else 0.0
        if not _skip_concepts and _concepts_budget_s <= 0:
            _concept_stage_incomplete = "concepts_budget"
        elif not _skip_concepts:
            _concepts_deadline = asyncio.timeout(_concepts_budget_s)
            try:
                # #2143: the concept build is principal-INDEPENDENT — it takes
                # `ctx` and never reads it (zero occurrences in its body), and it
                # returns plain dicts, no ORM rows. It cost 865-1249ms on EVERY
                # cold build, per principal, for a bit-identical result. Share it
                # across principals, keyed only on its real inputs: the sport
                # filter and a coarse clock bucket.
                #
                # LAT-P104: that bucket was a 30-second literal against a 60-second
                # TTL, so the key turned twice per TTL and every turn threw away an
                # artifact that was still fresh — the fleet paid the ~1s stage
                # rebuild twice a minute when once is the floor. It now comes from
                # `clock_bucket_s()` (one hour, clamped never to be finer than the
                # live TTL), which is the coarsest grid that still lands exactly on
                # every boundary this build's `now` actually moves on: the three
                # consumers are `marquee_pin_state` (windows open at UTC midnight,
                # expire at UTC 12:00), `_score_event_concept` and
                # `_concept_headline` (both read `now.date()` and nothing finer).
                # `list_all_concepts` takes no clock at all. Staleness is unchanged
                # — it was and remains `min(TTL, bucket)`, i.e. the 60s TTL.
                #
                # `_score_event_concepts` itself is untouched — several suites
                # read it with `inspect.getsource`, and the sharing belongs at the
                # call site anyway, where the principal-independence of the inputs
                # is visible.
                from app.utils.principal_independent_cache import (
                    clock_bucket_s as _shared_clock_bucket_s,
                    get_or_build as _shared_get_or_build,
                    time_bucket as _shared_time_bucket,
                )

                # The ONE value this build is a function of. `sport` (the
                # ?sport= param) keeps precedence; the derived filter speaks
                # only when the caller named no sport, which is what all three
                # readers of this path do — `/categories/[slug]` and
                # `RelatedByTag` send `tags` or `category` and nothing else.
                _concept_build_filter = sport or _concept_sport_filter

                # Q472 (CERT-542): the key used to stand in for that argument
                # with the two things it was DERIVED from (`sport` and the tag
                # tuple). A third derivation source makes the stand-in wrong
                # rather than merely indirect — `?category=mma` and plain
                # Discover carry the same sport and the same (empty) tags, build
                # DIFFERENT artifacts, and would have shared one entry: whichever
                # arrived first would publish its answer to the other, so a
                # category browse could serve Discover's whole concept tier, or
                # Discover could serve one category's slice of it. Key on the
                # argument itself and the stand-in is retired. Normalised so the
                # string and one-tuple spellings of one filter still share, and
                # bounded by construction: a category that names no source skips
                # above and never reaches this key at all.
                _concept_key = (
                    ("all",)
                    if not _concept_build_filter
                    else (_concept_build_filter,)
                    if isinstance(_concept_build_filter, str)
                    else tuple(sorted(_concept_build_filter)),
                    _shared_time_bucket(now, _shared_clock_bucket_s()),
                )

                async def _build_concepts():
                    return await _score_event_concepts(
                        db, now, _concept_build_filter, ctx
                    )

                async with _concepts_deadline:
                    concept_items = await _shared_get_or_build(
                        "concepts",
                        _concept_key,
                        _build_concepts,
                        reuse_sink=_shared_reuse,
                    )
                concept_items = _drop_dismissed_keyed_items(
                    concept_items or [], ctx=ctx, my_teams_only=my_teams_only
                )
                # #1927 — same dial as events/futures, applied on THIS side of
                # the principal-independent cache (see the pass's docstring).
                concept_items = _rank_keyed_items_by_sport_affinity(
                    concept_items, ctx=ctx, my_teams_only=my_teams_only
                )
                if concept_items:
                    feed_items.extend(concept_items)
            except Exception as e:
                if not _concepts_deadline.expired():
                    logger.error(
                        "Feed: event-concept scoring failed, partial feed: %s", e
                    )
            if _concepts_deadline.expired():
                _concept_stage_incomplete = "concepts_timeout"
        if _concept_stage_incomplete is not None:
            logger.warning(
                "Feed: event concepts did not finish inside the request budget "
                "(%s) — serving last-good or unavailable, never a partial build "
                "(#10574)",
                _concept_stage_incomplete,
            )
            await _release_incomplete_build(
                _concept_stage_incomplete,
                session_cancelled=_concept_stage_incomplete == "concepts_timeout",
            )
        _previous_at = _record_feed_timing(_timings, _started_at, _previous_at, "concepts")
        if _concept_stage_incomplete is not None:
            return await _serve_incomplete_build(_concept_stage_incomplete)

        # === SCORE FUTURES ===
        # Queue 271 (#1459): futures scoring is the slow, DB-bound stage that hangs a
        # cold build. Bound it to the time remaining under the total request budget so
        # a pathological build degrades to the valid events-only feed rather than a 30s
        # Heroku router H12. On timeout we roll back (the cancelled query may leave the
        # session mid-statement) and serve the partial feed.
        _is_sports_mode = (mode or "").lower() == "sports"

        # Queue 283 (C80): track whether the futures stage completed. A build whose
        # futures scoring timed out, was skipped for budget, or errored is DEGRADED
        # — it must still be returned to this caller (and any coalesced waiters) but
        # must NOT become shared truth (no process last-good, no Redis fresh/stale),
        # so the next same-key request rebuilds instead of pinning a truncated feed.
        # Degradation is an explicit stage result, never inferred from item count.
        _build_quality = "complete"
        _degraded_reason: str | None = None

        # Futures scoring draws from the SAME one absolute request budget the
        # singleflight waiter and cold-compute admission consumed above (Queue
        # 280) — never a fresh deadline — so total elapsed stays below the router
        # cutoff even after a long coalesce wait.
        _futures_budget_s = _feed_budget_remaining_s

        if include_futures and _futures_budget_s() <= 0.5:
            logger.warning(
                "Feed: no time budget left for futures scoring — serving events-only "
                "partial feed (#1459)"
            )
            _build_quality = "degraded"
            _degraded_reason = "futures_skipped_budget"
        elif include_futures:
            try:
                if _is_sports_mode:
                    # Sports mode: skip the expensive Discover scoring pipeline
                    # (10 candidate pool queries + editorial recall + interestingness
                    # cache). Instead, run a single fast query for top sports futures.
                    futures_items = await asyncio.wait_for(
                        _score_sports_mode_futures(
                            db,
                            now,
                            sport,
                            ctx,
                            my_teams_only=my_teams_only,
                            my_team_names=my_team_names,
                            my_team_sport_categories=my_team_sport_categories,
                            share_inputs=not debug and not exclude_reviewed,
                            timing_records=_timings,
                            timing_started_at=_started_at,
                        ),
                        timeout=_futures_budget_s(),
                    )
                else:
                    # Queue 305 (#1475): capture the primary pass's loaded, ordered
                    # candidate base so the #1090 broaden re-score can reuse it
                    # instead of re-paying the ~494ms market_load SELECT.
                    _primary_base_capture: dict = {}
                    # LAT-P105 (#1459): the relaxed config is a pure function of
                    # the strict one, so it is derived BEFORE the pass instead of
                    # after it. That is the whole trick — knowing the broaden
                    # thresholds up front lets the ONE loop below gate on them and
                    # record, per market, whether the strict pair would also have
                    # admitted it. Measured: the second pass this replaces was
                    # ~383ms of every cold Discover build, and it was invisible to
                    # every instrument because it passed no `timing_records`.
                    _relaxed_config = _broaden_relaxed_config(discover_config)
                    _fuse_broaden = _fused_broaden_enabled()
                    _broaden_capture: dict = {}
                    futures_items = await asyncio.wait_for(
                        _score_futures(
                            db,
                            now,
                            sport,
                            ctx,
                            my_teams_only=my_teams_only,
                            my_team_names=my_team_names,
                            my_team_sport_categories=my_team_sport_categories,
                            tag_filter=dynamic_tag_filter or None,
                            static_tag_filter=static_tag_filter or None,
                            category_filter=category,
                            timing_records=_timings,
                            timing_started_at=_started_at,
                            config=discover_config,
                            capture_base=_primary_base_capture,
                            broaden_config=(
                                _relaxed_config if _fuse_broaden else None
                            ),
                            capture_broadened=(
                                _broaden_capture if _fuse_broaden else None
                            ),
                        ),
                        timeout=_futures_budget_s(),
                    )

                    # #1090: broaden recall when the post-filter pool collapses. The
                    # Open golf week + summer break strands real, open markets behind
                    # the freshness/no-movement filters that keep the feed lively
                    # in-season, so after seen-suppression the user hits "all caught
                    # up" in ~a dozen cards (mostly golf). When the pool is thin,
                    # re-score ONCE with relaxed no-movement / no-resolution windows
                    # and merge in only the NEW markets — existing ones keep their
                    # original, un-penalized score. Fires only when thin, so the
                    # in-season pipeline is untouched.
                    if len(futures_items) < _THIN_FUTURES_POOL_FLOOR:
                        if _fuse_broaden:
                            # LAT-P105: already built, by the pass above, for the
                            # cost of three comparisons per market. The thin-pool
                            # test still gates the MERGE, so a fat pool serves the
                            # strict pool exactly as it did before.
                            broadened = _broaden_capture.get("items") or []
                        else:
                            # Legacy two-pass path (`FEED_FUSED_BROADEN_PASS=0`).
                            # Kept whole: it is the rollback, and it is what the
                            # identity test compares the fused output against.
                            #
                            # The broaden pass is best-effort: if it exceeds the
                            # remaining budget, keep the primary futures rather
                            # than losing them.
                            try:
                                broadened = await asyncio.wait_for(
                                    _score_futures(
                                        db,
                                        now,
                                        sport,
                                        ctx,
                                        my_teams_only=my_teams_only,
                                        my_team_names=my_team_names,
                                        my_team_sport_categories=(
                                            my_team_sport_categories
                                        ),
                                        tag_filter=dynamic_tag_filter or None,
                                        static_tag_filter=static_tag_filter or None,
                                        category_filter=category,
                                        config=_relaxed_config,
                                        # Queue 305 (#1475): reuse the primary
                                        # pass's already-hydrated base (skips the
                                        # redundant market_load SELECT); falls back
                                        # to a fresh load if the primary somehow
                                        # captured nothing.
                                        preloaded_base=_primary_base_capture or None,
                                    ),
                                    timeout=_futures_budget_s(),
                                )
                            except asyncio.TimeoutError:
                                broadened = []
                                logger.warning(
                                    "Feed #1090 broaden: exceeded remaining budget — "
                                    "keeping primary futures (#1459)"
                                )
                        base_n = len(futures_items)
                        futures_items, added = _merge_broadened_futures(
                            futures_items, broadened
                        )
                        if added:
                            logger.info(
                                "Feed #1090 broaden: thin pool %d < %d, relaxed pass "
                                "added %d markets",
                                base_n,
                                _THIN_FUTURES_POOL_FLOOR,
                                len(added),
                            )

                feed_items.extend(_dedupe_futures_by_canonical(futures_items))
            except asyncio.TimeoutError:
                # Primary futures scoring exceeded the request budget — serve the
                # events feed we already built rather than a 30s router H12 (#1459).
                logger.warning(
                    "Feed: futures scoring exceeded the %dms request budget — serving "
                    "events-only partial feed (#1459)",
                    _rc.FEED_TOTAL_BUDGET_MS,
                )
                _build_quality = "degraded"
                _degraded_reason = "futures_timeout"
                try:
                    await db.rollback()
                except Exception:
                    pass
            except Exception as e:
                logger.error(
                    "Feed: futures scoring failed, returning partial feed: %s",
                    e,
                    exc_info=True,
                )
                _build_quality = "degraded"
                _degraded_reason = "futures_error"
                import sentry_sdk

                sentry_sdk.capture_exception(e)
        _previous_at = _record_feed_timing(_timings, _started_at, _previous_at, "futures")

        # === MANDATORY HUMAN REVIEW, inside the one request budget (#10530) ===
        # This stage is NOT optional steering: `needs_design_fix` /
        # `needs_data_fix` decisions DROP cards, so a build that skipped it
        # could hand a reader a card a human already ruled bad. It used to be
        # awaited with no deadline after the futures stage had already spent the
        # budget — a stalled decisions query held the whole response past it.
        # Now it draws the time REMAINING under the same absolute budget:
        #   * nothing left  -> it is not started at all (no Redis read, no SQL);
        #   * time runs out -> the deadline cancels the query, the session gets a
        #     finite rollback-or-invalidate, and nothing after it touches `db`.
        # Either way the build is incomplete and is NOT served: see the terminal
        # just below. An outer request cancellation is not a timeout and
        # propagates as itself (the leader guard releases the singleflight).
        # The call stays a statement in `get_feed`'s own body: the #6444
        # ordering guard compares its line against the publish step.
        _review_incomplete: str | None = None
        _review_budget_s = _feed_budget_remaining_s()
        if _review_budget_s <= 0:
            if feed_items:
                _review_incomplete = "review_budget"
        else:
            try:
                async with asyncio.timeout(_review_budget_s):
                    await _apply_manual_review_decisions(
                        db,
                        feed_items,
                        share_inputs=not debug and not exclude_reviewed,
                    )
            except TimeoutError:
                _review_incomplete = "review_timeout"
                logger.warning(
                    "Feed: review decisions did not finish inside the remaining "
                    "%.2fs of the request budget — serving last-good or "
                    "unavailable, never the unreviewed build (#10530)",
                    _review_budget_s,
                )
        if _review_incomplete is not None:
            await _release_incomplete_build(
                _review_incomplete,
                session_cancelled=_review_incomplete == "review_timeout",
            )
        _previous_at = _record_feed_timing(
            _timings, _started_at, _previous_at, "review_decisions"
        )

        if _review_incomplete is not None:
            # The unreviewed build goes nowhere: see `_serve_incomplete_build`.
            return await _serve_incomplete_build(_review_incomplete)

        # === QUALITY FLOOR: drop all-0% cards (#240 Item 4) ===
        # A card whose every outcome reads 0% is never interesting (stale/settled
        # markets that leaked with status='open'). Applied in every mode, before
        # ranking, so no client can be served a dead card.
        feed_items, _zero_dropped = _suppress_zero_probability_cards(feed_items)
        if _zero_dropped:
            logger.info("Feed: suppressed %d all-0%% probability card(s)", _zero_dropped)

        # === RANK, DIVERSIFY, BUNDLE, LEAD ===
        # The whole display chain now lives in `apply_discover_display_chain`
        # (#1923) so the blend-ratification instrument runs the SAME build
        # instead of a second copy that stops at the sort. Read that function
        # for what happens here and why — this call site is deliberately thin.
        #
        # The reviewed-key load is hoisted ABOVE the chain because the chain
        # does no I/O. That moves the two awaits out of the `reviewed_filter`
        # timing bucket and into `ranking`'s span; the bucket still exists and
        # still measures the filter itself. `exclude_reviewed` is admin/debug
        # only, so no served request changes shape.
        reviewed_filter = None
        reviewed_keys = None
        effective_reviewer = None
        if exclude_reviewed:
            # Resolve reviewer: when "native" and authenticated via Bearer token,
            # use the admin's email for per-user reviewed state.
            effective_reviewer = reviewer
            if reviewer == "native":
                admin_email = await _resolve_admin_email(request, db)
                if admin_email:
                    effective_reviewer = admin_email

            reviewed_keys = await _load_reviewed_ranking_keys(
                db,
                reviewer=effective_reviewer,
                surface=reviewed_surface,
            )

        def _chain_timing(stage: str) -> None:
            nonlocal _previous_at
            _previous_at = _record_feed_timing(
                _timings, _started_at, _previous_at, stage
            )

        # #10290: ONE set of chain arguments, read by the chain and, when an
        # in-process caller armed a display capture, by the capture — so the
        # replay can never be handed arguments the build did not use.
        _chain_kwargs = dict(
            limit=limit,
            ctx=ctx,
            event_pct=event_pct,
            include_events=include_events,
            my_teams_only=my_teams_only,
            sports_mode=_is_sports_mode,
            reviewed_keys=reviewed_keys,
            now=now,
        )
        # Ruling 190 (#11937): the two game-reason signals that need the
        # database (a live game's last-15-minute move, a finished game's teams'
        # futures moves) are read here, once each, because the display chain
        # below is synchronous. Only when that chain will run the reason pass.
        if (
            event_pct is not None
            and event_pct < 0.3
            and not my_teams_only
            and needs_game_signals()
        ):
            try:
                await annotate_game_signals(db, feed_items, now)
            except Exception:  # noqa: BLE001 — a failed read keeps the pregame/upset reasons (gotcha #42)
                logger.warning("Discover game-reason signals failed; using card values only", exc_info=True)
            _previous_at = _record_feed_timing(
                _timings, _started_at, _previous_at, "game_signals"
            )
        # Passive: ``None`` on every HTTP request (the arm lives in the ASGI
        # scope, which no header or query parameter can reach), and a capture
        # that cannot record refuses itself rather than touching the build.
        _capture = display_capture_from_request(request)
        if _capture is not None:
            _capture.record_chain_entry(
                feed_items,
                chain_kwargs=_chain_kwargs,
                request_facts={
                    "mode": mode,
                    "sport": sport,
                    "category": category,
                    "tags": tags,
                    "include_events": include_events,
                    "include_futures": include_futures,
                    "my_teams_only": my_teams_only,
                    "event_pct": event_pct,
                    "limit": limit,
                    "offset": offset,
                    "edition": _edition_request,
                    "debug": debug,
                    "exclude_reviewed": exclude_reviewed,
                    "principal_user": feed_user is not None,
                    "principal_session": feed_session_id is not None,
                    "cache_status": _cache_status,
                    "build_quality": _build_quality,
                    "degraded_reason": _degraded_reason,
                    "collections_enabled": _collections_enabled,
                    "edition_policy": _edition_policy,
                    "discover_config": discover_config,
                },
            )

        feed_items, _chain_meta = apply_discover_display_chain(
            feed_items, timing_cb=_chain_timing, **_chain_kwargs
        )
        if _capture is not None:
            _capture.record_chain_exit(feed_items, _chain_meta)

        # #13013 (Rulings 256: B & 267: A): Sports "All" four-block order
        # (live -> starting within 6h -> recent finals -> futures shelf) and
        # approved major/minor league classification (`sports_all_tucked: True`
        # on minor-league event cards for Builder C's "and more" control).
        # Applies ONLY to Sports "All" (mode=sports, no sport/category/tag
        # filter, not My Stuff).
        if (
            _is_sports_mode
            and not sport
            and not category
            and not tags
            and not my_teams_only
        ):
            from app.utils.sports_all_order import (
                mark_sports_all_tucked,
                order_sports_all_feed,
            )

            _followed_ids = (
                {
                    tid
                    for tid, rels in ctx.team_relations.items()
                    if "follow" in rels or "local" in rels or "alma_mater" in rels
                }
                if ctx.team_relations
                else None
            )
            if include_futures:
                _live_size_scores = await _load_live_sports_size_scores(db, feed_items)
                feed_items = order_sports_all_feed(
                    feed_items,
                    now=now,
                    followed_team_ids=_followed_ids or None,
                    pinned_event_ids=(
                        set(ctx.pinned_event_ids) if ctx.pinned_event_ids else None
                    ),
                    game_size_scores=_live_size_scores or None,
                )
                if _capture is not None:
                    _capture.abandon("sports_all_order")
            else:
                # #13887 / #4454: `mode=sports&include_futures=false` powers the
                # website's Finished lookup and keeps display-chain order, while
                # still stamping minor-league `sports_all_tucked` metadata.
                feed_items = mark_sports_all_tucked(
                    feed_items,
                    followed_team_ids=_followed_ids or None,
                    pinned_event_ids=(
                        set(ctx.pinned_event_ids) if ctx.pinned_event_ids else None
                    ),
                )

        # #12091 (Decide 32-A): movement orders the concept cards. Dark unless
        # DISCOVER_CONCEPT_MOVEMENT is on; Discover deck only. A permutation of
        # the theme-bundle seats on the full deck, before collections, round-ups
        # and the opening seating — which keeps the bundles' relative order.
        from app.utils.concept_movement import (
            apply_concept_movement,
            concept_movement_enabled,
        )

        if concept_movement_enabled() and _feed_is_discover_deck(
            mode=mode,
            sport=sport,
            category=category,
            tags=tags,
            my_teams_only=my_teams_only,
            include_events=include_events,
            include_futures=include_futures,
        ):
            _before_concepts = feed_items
            # No `db`: the read runs on its own session, so a slow read can
            # never leave this request's session dirty (#10530).
            feed_items = await apply_concept_movement(
                feed_items,
                now=now,
                budget_s=min(1.0, _feed_budget_remaining_s()),
            )
            if _capture is not None and feed_items is not _before_concepts:
                # The offline replay does not run this stage.
                _capture.abandon("concept_movement")

        if exclude_reviewed:
            reviewed_filter = {
                "enabled": True,
                "reviewer": effective_reviewer,
                "surface": reviewed_surface,
                "reviewed_key_count": len(reviewed_keys or ()),
                "filtered_count": _chain_meta["reviewed_filtered_count"],
            }

        if _collections_enabled:
            feed_items = await add_feed_collections(
                db,
                feed_items,
                rank_key=_rank_key,
                page_window=DISCOVER_COMPOSITION_WINDOW,
                budget_seconds=_feed_budget_remaining_s(),
                observe=(
                    _capture.record_collections if _capture is not None else None
                ),
            )
            _previous_at = _record_feed_timing(
                _timings, _started_at, _previous_at, "collections"
            )

        if _theme_refs_enabled:
            # #9925: on the full deck, before the pin and seating take bodies
            # from it. Returns `feed_items` itself when no theme is published.
            _before_theme_refs = feed_items
            feed_items = await attach_theme_collection_refs(
                feed_items,
                published=_published_themes,
                budget_seconds=_feed_budget_remaining_s(),
            )
            if _capture is not None and feed_items is not _before_theme_refs:
                # The offline replay does not run this stage, so a deck it
                # touched could never verify.
                _capture.abandon("theme_collection_refs")
            _previous_at = _record_feed_timing(
                _timings, _started_at, _previous_at, "theme_refs"
            )

        from app.utils.roundup_containers import (
            ROUNDUP_PREWARM_STAGE_BUDGET_SECONDS,
            ROUNDUP_READ_BUDGET_SECONDS,
            add_roundup_feed_items,
            roundup_feed_enabled,
        )

        _base_feed_items_without_machinery = None
        if roundup_feed_enabled(
            mode=mode,
            include_events=include_events,
            include_futures=include_futures,
            my_teams_only=my_teams_only,
            debug=debug or exclude_reviewed,
            category=category,
            sport=sport,
        ):
            _before_roundups = feed_items
            feed_items = await add_roundup_feed_items(
                db,
                feed_items,
                page_window=DISCOVER_COMPOSITION_WINDOW,
                budget_seconds=_feed_budget_remaining_s(),
                stage_budget_seconds=(
                    ROUNDUP_PREWARM_STAGE_BUDGET_SECONDS
                    if _prewarm_rebuild
                    else ROUNDUP_READ_BUDGET_SECONDS
                ),
                now=now,
                returning_reader=(
                    not _prewarm_rebuild and is_returning_reader(ctx)
                ),
                seen_card_keys=(
                    set(ctx.recent_seen_keys) | set(ctx.recent_dismissed_keys)
                ),
                seen_futures_ids=(
                    set(ctx.recent_seen_futures_ids)
                    | set(ctx.recent_dismissed_futures_ids)
                ),
                seen_event_ids=(
                    set(ctx.recent_seen_event_ids)
                    | set(ctx.recent_dismissed_event_ids)
                ),
                include_machinery=False,
            )
            if _include_machinery_feed:
                # Keep the single shared page-base 1.0.6-safe (Ruling 252: A).
                # Captured ONLY when machinery=1 actually runs so non-machinery
                # builds (including edition-pinned builds with switches off) are
                # byte-for-byte unchanged.
                _base_feed_items_without_machinery = list(feed_items)
                feed_items = await add_roundup_feed_items(
                    db,
                    feed_items,
                    page_window=DISCOVER_COMPOSITION_WINDOW,
                    budget_seconds=_feed_budget_remaining_s(),
                    stage_budget_seconds=ROUNDUP_READ_BUDGET_SECONDS,
                    now=now,
                    returning_reader=is_returning_reader(ctx),
                    seen_card_keys=(
                        set(ctx.recent_seen_keys) | set(ctx.recent_dismissed_keys)
                    ),
                    seen_futures_ids=(
                        set(ctx.recent_seen_futures_ids)
                        | set(ctx.recent_dismissed_futures_ids)
                    ),
                    seen_event_ids=(
                        set(ctx.recent_seen_event_ids)
                        | set(ctx.recent_dismissed_event_ids)
                    ),
                    include_machinery=True,
                    machinery_only=True,
                    include_preview=_include_machinery_preview or _include_machinery_feed,
                    apply_opening_mix=bool(_opening_seating),
                    defer_odd_from_first_three=_defer_odd_for_new_reader,
                )
            if _capture is not None and feed_items is not _before_roundups:
                _capture.abandon("roundup_containers")
            _previous_at = _record_feed_timing(
                _timings, _started_at, _previous_at, "roundups"
            )
        feed_items = _filter_dismissed_bundle_items(
            feed_items, ctx, my_teams_only=my_teams_only
        )
        if _defer_odd_for_new_reader:
            from app.utils.discover_odd_filter import defer_odd_cards_from_first_seats

            feed_items = defer_odd_cards_from_first_seats(feed_items)

        # T4-B2 / #5102: the pin, on the BUILD path. Applied to ``feed_items``
        # before the slice below, which is the only placement that works —
        # reordering after the window has been taken would reorder twenty cards
        # within a page chosen from the wrong list, which looks like a fix and
        # is not one.
        #
        # Nothing needs to override the edition token afterwards: it is a hash
        # of ordered membership and the manifest holds exactly that membership
        # in exactly that order, so ``feed_edition_token(feed_items)`` below
        # re-derives the requested token by construction. If that identity ever
        # broke, the token would stop matching the pin, and
        # ``test_a_pinned_build_re_derives_the_very_token_it_was_asked_for``
        # fails rather than a reader silently seeing a new edition.
        #
        # #5105: a SEATED build composes HERE instead — the same seam, the FINAL
        # full deck (collections included), before the token and the slice.
        # `compose_opening_edition` owns the whole transition: hold a compliant
        # pin (pinned order, current bodies), or retire it whole and seat the
        # CURRENT deck, fresh entrants included; seat the deck when nothing was
        # requested. It never rescores, drops or edits a card. An unsupported
        # deck is not served flat: it is this build's truthful refusal.
        #
        # ``feed_items`` STAYS the raw full deck on a seated build: it is what
        # the venue attach and the scrub below run over and what the page base
        # stores (every base read composes it at its own clock). A HELD pin
        # serves a subset of it — newcomers wait for the next edition — so the
        # served list is ``_served_items`` and the page is cut from that.
        _opening = None
        _served_items = feed_items
        _continuation_start = None
        if _opening_seating:
            # A seated build is never a complete display capture. The recorder
            # would mark ``expected`` complete from the RAW full deck while the
            # response is cut from the SEATED (or held-subset) ``_served_items``,
            # and the replay's baseline arm neither seats nor declares a seating
            # policy — so either list would be an oracle the replay contradicts.
            # Abandoned here, explicitly, before any hook can record; the served
            # response itself is unaffected.
            if _capture is not None:
                _capture.abandon(_OPENING_SEATING_CAPTURE_UNSUPPORTED)
            _pin_manifest = (
                await _read_edition_manifest() if _edition_request else None
            )
            _opening = compose_opening_edition(
                feed_items,
                _pin_manifest,
                requested_token=_edition_request,
                requested_policy=_edition_policy,
                now=now,
                defer_odd_from_first_three=_defer_odd_for_new_reader,
            )
            _log_opening_outcome(
                _opening,
                path="fresh_build",
                input_count=len(feed_items),
                request_now=now,
                request_shape=_opening_log_shape,
                reader_kind=_opening_reader_kind,
                request_obj=request,
            )
            if not _opening.usable:
                await _release_incomplete_build(
                    "opening_unsupported", session_cancelled=False
                )
                return await _serve_incomplete_build(
                    "opening_unsupported", durable=False
                )
            _served_items = _opening.items
            _continuation_start = _opening.continuation_start
            _edition_status = _opening.edition_status if _edition_request else None
        elif _edition_request:
            _pin_manifest = await _read_edition_manifest()
            _pin_now = time.time()
            _pin_items, _edition_status = apply_pinned_edition(
                feed_items,
                _pin_manifest,
                requested_policy=_edition_policy,
                now=_pin_now,
            )
            if _edition_status == EDITION_STATUS_PINNED and _pin_items is not None:
                feed_items = _pin_items
                _served_items = feed_items
            if _capture is not None:
                _capture.record_edition(
                    manifest=_pin_manifest,
                    requested_policy=_edition_policy,
                    now=_pin_now,
                    status=_edition_status,
                    items=feed_items,
                )

        _previous_at = _record_feed_timing(
            _timings, _started_at, _previous_at, "opening_seating"
        )
        total = len(_served_items)
        paginated = _served_items[offset : offset + limit]

        debug_payload = None
        if debug:
            email_ground_truth_items: list[dict] = []
            external_curator_items: list[dict] = []
            ground_truth_items = load_default_ground_truth_items()
            if debug_ground_truth:
                email_ground_truth_report = await asyncio.to_thread(
                    load_polymarket_email_ground_truth_report_from_env,
                    now=now,
                )
                external_curator_report = await asyncio.to_thread(
                    load_external_curator_ground_truth_report_from_env,
                    now=now,
                )
                persisted_external_curator_report = (
                    await load_persisted_external_curator_ground_truth_report(db, now=now)
                )
                external_curator_report = merge_external_curator_ground_truth_reports(
                    [external_curator_report, persisted_external_curator_report],
                    now=now,
                )
                email_ground_truth_items = email_ground_truth_report["items"]
                external_curator_items = external_curator_report["items"]
                ground_truth_items = (
                    ground_truth_items + email_ground_truth_items + external_curator_items
                )
            debug_payload = build_feed_quality_debug(
                paginated,
                ground_truth_items=ground_truth_items,
                top_n=min(20, len(paginated)),
            )
            if debug_ground_truth:
                await _attach_missing_ground_truth_traces(
                    db, debug_payload["missing_ground_truth"], now
                )
                debug_payload["missing_ground_truth_summary"] = (
                    apply_db_trace_missing_ground_truth_triage(
                        debug_payload["missing_ground_truth"]
                    )
                )
                email_missing_ground_truth = find_missing_ground_truth_items(
                    debug_payload["items"],
                    email_ground_truth_items,
                    limit=80,
                )
                await _attach_missing_ground_truth_traces(
                    db, email_missing_ground_truth, now
                )
                email_missing_ground_truth_summary = (
                    apply_db_trace_missing_ground_truth_triage(email_missing_ground_truth)
                )
                email_metadata = email_ground_truth_report["metadata"]
                email_summary = summarize_polymarket_email_ground_truth(
                    debug_payload["items"],
                    email_ground_truth_items,
                )
                debug_payload["email_ground_truth"] = {
                    **email_metadata,
                    "total": email_summary["total"],
                    "top20_hits": email_summary["top20_hits"],
                    "top50_hits": email_summary["top50_hits"],
                    "missing": email_summary["missing"],
                    "hit_rate_50": email_summary["hit_rate_50"],
                    "hits": email_summary["hits"][:20],
                    "missing_items": email_summary["missing_items"][:50],
                    "db_trace_bucket_counts": email_missing_ground_truth_summary[
                        "bucket_counts"
                    ],
                }
                debug_payload["email_ground_truth_misses"] = email_missing_ground_truth
                external_curator_missing = find_missing_ground_truth_items(
                    debug_payload["items"],
                    external_curator_items,
                    limit=80,
                )
                await _attach_missing_ground_truth_traces(db, external_curator_missing, now)
                external_curator_missing_summary = (
                    apply_db_trace_missing_ground_truth_triage(external_curator_missing)
                )
                external_summary = summarize_polymarket_email_ground_truth(
                    debug_payload["items"],
                    external_curator_items,
                )
                debug_payload["external_curator_ground_truth"] = {
                    **external_curator_report["metadata"],
                    "total": external_summary["total"],
                    "top20_hits": external_summary["top20_hits"],
                    "top50_hits": external_summary["top50_hits"],
                    "missing": external_summary["missing"],
                    "hit_rate_50": external_summary["hit_rate_50"],
                    "hits": external_summary["hits"][:20],
                    "missing_items": external_summary["missing_items"][:50],
                    "db_trace_bucket_counts": external_curator_missing_summary[
                        "bucket_counts"
                    ],
                }
                debug_payload["external_curator_ground_truth_misses"] = (
                    external_curator_missing
                )
            else:
                empty_ground_truth = {
                    "total": 0,
                    "top20_hits": 0,
                    "top50_hits": 0,
                    "missing": 0,
                    "hit_rate_50": 0,
                    "hits": [],
                    "missing_items": [],
                    "db_trace_bucket_counts": {},
                    "skipped": True,
                }
                debug_payload["email_ground_truth"] = empty_ground_truth
                debug_payload["email_ground_truth_misses"] = []
                debug_payload["external_curator_ground_truth"] = empty_ground_truth
                debug_payload["external_curator_ground_truth_misses"] = []
        _previous_at = _record_feed_timing(_timings, _started_at, _previous_at, "debug")

        # #5811: a game card the venue already graded says who won, as its event
        # page does. Over ``feed_items`` (the page base every page is sliced
        # from) and before the Redis write, so a cached page carries it too.
        _venue_before = (
            _capture.venue_fields_before(feed_items) if _capture is not None else None
        )
        _venue_branch = await _attach_feed_venue_settlement(db, feed_items, now)
        if _base_feed_items_without_machinery is not None:
            _served_item_ids = {id(item) for item in feed_items}
            _folded_out_base_items = [
                b for b in _base_feed_items_without_machinery if id(b) not in _served_item_ids
            ]
            if _folded_out_base_items:
                await _attach_feed_venue_settlement(db, _folded_out_base_items, now)
        if _capture is not None:
            _capture.record_venue_settlement(feed_items, _venue_before, _venue_branch)
        _previous_at = _record_feed_timing(
            _timings, _started_at, _previous_at, "venue_settlement"
        )

        # Remove internal sort/debug keys.
        #
        # LAT-P141: over ``feed_items``, not ``paginated``. ``paginated`` is a
        # window onto the SAME dict objects, so this is a strict superset of
        # what it scrubbed before — the returned page is byte-identical — and it
        # is what makes the whole list publishable as a page base. Scrubbing
        # only the window and then storing the list would have shipped
        # ``_rank_score`` and friends to every reader of page 2.
        for item in feed_items:
            _publish_feed_item(item)
        if _base_feed_items_without_machinery is not None:
            _published_item_ids = {id(item) for item in feed_items}
            for _b_item in _base_feed_items_without_machinery:
                if id(_b_item) not in _published_item_ids:
                    _publish_feed_item(_b_item)

        payload = _feed_page_payload(
            _served_items,
            paginated,
            total=total,
            limit=limit,
            offset=offset,
            edition_status=_edition_status,
            continuation_start=_continuation_start,
        )
        _edition = payload.get(FEED_EDITION_FIELD)


        if my_teams_only:
            payload["my_teams_only"] = True
            if my_team_names:
                payload["matched_teams"] = my_team_names

        # Include personalization metadata if authenticated
        if ctx.is_authenticated:
            payload["personalized"] = True
            payload["personalization"] = {
                "team_count": len(ctx.team_relations),
                "sport_affinities_count": len(ctx.sport_affinities),
                "discover_category_affinities_count": len(ctx.discover_category_affinities),
                "pinned_events": len(ctx.pinned_event_ids),
                "pinned_futures": len(ctx.pinned_futures_ids),
            }

        if debug_payload is not None:
            payload["debug_global"] = debug_global
            if reviewed_filter is not None:
                payload["reviewed_filter"] = reviewed_filter
            payload["debug_summary"] = debug_payload["summary"]
            payload["debug_items"] = debug_payload["items"]
            payload["missing_ground_truth"] = debug_payload["missing_ground_truth"]
            payload["missing_ground_truth_summary"] = debug_payload[
                "missing_ground_truth_summary"
            ]
            payload["email_ground_truth"] = debug_payload["email_ground_truth"]
            payload["email_ground_truth_misses"] = debug_payload[
                "email_ground_truth_misses"
            ]
            payload["external_curator_ground_truth"] = debug_payload[
                "external_curator_ground_truth"
            ]
            payload["external_curator_ground_truth_misses"] = debug_payload[
                "external_curator_ground_truth_misses"
            ]
            payload["debug_timing"] = {
                "total_ms": round((time.perf_counter() - _started_at) * 1000, 2),
                "stages": _timings,
            }

        # #2216: the built payload is the FIRST point in this route where the
        # page's own state is knowable, so this is where the live ceiling is
        # decided. Everything downstream — the metadata the client reads, the
        # fresh key's expiry, and the :stale mirror's — takes these two numbers.
        _built_live = payload_contains_live_event(payload)
        # CERT-1864: ONE reading of the consumed-input age, spent on every
        # decision below. The sink re-derives from `monotonic()` on each call
        # (CERT-1862), so two calls a few hundred microseconds apart can land on
        # opposite sides of the ceiling — the serve/refuse decision and the TTL
        # stamped on what is served have to come from the same instant.
        _consumed_age_s = _pic.oldest_consumed_artifact_age_s(_shared_origins)
        # #1480 (N-strict): read once here too and spent on both publications.
        _strict_age_s = _pic.oldest_consumed_artifact_age_s(_strict_origins)
        _publish_fresh_ttl, _publish_stale_ttl = _live_ttls(
            payload,
            oldest_artifact_age_s=_consumed_age_s,
            strict_artifact_age_s=_strict_age_s,
        )

        # --- CERT-1864: past the ceiling the page is REBUILT, not served -----
        #
        # CERT-1856 and CERT-1862 got the ARITHMETIC right: a payload built from
        # a shared artifact carries that artifact's age, the age keeps growing
        # while the build runs, and both TTLs shrink to zero once the inputs have
        # spent the whole 60s live ceiling. What neither closed is what happens
        # to the payload itself. A (0, 0) TTL means "nobody may cache this" —
        # and the route then returned it to the caller anyway. So the one reader
        # guaranteed to see the over-ceiling page was the person who asked for
        # it, which is the only reader the ceiling exists to protect. #2216's own
        # words: past the ceiling the page is REBUILT, not served older.
        #
        # The three permitted outcomes, in preference order, and this block does
        # all three:
        #   (a) rebuild without the shared artifacts — the artifacts that put
        #       this build over are dropped from the process-local tier, so the
        #       next build for this key rebuilds them instead of inheriting the
        #       same too-old inputs and refusing in turn. A refusal that left
        #       them in place would repeat itself until their TTL expired, which
        #       turns one refused response into a dark feed.
        #   (b) a still-valid prior payload — bounded by the same ceiling, so a
        #       fallback can never be older than the thing it replaced.
        #   (c) a truthful `unavailable`, which is what the coalescing waiters
        #       already get when a build produces nothing usable.
        #
        # LIVE ONLY. The ceiling is a live rule (#2216) and stays one: a page of
        # futures built from an hour-old artifact is not wrong, and refusing it
        # would be a correctness fix that broke the product.
        _built_ceiling_s = live_stale_ceiling_seconds(payload)
        if (
            _built_live
            and live_total_age_headroom_s(
                _consumed_age_s, ceiling_seconds=_built_ceiling_s
            )
            <= 0
        ):
            # #10290: what is served below is NOT the build the capture saw.
            if _capture is not None:
                _capture.abandon("input_age_ceiling")
            # The waiters first. `result=None` is the existing contract for "the
            # leader produced nothing usable" and sends each of them to its own
            # bounded last-good / truthful-unavailable terminal. Handing them the
            # payload would serve the over-ceiling page N times instead of once.
            if _is_build_leader and _sf_future is not None:
                _rc.finish_build(_cache_key, _sf_future, result=None)
            # (a) Drop what can no longer feed a live page — from BOTH tiers.
            # CERT-1885: the process-local drop alone is half a repair. The
            # cross-worker tier is default-ON and bounded by the namespace TTL
            # (120s for `market_load`), so the next request promotes the
            # identical 70-second-old artifact back into this same worker and is
            # refused in turn — the empty page repeats instead of self-healing.
            # The Redis half is awaited, not detached: "the next request
            # rebuilds" is the property being bought, and a background delete
            # that lands after that request buys nothing. It re-reads before
            # deleting, so a sibling's fresh republication survives.
            _dropped_artifacts = _pic.drop_entries_older_than(_built_ceiling_s)
            if _dropped_artifacts:
                await _pic.forget_stale_cross_worker(
                    _dropped_artifacts, _built_ceiling_s
                )
            # (b) A prior payload, bounded by the live ceiling. Bounded for a
            # NON-live prior too, deliberately: this request has just proven the
            # world contains an in-progress game, so an older page that does not
            # show it is exactly the staleness being refused.
            _prior, _prior_origin = (
                _rc.recall_last_good_entry(
                    _cache_key, max_age_s=FEED_LAST_GOOD_MAX_AGE_LIVE_SECONDS
                )
                # #5105: not for a seated request — an offset page.
                if _cache_key and not _opening_seating
                else (None, None)
            )
            _previous_at = _record_feed_timing(
                _timings, _started_at, _previous_at, "total_age_ceiling"
            )
            if isinstance(_prior, dict):
                _prior_out = dict(_prior)
                # The prior payload's OWN age is what its TTLs must be computed
                # from; this request's artifacts never touched it. The origin
                # comes from the STORE, which always has one — the payload's own
                # `cache.built_at` is absent on anything remembered before that
                # field existed, and a missing age would read as zero and hand a
                # 55-second-old fallback a brand-new window.
                _prior_built_at = _prior_origin
                _prior_age_s = (
                    max(0.0, time.time() - _prior_origin)
                    if isinstance(_prior_origin, (int, float))
                    else 0.0
                )
                _prior_fresh_ttl, _prior_stale_ttl = _live_ttls(
                    _prior, oldest_artifact_age_s=_prior_age_s
                )
                _prior_out["cache"] = build_feed_cache_metadata(
                    "last_good",
                    ttl_seconds=_prior_fresh_ttl,
                    stale_ttl_seconds=_prior_stale_ttl,
                    reason="input_age_ceiling",
                    live=payload_contains_live_event(_prior),
                    built_at=_prior_built_at,
                )
                _finalize_feed_response(
                    response,
                    cache_status="last_good",
                    singleflight="none",
                    timings=_timings,
                    started_at=_started_at,
                    counts=_feed_obs_counts(
                        _prior_out.get("items"),
                        total=_prior_out.get("total", 0),
                        returned=len(_prior_out.get("items") or []),
                    ),
                    golf_provenance=_golf_provenance,
                    shared_reuse=_shared_reuse,
                    shared_tiers=_shared_tiers,
                )
                return await _finish_feed_payload(_prior_out)
            # (c) Nothing valid to serve. An empty, truthfully labelled page —
            # the same terminal a coalescing waiter reaches, for the same reason:
            # a wrong answer wearing a 200 is worse than an honest empty one.
            _finalize_feed_response(
                response,
                cache_status="unavailable",
                singleflight="none",
                timings=_timings,
                started_at=_started_at,
                counts=_feed_obs_counts([], total=0, returned=0),
                golf_provenance=_golf_provenance,
                shared_reuse=_shared_reuse,
                shared_tiers=_shared_tiers,
            )
            return {
                "items": [],
                "total": 0,
                "limit": limit,
                "offset": offset,
                "has_more": False,
                "cache": build_feed_cache_metadata(
                    "unavailable",
                    ttl_seconds=0,
                    stale_ttl_seconds=0,
                    reason="input_age_ceiling",
                    live=True,
                ),
            }
        # CERT-409 [P1]: this is the ONE site that computed this payload, so it
        # is the only site entitled to ORIGINATE its age. Every other tier
        # copies and must carry this number rather than mint one.
        #
        # CERT-1856: "computed here" is NOT the same as "as fresh as now". A
        # payload assembled from a shared artifact is only as young as its
        # OLDEST input, and the ceiling this origin feeds is a bound on how old
        # a SCORE may be — so the origin is backdated by that input's age.
        #
        # WHY THIS ONE LINE IS THE WHOLE REPAIR. `built_at` is already carried,
        # deliberately and under CERT-409, through every hop that can re-serve
        # this payload: the fresh Redis hit, the :stale mirror, the
        # inert-principal copy, the page base, and process-local last-good.
        # Each of those reads the stored number instead of minting one, so
        # backdating it HERE bounds all of them at once — and a hop added later
        # inherits the bound rather than having to remember it. The alternative
        # (a second, parallel "oldest input age" field) would have to be
        # threaded through each of those sites by hand, which is the same shape
        # as the defect being repaired: a hop that forgets.
        #
        # It is safe in the only direction that matters: backdating can move the
        # origin EARLIER and never later, so every window computed from it gets
        # shorter, never longer. `oldest_consumed_artifact_age_s` returns 0.0
        # when nothing shared was consumed, which leaves the previous behaviour
        # byte-identical for a payload built entirely from scratch.
        # CERT-1864: the same reading the serve/refuse decision was made on.
        _age_origin = time.time() - _consumed_age_s
        payload["cache"] = build_feed_cache_metadata(
            _cache_status,
            ttl_seconds=_publish_fresh_ttl if _cache_key else None,
            stale_ttl_seconds=(
                _publish_stale_ttl
                if _cache_key or _cache_status == "miss"
                else None
            ),
            live=_built_live,
            built_at=_age_origin,
        )

        # Queue 283 (C80): mark the build completeness on the payload so the client
        # and observability can tell a degraded partial from a complete feed.
        _is_degraded_build = _build_quality != "complete"
        if _is_degraded_build:
            payload["build_quality"] = _build_quality
            payload["degraded_reason"] = _degraded_reason

        # --- Publish the freshly built payload (Queue 271) ---
        # Leader: record process-local last-good and hand the payload to any coalesced
        # waiters BEFORE returning, so a Redis-down waiter still gets a real payload.
        # Queue 283 (C80): a DEGRADED build is still handed to the current caller and
        # already-coalesced waiters (finish_build below), but it must NOT become
        # shared truth — skip process last-good AND both Redis publications so the
        # last COMPLETE payload is preserved and the next same-key request rebuilds.
        if _cache_key and not _is_degraded_build:
            _rc.remember_last_good(_cache_key, payload, built_at=_age_origin)
        if _is_build_leader and _sf_future is not None:
            _rc.finish_build(
                _cache_key,
                _sf_future,
                result=(
                    _with_opening_leader_deck(payload, feed_items, _edition_policy)
                    if _opening is not None
                    else payload
                ),
            )

        # Redis publication runs detached so a slow/hung write never delays THIS
        # response (the cache-write-stall seam). Both the fresh + :stale mirrors are
        # written under a bounded op on the shared client. Degraded builds skip
        # publication entirely (guarded above).
        if _cache_key and not _is_degraded_build and _shared_redis is not None:
            try:
                _payload_json = dumps_feed_cache(payload)

                async def _publish_feed_cache(
                    _client=_shared_redis,
                    _json=_payload_json,
                    _key=_cache_key,
                    _fresh_ttl=_publish_fresh_ttl,
                    _stale_ttl=_publish_stale_ttl,
                ):
                    await _rc.bounded_redis_call(
                        lambda: _client.setex(_key, _fresh_ttl, _json)
                    )
                    await _rc.bounded_redis_call(
                        lambda: _client.setex(f"{_key}:stale", _stale_ttl, _json)
                    )

                _rc.schedule_background(_publish_feed_cache())
            except Exception:
                pass

            # T4-B2 / #5102: publish this ordering's manifest so the NEXT page can
            # ask for it by name. Backgrounded like the page base beside it — a
            # reader must never wait on a write that only helps their next request.
            #
            # 🔴 NOT republished on a pinned serve. A pinned build re-derives the
            # same token, so writing it back would reset the lease on every page the
            # reader turns and the "~30 minute browsing lease" would become "as long
            # as you keep scrolling" — an edition that never ages, pinning a reader
            # to a slate from hours ago. The lease is measured from the mint.
            if (
                _opening is None
                and _edition is not None
                and _shared_redis is not None
                and _edition_status != EDITION_STATUS_PINNED
            ):
                try:
                    _manifest = build_edition_manifest(
                        feed_items,
                        token=_edition,
                        policy=_edition_policy,
                        built_at=time.time(),
                    )
                    if _manifest is not None:
                        _manifest_json = dumps_feed_cache(_manifest)

                        async def _publish_edition_manifest(
                            _client=_shared_redis,
                            _json=_manifest_json,
                            _key=edition_manifest_cache_key(
                                token=_edition, policy=_edition_policy
                            ),
                        ):
                            await _rc.bounded_redis_call(
                                lambda: _client.setex(
                                    _key, EDITION_LEASE_SECONDS, _json
                                )
                            )

                        _rc.schedule_background(_publish_edition_manifest())
                except Exception:
                    # A feed read must not fail because an optimization could not be
                    # written. Same posture as the page-base publish below.
                    pass

            # #5105: a seated build publishes the SECTION-AWARE manifest the
            # composition minted, and only for a COMPOSED edition — a HELD pin is
            # the pinned serve the clause above refuses to republish. With a page base, a HELD build also
            # mints the base's own unpinned composition (unless it IS the held
            # token), so the edition the base later serves has a manifest.
            _seated_mint = None
            if _opening is not None:
                _seated_mint = _opening
                if _opening.status == OPENING_EDITION_HELD:
                    _seated_mint = None
                    if _page_base_key is not None:
                        _unpinned = compose_opening_edition(
                            feed_items,
                            None,
                            requested_token=None,
                            requested_policy=_edition_policy,
                            now=now,
                        )
                        if _unpinned.usable and _unpinned.token != _edition_request:
                            _seated_mint = _unpinned
            if (
                _seated_mint is not None
                and _seated_mint.manifest is not None
                and _shared_redis is not None
            ):
                try:
                    _seated_json = dumps_feed_cache(_seated_mint.manifest)

                    async def _publish_seated_manifest(
                        _client=_shared_redis,
                        _json=_seated_json,
                        _key=edition_manifest_cache_key(
                            token=_seated_mint.token, policy=_edition_policy
                        ),
                    ):
                        await _rc.bounded_redis_call(
                            lambda: _client.setex(
                                _key, EDITION_LEASE_SECONDS, _json
                            )
                        )

                    _rc.schedule_background(_publish_seated_manifest())
                except Exception:
                    pass

            # --- LAT-P141: publish the offset-independent page base ----------
            #
            # ``_page_base_key`` is non-None only when the read block above
            # established that this build is the anonymous one (LAT-P089's
            # equality predicate). So this writes the list it is allowed to
            # write, and the eligibility test cannot drift between the read and
            # the write because there is only one of it.
            #
            # 🔴 THE TTL IS THE ANONYMOUS ONE, NOT THIS CALLER'S. ``_live_ttls``
            # asks ``identified=bool(feed_user or feed_session_id)``, which is a
            # statement about the READER. The base is not this reader's entry —
            # it is the anonymous list, and a fresh session that happens to
            # build it must not stamp a 5 s lifetime on a 60 s entry, or the
            # thing would expire before the next scroll and this fix would
            # measure as noise. The live ceiling still applies, derived from the
            # FULL list: a live card at position 60 shortens the base even
            # though page 1 cannot see it, which is the conservative direction.
            #
            # This is a publication of a FRESH BUILD, so LAT-P089's "the shared
            # entry is the warmer's to publish" warning does not reach it. That
            # warning is about republishing content READ from a shared entry,
            # which extends an old payload's life without refreshing it; this
            # stores something computed in this request.
            if _page_base_key:
                try:
                    _page_base_body = dict(payload)
                    _page_base_body["items"] = feed_items
                    if _base_feed_items_without_machinery is not None:
                        _page_base_body["items"] = _base_feed_items_without_machinery
                    _page_base_body["total"] = len(_page_base_body["items"])
                    # Per-serve fields. ``render_feed_page_from_base`` sets all
                    # four; leaving them in the stored body would let a future
                    # reader take one page's window for the base's own.
                    for _per_serve in ("cache", "limit", "offset", "has_more"):
                        _page_base_body.pop(_per_serve, None)
                    if _opening is not None:
                        # #5105: a seated base is the RAW full deck — every read
                        # composes it at its own clock — and its edition fields
                        # name only the edition this build minted (the reader
                        # publishes any other), never this request's status.
                        _page_base_body["total"] = len(_page_base_body["items"])
                        for _per_request in (
                            FEED_EDITION_FIELD,
                            "continuation_start",
                            FEED_EDITION_STATUS_FIELD,
                        ):
                            _page_base_body.pop(_per_request, None)
                        if _seated_mint is not None and _seated_mint.token is not None:
                            _page_base_body[FEED_EDITION_FIELD] = _seated_mint.token
                            if _seated_mint.continuation_start is not None:
                                _page_base_body["continuation_start"] = (
                                    _seated_mint.continuation_start
                                )
                    # CERT-409: carry the age origin the payload already
                    # computed. Minting a new one at read time is the exact
                    # clock-restart that ruling forbids. CERT-1856: that origin
                    # is now backdated to the oldest consumed input, so a reader
                    # served off this base inherits the same total-age bound.
                    _page_base_body[FEED_PAGE_BASE_BUILT_AT_FIELD] = _age_origin
                    _base_fresh_ttl, _base_stale_ttl = feed_response_cache_ttls(
                        my_teams_only=False,
                        identified=False,
                        live=payload_contains_live_event(_page_base_body),
                        # LAT-P230: the page base is published for OTHER readers,
                        # so the age its inputs already spent travels with it.
                        # CERT-1864: the same reading as the decision above.
                        oldest_artifact_age_s=_consumed_age_s,
                        strict_artifact_age_s=_strict_age_s,
                        live_stale_ceiling_s=live_stale_ceiling_seconds(
                            _page_base_body
                        ),
                    )
                    _page_base_json = dumps_feed_cache(_page_base_body)
                    # #11259: strip live and started event cards BEFORE writing
                    # the durable emergency copy so no live score is ever stored
                    # for 6h, and derive its TTL directly from the #2216 live
                    # helper (60s if a live-only deck remains live, 6h when the
                    # written copy has no live cards).
                    _base_last_good_body = strip_live_and_started_items_for_last_good(
                        _page_base_body, now=_age_origin
                    )
                    _base_last_good_json = dumps_feed_cache(_base_last_good_body)
                    _base_last_good_ttl = feed_page_base_last_good_max_age_s(
                        live=payload_contains_live_event(_base_last_good_body)
                    )

                    async def _publish_feed_page_base(
                        _client=_shared_redis,
                        _json=_page_base_json,
                        _lg_json=_base_last_good_json,
                        _key=_page_base_key,
                        _fresh_ttl=_base_fresh_ttl,
                        _stale_ttl=_base_stale_ttl,
                        _last_good_ttl=_base_last_good_ttl,
                    ):
                        await _rc.bounded_redis_call(
                            lambda: _client.setex(_key, _fresh_ttl, _json)
                        )
                        await _rc.bounded_redis_call(
                            lambda: _client.setex(
                                f"{_key}:stale", _stale_ttl, _json
                            )
                        )
                        _last_good_wire = encode_base_last_good(_lg_json)
                        await _rc.bounded_redis_call(
                            lambda: _client.setex(
                                feed_page_base_last_good_key(_key),
                                _last_good_ttl,
                                _last_good_wire,
                            )
                        )

                    _rc.schedule_background(_publish_feed_page_base())
                    if _prewarm_rebuild and request is not None and _cache_shape is not None:
                        request.scope[FEED_PREWARM_MACHINERY_BASE_SCOPE_KEY] = {
                            "page_base_key": _page_base_key,
                            "page_base_body": _page_base_body,
                            "page_base_last_good_body": _base_last_good_body,
                            "page_base_fresh_ttl": _base_fresh_ttl,
                            "page_base_stale_ttl": _base_stale_ttl,
                            "page_base_last_good_ttl": _base_last_good_ttl,
                            "cache_shape": dict(_cache_shape),
                            "limit": limit,
                            "offset": offset,
                            "opening_seating": bool(_opening_seating),
                            "edition_policy": _edition_policy,
                            "age_origin": _age_origin,
                        }
                    if (
                        _include_machinery_feed
                        and not _include_machinery_preview
                        and _base_feed_items_without_machinery is not None
                    ):
                        from app.utils.roundup_containers import (
                            _is_machinery_roundup_item as _is_mach_card,
                        )
                    else:
                        _is_mach_card = None
                    if (
                        _is_mach_card is not None
                        and any(_is_mach_card(it) for it in feed_items)
                    ):
                        _mach_base_body = dict(_page_base_body)
                        _mach_base_body["items"] = feed_items
                        _mach_base_body["total"] = len(feed_items)
                        if _opening is None and _edition is not None:
                            _mach_base_body[FEED_EDITION_FIELD] = _edition
                        _mach_fresh_ttl, _mach_stale_ttl = feed_response_cache_ttls(
                            my_teams_only=False,
                            identified=False,
                            live=payload_contains_live_event(_mach_base_body),
                            oldest_artifact_age_s=_consumed_age_s,
                            strict_artifact_age_s=_strict_age_s,
                            live_stale_ceiling_s=live_stale_ceiling_seconds(
                                _mach_base_body
                            ),
                        )
                        _mach_base_json = dumps_feed_cache(_mach_base_body)
                        _mach_base_key = feed_machinery_page_base_key(_page_base_key)
                        _mach_last_good_body = strip_live_and_started_items_for_last_good(
                            _mach_base_body, now=_age_origin
                        )
                        _mach_last_good_json = dumps_feed_cache(_mach_last_good_body)
                        _mach_last_good_ttl = feed_page_base_last_good_max_age_s(
                            live=payload_contains_live_event(_mach_last_good_body)
                        )

                        async def _publish_machinery_feed_page_base(
                            _client=_shared_redis,
                            _json=_mach_base_json,
                            _lg_json=_mach_last_good_json,
                            _key=_mach_base_key,
                            _fresh_ttl=_mach_fresh_ttl,
                            _stale_ttl=_mach_stale_ttl,
                            _last_good_ttl=_mach_last_good_ttl,
                        ):
                            await _rc.bounded_redis_call(
                                lambda: _client.setex(_key, _fresh_ttl, _json)
                            )
                            await _rc.bounded_redis_call(
                                lambda: _client.setex(f"{_key}:stale", _stale_ttl, _json)
                            )
                            _mach_lg_wire = encode_base_last_good(_lg_json)
                            await _rc.bounded_redis_call(
                                lambda: _client.setex(
                                    feed_page_base_last_good_key(_key),
                                    _last_good_ttl,
                                    _mach_lg_wire,
                                )
                            )

                        _rc.schedule_background(_publish_machinery_feed_page_base())
                except Exception:
                    pass

        if (
            _prewarm_rebuild
            and request is not None
            and _cache_shape is not None
            and not _is_degraded_build
            and not my_teams_only
            and feed_page_base_enabled()
            and FEED_PREWARM_MACHINERY_BASE_SCOPE_KEY not in request.scope
        ):
            try:
                _fb_page_base_key = feed_page_base_cache_key(
                    **{
                        k: v
                        for k, v in _cache_shape.items()
                        if k not in ("offset", "edition", "machinery")
                    }
                )
                _fb_page_base_body = dict(payload)
                _fb_page_base_body["items"] = (
                    _base_feed_items_without_machinery
                    if _base_feed_items_without_machinery is not None
                    else feed_items
                )
                _fb_page_base_body["total"] = len(_fb_page_base_body["items"])
                for _per_serve in ("cache", "limit", "offset", "has_more"):
                    _fb_page_base_body.pop(_per_serve, None)
                if _opening is not None:
                    for _per_request in (
                        FEED_EDITION_FIELD,
                        "continuation_start",
                        FEED_EDITION_STATUS_FIELD,
                    ):
                        _fb_page_base_body.pop(_per_request, None)
                _fb_page_base_body[FEED_PAGE_BASE_BUILT_AT_FIELD] = _age_origin
                _fb_fresh, _fb_stale = feed_response_cache_ttls(
                    my_teams_only=False,
                    identified=False,
                    live=payload_contains_live_event(_fb_page_base_body),
                    oldest_artifact_age_s=_consumed_age_s,
                    strict_artifact_age_s=_strict_age_s,
                    live_stale_ceiling_s=live_stale_ceiling_seconds(
                        _fb_page_base_body
                    ),
                )
                _fb_last_good_body = strip_live_and_started_items_for_last_good(
                    _fb_page_base_body, now=_age_origin
                )
                request.scope[FEED_PREWARM_MACHINERY_BASE_SCOPE_KEY] = {
                    "page_base_key": _fb_page_base_key,
                    "page_base_body": _fb_page_base_body,
                    "page_base_last_good_body": _fb_last_good_body,
                    "page_base_fresh_ttl": _fb_fresh,
                    "page_base_stale_ttl": _fb_stale,
                    "page_base_last_good_ttl": feed_page_base_last_good_max_age_s(
                        live=payload_contains_live_event(_fb_last_good_body)
                    ),
                    "cache_shape": dict(_cache_shape),
                    "limit": limit,
                    "offset": offset,
                    "opening_seating": bool(_opening_seating),
                    "edition_policy": _edition_policy,
                    "age_origin": _age_origin,
                }
            except Exception:
                logger.debug(
                    "prewarm machinery base scope stash failed",
                    exc_info=True,
                )

        # Item 1 (Queue 273 → centralized Queue 275): identity-free per-stage +
        # card-type-coverage export on the built (cold/degraded) response so an
        # ordinary slow request localizes the contributing stage without the
        # router-killing debug path. Queue 277 (#1475): counts are PAGE-scoped
        # (over ``paginated``, the returned page) on every path — leader and a
        # subsequent immediate hit are comparable by contract, sum(type_*) ==
        # returned, with ``total`` carrying the full ranked count. This is the
        # only path that may report singleflight=leader.
        _finalize_feed_response(
            response,
            cache_status=_cache_status,
            singleflight="leader" if _is_build_leader else "none",
            timings=_timings,
            started_at=_started_at,
            counts=_feed_obs_counts(
                paginated, total=total, returned=len(paginated)
            ),
            golf_provenance=_golf_provenance,
            shared_reuse=_shared_reuse,
            shared_tiers=_shared_tiers,
        )
        # #10290: the ONLY point a capture may call itself complete — this
        # build, returned. Every earlier exit leaves it incomplete. ``feed_items``
        # is the served deck only when unseated: a seated build abandoned its
        # capture at the seam, so this call is inert for it (#5105).
        if _capture is not None:
            _capture.record_response(payload, feed_items, timings=_timings)
        return await _finish_feed_payload(payload)
    except BaseException:
        # Release any coalescing waiters (result=None → they fall back to
        # bounded last-good or the truthful unavailable terminal) and remove the
        # exact installed future; idempotent if the normal path already resolved
        # it. Cancellation is re-raised, never swallowed. The slot self-heals for
        # the next request — a failed leader is never replaced mid-flight.
        if _is_build_leader and _sf_future is not None:
            _rc.finish_build(_cache_key, _sf_future, result=None)
        raise


def _apply_manual_review_decision_map(
    feed_items: list[dict],
    decisions: dict[tuple[str, str], str],
    scoped_decisions: dict[tuple[str, str], str] | None = None,
) -> None:
    """Apply bounded human review nudges recorded from the Discover admin page."""
    scoped_decisions = scoped_decisions or {}
    kept_items: list[dict] = []
    for item in feed_items:
        data = item.get("data") or {}
        item_id = data.get("id")
        if item_id is None:
            kept_items.append(item)
            continue

        item_type = str(item.get("type"))
        decision = decisions.get((item_type, str(item_id)))
        scope = "exact"
        scope_key = str(item_id)
        if decision is None:
            for candidate_scope in _review_decision_scope_keys(item):
                scoped = scoped_decisions.get((item_type, candidate_scope))
                if scoped:
                    decision = scoped
                    scope = "family"
                    scope_key = candidate_scope
                    break

        if decision in {"needs_design_fix", "needs_data_fix"}:
            item["_review_decision"] = decision
            item["_review_decision_scope"] = scope
            item["_review_decision_scope_key"] = scope_key
            continue
        if decision == "accepted_promote":
            if scope == "exact":
                adj = _eval_clamp_adj(_EVAL_PROMOTE_ADJ)
                item["score"] = min(98, float(item.get("score") or 0) + adj)
                # Mirror the manual steer onto the ordering score. #141/Item 1.
                if "_rank_score" in item:
                    item["_rank_score"] = float(item.get("_rank_score") or 0) + adj
                item["_review_decision"] = decision
                item["_review_decision_scope"] = scope
                item["_review_decision_scope_key"] = scope_key
                item["_review_decision_adj"] = adj
        elif decision == "accepted_downrank":
            penalty = _eval_clamp_adj(
                _EVAL_DOWNRANK_EXACT if scope == "exact" else _EVAL_DOWNRANK_FAMILY
            )
            item["score"] = max(0, float(item.get("score") or 0) - penalty)
            if "_rank_score" in item:
                item["_rank_score"] = max(
                    0.0, float(item.get("_rank_score") or 0) - penalty
                )
            item["_review_decision"] = decision
            item["_review_decision_scope"] = scope
            item["_review_decision_scope_key"] = scope_key
            item["_review_decision_penalty"] = -penalty
        kept_items.append(item)
    feed_items[:] = kept_items


def _review_decision_scope_keys(item: dict) -> list[str]:
    """Return explicit non-exact review scopes for a feed item."""
    data = item.get("data") or {}
    keys: list[str] = []
    for key in (
        item.get("_quality_story_key"),
        item.get("_quality_family_key"),
    ):
        if key:
            keys.append(str(key))
    group_id = data.get("group_id")
    if group_id:
        keys.extend([str(group_id), f"group:{group_id}"])
    category = (
        data.get("llm_sport_category") or data.get("sport_name") or data.get("sport")
    )
    if category:
        keys.append(f"category:{str(category).lower()}")

    deduped: list[str] = []
    seen: set[str] = set()
    for key in keys:
        if key in seen:
            continue
        seen.add(key)
        deduped.append(key)
    return deduped


# #10530: each step of the cleanup after the request deadline cancelled the
# review-decisions query. Two steps at most, so the cleanup adds at most 2s to a
# 25s budget that sits 5s under the router's 30s cutoff.
_REVIEW_SQL_CLEANUP_BUDGET_S = 1.0


async def _release_cancelled_review_session(
    db: AsyncSession, *, stage: str = "review"
) -> str:
    """Finite cleanup of a session whose stage query the deadline cancelled.

    Written for the review stage (#10530); the event-scoring and team-enrichment
    stages (#10534) end the same way and share it. ``stage`` only names the
    stage in the log line.

    Cancelling an asyncpg query does not leave the connection reusable: asyncpg
    sends the server a cancel request and the connection's next operation waits
    for it to land. So this ROLLS BACK under a bound, and if the rollback does
    not land it INVALIDATES the connection (SQLAlchemy's asyncpg terminate tries
    a graceful close and force-closes when that is cancelled or fails) instead
    of handing the pool a connection in an unknown state — the same two steps as
    ``repair_polymarket_sport_category._safe_rollback``. Both steps are bounded,
    so cleanup never becomes the new unbounded wait.

    Returns which step finished (``rolled_back`` / ``invalidated`` /
    ``abandoned``). The caller must issue no further DB work on ``db`` whatever
    it returns. An outer cancellation (client disconnect) is re-raised.
    """
    try:
        async with asyncio.timeout(_REVIEW_SQL_CLEANUP_BUDGET_S):
            await db.rollback()
        return "rolled_back"
    except asyncio.CancelledError:
        raise
    except Exception:  # noqa: BLE001 — cleanup must never mask the fallback
        logger.warning(
            "Feed: rollback after the cancelled %s query did not land inside "
            "%.1fs — invalidating the connection (#10530)",
            stage,
            _REVIEW_SQL_CLEANUP_BUDGET_S,
        )
    try:
        async with asyncio.timeout(_REVIEW_SQL_CLEANUP_BUDGET_S):
            await db.invalidate()
        return "invalidated"
    except asyncio.CancelledError:
        raise
    except Exception:  # noqa: BLE001 — there is nothing further to try
        logger.warning(
            "Feed: could not invalidate the connection after the cancelled "
            "%s query (#10530)",
            stage,
        )
        return "abandoned"


async def _apply_manual_review_decisions(
    db: AsyncSession,
    feed_items: list[dict],
    *,
    share_inputs: bool = False,
) -> None:
    if not feed_items:
        return

    # #222 kill switch: one Redis flag zeroes ALL applied human steers at once.
    # Fails open (absent/unreadable => enabled) so a Redis blip never silently
    # drops human steering; only an explicit off token disengages.
    try:
        # Queue 271: shared client + bounded op (no per-request pool, no unbounded
        # await). A Redis stall fails open (returns MISS) so steering stays enabled.
        from app.utils.request_cache import bounded_redis_call, get_shared_async_redis

        _krc = await get_shared_async_redis()
        _kill_res = await bounded_redis_call(
            lambda: _krc.get(_EVAL_PROMOTE_ENABLED_KEY)
        )
        if _kill_res.is_ok and not _eval_is_enabled_value(_kill_res.value):
            logger.info("eval_promote kill switch engaged — applying no review steers")
            return
    except Exception:
        logger.debug("eval_promote kill-switch read failed — failing open", exc_info=True)

    # #222 TTL: verdicts older than 14 days decay so a stale judgment stops
    # steering ranking. needs_*_fix tags are tag-only (no score change) but share
    # the same freshness window.
    async def _load_review_rows() -> list[tuple[str, str, str, Optional[str]]]:
        result = await db.execute(
            select(
                DiscoverReviewDecision.item_type,
                DiscoverReviewDecision.item_id,
                DiscoverReviewDecision.decision,
                DiscoverReviewDecision.family_key,
            )
            .where(
                DiscoverReviewDecision.decision.in_(
                    [
                        "accepted_promote",
                        "accepted_downrank",
                        "needs_design_fix",
                        "needs_data_fix",
                    ]
                ),
                DiscoverReviewDecision.created_at >= _eval_ttl_cutoff(),
            )
            .order_by(DiscoverReviewDecision.created_at.desc())
            .limit(1000)
        )
        return [
            (
                str(row.item_type),
                str(row.item_id),
                str(row.decision),
                str(row.family_key) if row.family_key is not None else None,
            )
            for row in result.all()
        ]

    if share_inputs:
        review_rows = await _pic.get_or_build(
            "review_decisions",
            ("v1",),
            _load_review_rows,
        )
    else:
        review_rows = await _load_review_rows()

    decisions: dict[tuple[str, str], str] = {}
    scoped_decisions: dict[tuple[str, str], str] = {}
    for item_type, item_id, decision, family_key in review_rows:
        key = (item_type, item_id)
        if key not in decisions:
            decisions[key] = decision
        if family_key and decision != "accepted_promote":
            scope_key = (item_type, family_key)
            if scope_key not in scoped_decisions:
                scoped_decisions[scope_key] = decision
    _apply_manual_review_decision_map(feed_items, decisions, scoped_decisions)


async def _attach_missing_ground_truth_traces(
    db: AsyncSession,
    missing_items: list[dict],
    now: datetime,
) -> None:
    """Attach lightweight DB root-cause traces to missing ground-truth rows."""
    for item in missing_items:
        if item.get("triage_bucket") not in {
            "candidate_recall_gap",
            "ranking_too_low",
            "quality_filter_too_harsh",
        }:
            item["db_trace"] = summarize_missing_ground_truth_db_trace(
                item, [], now=now
            )
            continue

        tokens = _trace_search_tokens(item.get("name") or "")
        clauses = []
        if item.get("name"):
            clauses.append(FuturesMarket.name.ilike(f"%{item['name'][:120]}%"))
        if tokens:
            clauses.append(
                and_(*[FuturesMarket.name.ilike(f"%{token}%") for token in tokens[:3]])
            )
        if not clauses:
            item["db_trace"] = summarize_missing_ground_truth_db_trace(
                item, [], now=now
            )
            continue

        result = await db.execute(
            select(
                FuturesMarket.id,
                FuturesMarket.name,
                FuturesMarket.source,
                FuturesMarket.status,
                FuturesMarket.event_id,
                FuturesMarket.llm_sport_category,
                FuturesMarket.market_tier,
                FuturesMarket.volume_24h,
                FuturesMarket.resolution_date,
                FuturesMarket.hook_description,
                FuturesMarket.image_url,
            )
            .where(or_(*clauses))
            .order_by(
                FuturesMarket.status.asc(),
                FuturesMarket.volume_24h.desc().nullslast(),
                FuturesMarket.updated_at.desc().nullslast(),
            )
            .limit(5)
        )
        matches = [
            {
                "id": row.id,
                "name": row.name,
                "source": row.source,
                "status": row.status,
                "event_id": row.event_id,
                "llm_sport_category": row.llm_sport_category,
                "market_tier": row.market_tier,
                "volume_24h": (
                    float(row.volume_24h) if row.volume_24h is not None else None
                ),
                "resolution_date": (
                    row.resolution_date.isoformat() if row.resolution_date else None
                ),
                "hook_description": row.hook_description,
                "image_url": row.image_url,
            }
            for row in result.all()
        ]
        item["db_trace"] = summarize_missing_ground_truth_db_trace(
            item, matches, now=now
        )


def _publish_feed_item(item: dict) -> None:
    """Turn one built card into its public form, in place (``get_feed``'s scrub).

    Extracted unchanged from the scrub loop in ``get_feed`` for #10290 so the
    offline display replay publishes a card by running THIS code rather than a
    copy of it. ``get_feed`` still owns the loop, and still runs it over the
    whole list (LAT-P141) — see the comment above that loop.
    """
    # #1885: PROMOTE the story key into the card before dropping the
    # internal one. The server's own caps thin a family down, but the
    # client re-orders what it is given (`FeedInterleave`), and it was
    # doing that by CATEGORY alone — so eleven same-family politics cards
    # were eleven indistinguishable "politics" cards to the only code
    # that could have separated them. A cap the client cannot see is a
    # cap the client will undo.
    #
    # Bundles already carry their own `story_key` inside `data` (the
    # theme bundlers put it there), so they are left alone rather than
    # overwritten with the wrapper's copy.
    story_key = item.get("_quality_story_key")
    data = item.get("data")
    if story_key and isinstance(data, dict) and "story_key" not in data:
        data["story_key"] = story_key

    # #6444: a sport's machine key is not its name, and the feed's three
    # serializers were handing `Sport.name` straight to the card for the
    # 15 rows whose `name` IS their `key` ("soccer_other" carries 147k
    # futures, "tennis_other" 57k). Four web call sites read that field
    # with no client-side map (`app/daily`, `discover/ComparisonCard`,
    # `discover/FuturesCard`, `discover/GuessCard`) and three native ones
    # do the same, so the reader sees the key.
    #
    # This runs HERE, at the publish boundary, and not at the three
    # write sites — and that placement is the whole safety argument.
    # `_review_decision_scope_keys` builds `category:{sport_name}` out of
    # the very dict those serializers write, so humanising upstream would
    # silently re-key every stored manual review decision
    # (`category:tennis_other` -> `category:other tennis`), they would
    # stop matching, and the only symptom would be suppressed cards
    # quietly coming back. That is a RANKING change wearing a formatting
    # change's clothes. By transforming after every ranking consumer has
    # already read the raw value, the scope keys are unchanged BY
    # CONSTRUCTION rather than by inspection.
    #
    # `sport_display_name` returns the stored name byte-for-byte unless
    # it equals the key, so the 162 branded rows are untouched. The
    # machine key stays on `data["sport"]`, which is what the clients
    # key their own maps on.
    if isinstance(data, dict) and data.get("sport_name") is not None:
        data["sport_name"] = sport_display_name(
            data.get("sport"), data.get("sport_name")
        )

    # #12659: enforce Discover image truth policy at the publish boundary after
    # all ranking/review scope keys have read raw fields. A person, team, film,
    # or song never receives a stock photo; verified posters/covers/headshots/
    # crests or deterministic `image_monogram` (initials on a colour) are served.
    apply_discover_image_policy_in_place(item)

    # Strip internal keys BY PREFIX, not by an enumerated list.
    #
    # This was ten `pop` calls naming ten keys, and the contract it
    # serves is "no item key starts with an underscore"
    # (`test_response_shape_exposes_public_item_contract`). A list can
    # only ever be a hand-maintained approximation of a prefix rule, so
    # every new internal key was one forgotten line away from shipping
    # to clients — which is exactly how `_quality_ladder_or_bucket`
    # (#1958) leaked the moment it was added. The prefix rule cannot
    # fall behind, because it has nothing to keep up with.
    def _strip_private_keys(mapping: dict) -> None:
        for private_key in [k for k in mapping if k.startswith("_")]:
            mapping.pop(private_key, None)

    _strip_private_keys(item)
    if isinstance(data, dict):
        _strip_private_keys(data)
        for child in data.get("items") or ():
            if isinstance(child, dict):
                _strip_private_keys(child)
                cdata = child.get("data")
                if isinstance(cdata, dict):
                    _strip_private_keys(cdata)


#: #5105 — whether ``GET /api/feed`` serves the seated Discover opening (Alex,
#: Option A + thin supply + "expire and recompose", 2026-10-08). The ONE switch
#: for the whole serving path: no env var, no query parameter, no warmer reads
#: it. ``False`` leaves every key, fingerprint, tier and payload byte-identical
#: to the pre-#5105 route. Turning it on is a release decision that also needs
#: the web/native section + restart consumers and the warm rail's seated shapes.
#: ``True`` here is the LOCAL switch-on release candidate only; rollback is this
#: one constant back to ``False``.
_DISCOVER_OPENING_SEATING_SERVED = True

#: Private key a SEATED build leader attaches to the payload it hands its
#: coalesced waiters (never to anything published or served): the raw full deck
#: it composed from and the edition policy it resolved. A waiter re-composes that
#: deck at its OWN request clock and serves the leader's page only when the
#: outcome is identical — a page alone cannot prove its opening is still valid.
_OPENING_LEADER_DECK_KEY = "_opening_leader_deck"


#: #5105 — why a seated build's display capture is abandoned (see the seam).
#: ``discover_display_replay`` records the raw full deck as ``expected`` and its
#: baseline replay arm does not seat, so no complete capture can be truthful.
_OPENING_SEATING_CAPTURE_UNSUPPORTED = (
    "opening_seating_unsupported: the served deck is the seated composition, "
    "which the display capture's expected full deck and baseline replay do not "
    "model"
)


def _feed_request_clock() -> datetime:
    """The seated route's one request clock (#5105). A seam so route tests can
    move time across a tournament's published start without faking globals."""
    return datetime.now(timezone.utc)


def _feed_opening_seating_policy(
    *,
    mode: Optional[str],
    sport: Optional[str],
    category: Optional[str],
    tags: Optional[str],
    my_teams_only: bool,
    include_events: bool,
    include_futures: bool,
) -> bool:
    """Does this request take the seated opening? (#5105)

    Only the Discover deck — the surface Alex's ruling names. Sports mode,
    sport/tag filters, a category browse and My Teams are other lists and keep
    their legacy shape. Web Discover sends ``event_pct`` and so keeps
    ``mode=None``; ``mode or "discover"`` is the edition fingerprint's own
    reading of that. Always ``False`` while the served switch is off.
    """
    return bool(
        _DISCOVER_OPENING_SEATING_SERVED
        and (mode or "discover").lower() == "discover"
        and sport is None
        and category is None
        and tags is None
        and not my_teams_only
        and include_events
        and include_futures
    )


def _feed_is_discover_deck(
    *,
    mode: Optional[str],
    sport: Optional[str],
    category: Optional[str],
    tags: Optional[str],
    my_teams_only: bool,
    include_events: bool,
    include_futures: bool,
) -> bool:
    """The Discover deck itself (#12091) — the request shape
    ``_feed_opening_seating_policy`` seats, without its served switch."""
    return bool(
        (mode or "discover").lower() == "discover"
        and sport is None
        and category is None
        and tags is None
        and not my_teams_only
        and include_events
        and include_futures
    )


def _apply_opening_envelope(page: dict, outcome: Any, *, requested: bool) -> dict:
    """Stamp one usable ``compose_opening_edition`` outcome onto a page (#5105).

    The token and boundary describe the WHOLE composed deck, never the page:
    ``continuation_start`` is a global position (``0`` included) and is removed,
    not zeroed, when the deck has no continuation. ``edition_status`` appears
    only when an edition was requested — the unpinned shape stays as it was.
    """
    if outcome.token is not None:
        page[FEED_EDITION_FIELD] = outcome.token
    else:
        page.pop(FEED_EDITION_FIELD, None)
    if outcome.continuation_start is not None:
        page["continuation_start"] = outcome.continuation_start
    else:
        page.pop("continuation_start", None)
    if requested:
        page[FEED_EDITION_STATUS_FIELD] = outcome.edition_status
    else:
        page.pop(FEED_EDITION_STATUS_FIELD, None)
    return page


def _with_opening_leader_deck(payload: dict, deck: list, policy: str) -> dict:
    """A shallow copy of ``payload`` for ``finish_build`` carrying the raw deck."""
    handed = dict(payload)
    handed[_OPENING_LEADER_DECK_KEY] = {"items": deck, "policy": policy}
    return handed


#: #12041 (Ruling 23-A) — rate-limit window (seconds) and per-offender-identity
#: last-logged timestamp for opening-seating warnings (1 per process per
#: offender per minute).
_OPENING_OFFENDER_LOG_WINDOW_S = 60.0
_OPENING_OFFENDER_LOG_LAST_TS: dict[str, float] = {}


def _opening_offender_log_clock() -> float:
    """Monotonic clock seam for the opening-offender log rate limiter."""
    return time.monotonic()


def _reset_opening_offender_log_for_tests() -> None:
    _OPENING_OFFENDER_LOG_LAST_TS.clear()


def _should_log_opening_offender(
    identity: str, *, now_ts: Optional[float] = None
) -> bool:
    ts = _opening_offender_log_clock() if now_ts is None else float(now_ts)
    last = _OPENING_OFFENDER_LOG_LAST_TS.get(identity)
    if last is not None and 0.0 <= (ts - last) < _OPENING_OFFENDER_LOG_WINDOW_S:
        return False
    _OPENING_OFFENDER_LOG_LAST_TS[identity] = ts
    return True


_OPENING_LOG_MODES: tuple[str, ...] = ("discover", "sports", "trending", "for_you")
_OPENING_LOG_LIMITS: tuple[int, ...] = (
    1,
    2,
    3,
    5,
    10,
    12,
    15,
    20,
    24,
    25,
    30,
    40,
    50,
    60,
    80,
    100,
)
_OPENING_LOG_OFFSETS: tuple[int, ...] = (0, 10, 20, 30, 40, 50, 60, 80, 100)
_OPENING_LOG_PCTS: tuple[float, ...] = (
    0.0,
    0.05,
    0.1,
    0.15,
    0.2,
    0.25,
    0.3,
    0.5,
    1.0,
)


def _declared_opening_request_shape(
    *,
    mode: str | None = None,
    event_pct: float | None = None,
    limit: int | None = None,
    offset: int | None = None,
    edition_requested: bool = False,
) -> dict[str, Any]:
    """Return an untainted request-shape dict for §5 opening outcome logs.

    Query parameters are user-provided taint sources (`py/log-injection`).
    Every value in the returned dict is chosen from module-constant literal
    tuples by equality comparison (`showcase_futures._declared_slug` pattern),
    so no request-derived value reaches a log sink.
    """
    mode_norm = (mode or "discover").strip().lower() if isinstance(mode, str) else "discover"
    declared_mode = next((m for m in _OPENING_LOG_MODES if m == mode_norm), "other")
    declared_pct = (
        next((p for p in _OPENING_LOG_PCTS if p == event_pct), -1.0)
        if isinstance(event_pct, (int, float))
        else None
    )
    declared_limit = (
        next((n for n in _OPENING_LOG_LIMITS if n == limit), -1)
        if isinstance(limit, int)
        else None
    )
    declared_offset = (
        next((n for n in _OPENING_LOG_OFFSETS if n == offset), -1)
        if isinstance(offset, int)
        else None
    )
    return {
        "mode": declared_mode,
        "event_pct": declared_pct,
        "limit": declared_limit,
        "offset": declared_offset,
        "edition_requested": True if edition_requested else False,
    }


def _log_opening_outcome(
    outcome: Any,
    *,
    path: str,
    input_count: int,
    request_now: datetime,
    request_shape: dict,
    reader_kind: str,
    request_obj: Any = None,
) -> None:
    """#12041 (Ruling 23-A): record the pre-warm scope summary and emit a
    rate-limited structured warning (1 per process per offender per minute)
    whenever a card is held back or an opening edition refuses."""
    usable = bool(getattr(outcome, "usable", True))
    withheld = list(getattr(outcome, "withheld", None) or [])
    pin_withheld = list(getattr(outcome, "pin_withheld", None) or [])
    refusals = list(getattr(outcome, "refusals", None) or [])
    pin_seating = getattr(outcome, "pin_seating", None)
    deck_seating = getattr(outcome, "deck_seating", None)

    scope = getattr(request_obj, "scope", None) if request_obj is not None else None
    if isinstance(scope, dict) and scope.get(FEED_PREWARM_SCOPE_KEY):
        refusal_cls = (
            withheld[0]["refusal_class"]
            if withheld
            else (
                refusals[0].refusal_class
                if refusals
                else (
                    getattr(deck_seating, "refusal_class", None)
                    if not usable
                    else None
                )
            )
        )
        detail_str = (
            refusals[0].detail[:500]
            if refusals
            else (
                (getattr(outcome, "detail", "") or "")[:500]
                if not usable
                else None
            )
        )
        scope[FEED_PREWARM_OPENING_SCOPE_KEY] = {
            "withheld": [w["identity"] for w in withheld],
            "offenders": list(withheld),
            "class": refusal_cls,
            "detail": detail_str,
            "usable": usable,
        }

    if usable and not withheld and not pin_withheld:
        return

    served_items = getattr(outcome, "items", None)
    served_count = len(served_items) if usable and isinstance(served_items, list) else 0
    clock_iso = (
        request_now.isoformat()
        if isinstance(request_now, datetime)
        else str(request_now)
    )

    events_to_log: list[tuple[str, str, str, dict]] = []
    seen_current: set[str] = set()
    for off in withheld:
        seen_current.add(off["identity"])
        events_to_log.append(
            (
                "opening_card_withheld" if usable else "opening_unsupported",
                "current",
                "withheld_and_seated" if usable else "unavailable",
                off,
            )
        )
    for off in pin_withheld:
        if off["identity"] not in seen_current:
            events_to_log.append(
                (
                    "pinned_opening_refused",
                    "held",
                    "pinned_expired_and_recomposed" if usable else "unavailable",
                    off,
                )
            )
    if not events_to_log and not usable:
        fallback_detail = (
            getattr(deck_seating, "detail", None)
            or getattr(pin_seating, "detail", None)
            or getattr(outcome, "detail", "")
            or "opening_unsupported"
        )
        fallback_class = (
            getattr(deck_seating, "refusal_class", None)
            or getattr(pin_seating, "refusal_class", None)
            or "unsupported"
        )
        events_to_log.append(
            (
                "opening_unsupported",
                "current",
                "unavailable",
                {
                    "identity": "?",
                    "seat": None,
                    "kind": None,
                    "refusal_class": fallback_class,
                    "fields": {},
                    "detail": str(fallback_detail)[:500],
                },
            )
        )

    for reason_tok, deck_kind, resolution, off in events_to_log:
        ident = str(off.get("identity") or "?")
        if not _should_log_opening_offender(ident):
            continue
        detail_trunc = str(off.get("detail") or getattr(outcome, "detail", "") or "")[
            :500
        ]
        safe_shape = _declared_opening_request_shape(
            mode=request_shape.get("mode") if isinstance(request_shape, dict) else None,
            event_pct=(
                request_shape.get("event_pct")
                if isinstance(request_shape, dict)
                else None
            ),
            limit=(
                request_shape.get("limit") if isinstance(request_shape, dict) else None
            ),
            offset=(
                request_shape.get("offset") if isinstance(request_shape, dict) else None
            ),
            edition_requested=bool(
                request_shape.get("edition_requested")
                if isinstance(request_shape, dict)
                else False
            ),
        )
        record = {
            "reason": reason_tok,
            "path": path,
            "deck_kind": deck_kind,
            "request_shape": safe_shape,
            "reader_kind": reader_kind,
            "refusal_class": off.get("refusal_class") or "unsupported",
            "offender_identity": ident,
            "offender_seat": off.get("seat"),
            "offender_kind": off.get("kind"),
            "offender_fields": dict(off.get("fields") or {}),
            "offenders": [off],
            "request_clock": clock_iso,
            "resolution": resolution,
            "input_count": input_count,
            "withheld_count": len(withheld),
            "served_count": served_count,
            "detail": detail_trunc,
        }
        logger.warning(
            "discover_opening_outcome reason=%s path=%s deck_kind=%s reader_kind=%s "
            "refusal_class=%s offender=%s seat=%s kind=%s fields=%s "
            "request_shape=%s request_clock=%s resolution=%s "
            "counts=%d/%d/%d detail=%s",
            record["reason"],
            record["path"],
            record["deck_kind"],
            record["reader_kind"],
            record["refusal_class"],
            record["offender_identity"],
            record["offender_seat"],
            record["offender_kind"],
            _json_module.dumps(record["offender_fields"], sort_keys=True, default=str),
            _json_module.dumps(record["request_shape"], sort_keys=True, default=str),
            record["request_clock"],
            record["resolution"],
            record["input_count"],
            record["withheld_count"],
            record["served_count"],
            record["detail"],
            extra={"opening_outcome": record},
        )


def _feed_page_payload(
    feed_items: list,
    paginated: list,
    *,
    total: int,
    limit: int,
    offset: int,
    edition_status: str | None,
    continuation_start: int | None = None,
) -> dict:
    """The page envelope ``get_feed`` builds over a published list (#10290).

    Extracted unchanged so the offline display replay builds the same envelope
    by calling this, not by restating it. Fields added afterwards by the route
    (cache metadata, build quality, personalization, debug) stay in the route.

    ``continuation_start`` (#5105, thin supply) is the GLOBAL 0-based position
    in ``feed_items`` — never in ``paginated`` — where an ordinary-live
    continuation begins. Absent/``None`` (every ``get_feed`` call today) leaves
    the envelope and edition token exactly as before. When supplied — including
    ``0`` — it rides the envelope as ``continuation_start`` beside the cards,
    never as a card, so ``total``/offsets still count real cards, and it is bound
    into the edition token. A malformed boundary raises ``ValueError``.
    """
    payload = {
        "items": paginated,
        "total": total,
        "limit": limit,
        "offset": offset,
        "has_more": (offset + limit) < total,
    }

    # D1 clause (a) / #4110: the edition token, over ``feed_items`` and NOT
    # over ``paginated``.
    #
    # That distinction is the entire offset-stability contract. Hashing the
    # window would give page 1 and page 2 different tokens and the client's
    # pagination merge — which appends into the list page 1 painted — could
    # never prove the two belong together. Hashing the whole ranked list
    # gives every page of one build the same token, which is what native
    # asked for (#4110 question 3).
    #
    # Called after the private-key scrub so it reads the same public card
    # identities a client sees, and before the page base is stored, so
    # ``render_feed_page_from_base`` carries it to every page for free (it
    # copies every key that is not per-serve, and this is not per-serve).
    #
    # #5105: the token call is also the boundary's validation (it raises on a
    # malformed one), so it runs BEFORE the boundary is written. The boundary is
    # a whole-deck fact for the same reason the token is: every offset page of
    # one deck carries the same value, and the slicer copies it unchanged.
    _edition = feed_edition_token(feed_items, continuation_start)
    if continuation_start is not None:
        payload["continuation_start"] = continuation_start
    if _edition is not None:
        payload[FEED_EDITION_FIELD] = _edition
    if edition_status is not None:
        payload[FEED_EDITION_STATUS_FIELD] = edition_status
    # #12095: the deploy that ranked this deck, beside its edition, so an event
    # can carry both. A whole-deck fact like the edition (the page base carries
    # it to every page). Absent while `RANKING_SNAPSHOTS` is off.
    if ranking_snapshots_enabled():
        payload[RANKER_VERSION_FIELD] = ranker_version()
    return payload


def _feed_item_may_be_askable(data: dict, now: datetime) -> bool:
    """Could the venue-settlement gate admit this served event card? (#5811)

    A cheap pre-filter over the SERVED dict, so the ordinary page issues no
    query: it must be a strict SUPERSET of
    :func:`~app.utils.venue_settlement.venue_settlement_is_askable`, which
    stays the only rule. The gate admits a scoreless row that is ``suspended``
    or started-without-result — and the latter needs ``scheduled`` and a start
    more than ``UPCOMING_GRACE`` ago. ``live`` is never admitted on a list
    (``askable_briefs`` passes ``live_claim_is_unbacked=False``).

    An unparseable start keeps a ``scheduled`` card IN — the row re-read decides.
    """
    from app.utils.event_completion import UPCOMING_GRACE

    if data.get("home_score") is not None or data.get("away_score") is not None:
        return False
    status = (data.get("status") or "").strip().lower()
    if status == EVENT_SUSPENDED:
        return True
    if status != "scheduled":
        return False
    raw = data.get("commence_time")
    try:
        start = _utc(
            raw if isinstance(raw, datetime) else datetime.fromisoformat(str(raw))
        )
    except (TypeError, ValueError):
        return True
    return start is None or start < now - UPCOMING_GRACE


#: #10290: which branch ``_attach_feed_venue_settlement`` took. The function
#: fails open, so from outside "the read failed" and "the read found nothing"
#: leave identical cards; a display capture needs to tell them apart.
VENUE_ATTACH_NOTHING_ASKABLE = "nothing_askable"
VENUE_ATTACH_FAILED_OPEN = "failed_open"
VENUE_ATTACH_READ = "read"


async def _attach_feed_venue_settlement(db, feed_items: list, now: datetime) -> str:
    """#5811: a feed game card the venue already graded carries the verdict.

    ``/sports`` → Live & Paused printed "No result reported · Sep 29" over
    Borando–Escuza (``15320966``) while ``/events/15320966`` read
    ``Settled · Ian Escuza wins``: every other door onto the shared card — the
    detail route (#6381), the league rails (#6739), ``/api/events`` and search
    (#7092), the dropdown (#9550) — attaches ``venue_settled`` /
    ``venue_settled_result``, and the feed did not. Same shared reader, same
    gate, same key names, so the feed cannot answer one row differently.

    🔴 THE GATE READS THE ROW, NOT THE CARD, as #9550's does: the briefs are
    built from a re-read of the row's own status, start and score. The served
    dict only narrows WHICH rows are re-read (:func:`_feed_item_may_be_askable`).

    Matched by id, never by position; only the two keys are copied, only when
    the reader returned them, so a failed read leaves every card exactly as it
    was (the reader's absent-vs-False contract). Fail-open: this is ``/api/feed``.
    Producer half only — the section and the card are ux's (notice 41).

    Returns which branch ran (``VENUE_ATTACH_*``); ``get_feed`` ignores it
    unless a display capture is armed (#10290).
    """
    from types import SimpleNamespace

    from app.utils.venue_settlement import VENUE_CLOSED_NO_WINNER_KEY
    from app.utils.venue_settlement_reader import attach_venue_settlement

    cards_by_id: dict[int, list[dict]] = {}
    for item in feed_items:
        if not isinstance(item, dict) or item.get("type") != "event":
            continue
        data = item.get("data")
        if not isinstance(data, dict) or not isinstance(data.get("id"), int):
            continue
        if _feed_item_may_be_askable(data, now):
            cards_by_id.setdefault(data["id"], []).append(data)
    if not cards_by_id:
        return VENUE_ATTACH_NOTHING_ASKABLE

    try:
        result = await db.execute(
            select(
                Event.id,
                Event.status,
                Event.commence_time,
                Event.home_team_name,
                Event.away_team_name,
                Event.home_score,
                Event.away_score,
                Event.win_probability_sources,
            ).where(Event.id.in_(list(cards_by_id)))
        )
        # Plain scalars, never live ORM rows (gotcha #6). The start is made
        # tz-aware because the gate answers a naive/aware TypeError with False.
        rows = [
            SimpleNamespace(
                **{**dict(r._mapping), "commence_time": _utc(r.commence_time)}
            )
            for r in result.all()
        ]
        briefs = [
            {
                "id": row.id,
                "status": served_event_status(row.status, row.commence_time, now),
                "home_score": row.home_score,
                "away_score": row.away_score,
            }
            for row in rows
        ]
        await attach_venue_settlement(db, rows, briefs, now)
    except Exception:
        logger.debug("Feed venue settlement attach skipped", exc_info=True)
        return VENUE_ATTACH_FAILED_OPEN

    for brief in briefs:
        if "venue_settled" not in brief:
            continue
        for data in cards_by_id.get(int(brief["id"]), []):
            data["venue_settled"] = brief["venue_settled"]
            data["venue_settled_result"] = brief.get("venue_settled_result")
            if brief.get(VENUE_CLOSED_NO_WINNER_KEY) is True:
                data[VENUE_CLOSED_NO_WINNER_KEY] = True
    return VENUE_ATTACH_READ


def _utc(dt: datetime | None) -> datetime | None:
    if not dt:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


_SPORT_LABEL_MAP: dict[str, str] = {
    "americanfootball_nfl": "NFL",
    "americanfootball_ncaaf": "NCAAF",
    "basketball_nba": "NBA",
    "basketball_wnba": "WNBA",
    "basketball_ncaab": "NCAAB",
    "baseball_mlb": "MLB",
    "icehockey_nhl": "NHL",
    "soccer_epl": "EPL",
    "soccer_usa_mls": "MLS",
    "soccer_uefa_champs_league": "UCL",
    "golf_pga": "PGA",
    "tennis_atp": "ATP",
    "tennis_wta": "WTA",
    "mma_mixed_martial_arts": "MMA",
    # #2621 — the four below are brands a reader knows by one name, where the
    # derived "COUNTRY LEAGUE" form below reads as a description instead
    # ("SPAIN LA LIGA"). Every other key is served by the derivation; this map
    # is for brands, never for patching the derivation's output.
    "soccer_spain_la_liga": "LA LIGA",
    "soccer_italy_serie_a": "SERIE A",
    "soccer_france_ligue_one": "LIGUE 1",
    "soccer_germany_bundesliga": "BUNDESLIGA",
}


def _numeric_source_probs(win_probability_sources) -> list[float]:
    """Extract the numeric home-probability reading from each win-prob source.

    ``win_probability_sources`` is a JSONB dict whose values are either a bare
    number or a ``{"value": number, ...}`` wrapper. Used to derive the L2-172
    cross-source-agreement signal without any DB work (the dict is already loaded
    on the event) — keep this cheap; it runs per card inside GET /api/feed.

    #4120 — THE KEY FILTER IS LOAD-BEARING, AND ITS ABSENCE WAS ARITHMETIC, NOT
    COSMETIC. This walked ``.values()`` and took anything numeric, and the column
    also carries ``betting_book_count`` — an integer count of sportsbooks, on
    1,348 events. ``cross_source_agreement`` is ``max - min <= 0.10``, so a
    reading of 13.0 in a list of probabilities makes the spread at least 12.9 and
    the verdict is **False every single time**. Measured on the live 892-event
    population 2026-09-08: ``sources_agree`` was True on 28 events and is True on
    153 once the count is excluded, with 301 verdicts changing. That signal feeds
    ``compute_confidence_score``, so a count of sportsbooks was quietly applying a
    "sources disagree" penalty to the Discover cards of every event that had a
    sportsbook line.

    173 of those events become ``None`` rather than True: the count was one of
    only two "readings", so removing it leaves fewer than two real sources and
    agreement is genuinely unmeasurable. That is the honest answer and the
    function's own contract ("drops it rather than guessing") — a fabricated
    False derived from a real source plus a count is not.

    THE ALLOWLIST IS ``SOURCE_WEIGHTS`` AND NOT THE DISPLAY REGISTRY, on purpose.
    This is the "how many opinions are there and do they agree" question, which
    is the aggregator's question — ``_tier1_readings`` answers it with exactly
    this set. It is also the set the shipped frontend mirror pins
    (``PROBABILITY_SOURCE_KEYS`` in ``lib/confidence.ts``, #3914, and its test
    reads ``SOURCE_WEIGHTS`` out of this Python and fails the moment the two
    part). The display registry is a superset — it also holds
    ``bainluck_aggregate``, our own blend, which must never be counted as an
    independent opinion about the blend. Serving and counting are different
    questions and are allowlisted separately;
    ``test_a_value_ios_cannot_decode_never_reaches_the_wire_4120`` pins that
    ``SOURCE_WEIGHTS`` is a subset of the display registry so the two can differ
    without contradicting each other.

    CU-4 (#5311) — A REFUSED READING MUST NOT REACH THIS EITHER, and here the
    cost of letting it through is the #4120 shape a second time. This is the
    "do the sources agree" question, and a leg the hero refuses is one that
    MANUFACTURES disagreement: a Polymarket derivative at 0.30 beside a real
    winner line at 0.60 makes ``max - min`` 0.30, ``sources_agree`` False, and
    ``compute_confidence_score`` applies a penalty to the Discover card of the
    very event whose hero already excluded that number. The ticket's ordering is
    eligibility BEFORE ranking, and this is a ranking input.
    """
    out: list[float] = []
    if not win_probability_sources:
        return out
    for k, v in win_probability_sources.items():
        if k not in SOURCE_WEIGHTS:
            continue
        if isinstance(v, bool):
            continue
        if is_refused(v):
            continue
        if isinstance(v, (int, float)):
            out.append(float(v))
        elif isinstance(v, dict):
            val = v.get("value")
            if isinstance(val, (int, float)) and not isinstance(val, bool):
                out.append(float(val))
    return out


def _outcomes_have_closing_line(outcomes) -> bool:
    """True when any already-loaded outcome carries a captured closing/settled
    price (``calibration_probability``). Attribute-only read on loaded rows — no
    lazy load, no query (safe inside GET /api/feed). L2-172 calibration signal."""
    for o in outcomes or ():
        if getattr(o, "calibration_probability", None) is not None:
            return True
    return False


def _get_sport_label(sport_key: str | None) -> str | None:
    """The competition chip a Discover card prints (EventCard.tsx renders it
    verbatim, so whatever this returns is what a reader sees).

    #2621: this used to fall back to ``parts[-1].upper()`` — the LAST
    underscore-delimited segment — which is a fragment of a name, not a name.
    An allowlist whose default is a plausible real word does not fail on a miss;
    it ships a confident wrong one. Measured over the 95 sport keys carrying
    events in a 10-day window, 83 miss the map and 58 of those clipped to a
    different word than the key supports: ``soccer_spain_la_liga`` printed
    ``LIGA`` (photographed on the landing page), Serie A printed ``A``, Ligue 1
    printed ``ONE``. Worse than wrong, the clip COLLIDES — ten competitions
    printed the single chip ``LEAGUE`` (UEFA Nations, Europa, Japan's J League,
    Sweden's hockey league…), three printed ``OPEN``, three ``BUNDESLIGA``
    across two different sports — so the chip was information-free exactly where
    a reader needs it to disambiguate.

    Keeping every segment but the leading sport family is honest for any key,
    including ones nobody has enumerated: a new ``tennis_wta_<tournament>_open``
    reads ``WTA <TOURNAMENT> OPEN`` the first time it ranks, with no map edit.
    It also beats naming the tournament alone, which would print one ``US OPEN``
    chip for both the ATP and the WTA draw.
    """
    if not sport_key:
        return None
    if sport_key in _SPORT_LABEL_MAP:
        return _SPORT_LABEL_MAP[sport_key]
    parts = [p for p in sport_key.split("_") if p]
    if len(parts) >= 2:
        return " ".join(p.upper() for p in parts[1:])
    return sport_key.upper()


def _compute_temporal_badge(
    *,
    status: str | None = None,
    resolution_date: datetime | None = None,
    created_at: datetime | None = None,
    now: datetime,
) -> str | None:
    """Compute a temporal badge for a feed card.

    Returns one of "Live", "Closing Soon", "New", or None.
    - Live events/markets get "Live"
    - Resolution within 48 hours → "Closing Soon"
    - Market created within last 24 hours → "New"
    - Resolution > 30 days away → None (and frontend should hide the date)
    """
    normalized_status = (status or "").lower()
    if normalized_status in ("live", "in_progress"):
        return "Live"

    res_dt = _utc(resolution_date)
    if res_dt:
        hours_until = (res_dt - now).total_seconds() / 3600
        if 0 < hours_until <= 48:
            return "Closing Soon"

    created_dt = _utc(created_at)
    if created_dt:
        hours_since_created = (now - created_dt).total_seconds() / 3600
        if hours_since_created <= 24:
            return "New"

    return None


def _is_sports_market_category(sport_category: str | None) -> bool:
    category = (sport_category or "").lower()
    return category in DISCOVER_SPORTS_CATEGORIES or category in {
        "sports",
        "racing",
    }


def _effective_resolution_thresholds(sport_category: str | None) -> tuple[float, float]:
    """Return leader/current and opening thresholds for stale-feed suppression."""
    if _is_sports_market_category(sport_category):
        return 0.90, 0.70
    return 0.95, 0.85


from app.utils.market_staleness import (
    expired_ladder_rungs as _expired_ladder_rungs,
    infer_market_real_world_end as _infer_market_real_world_end,
    is_title_implied_stale as _market_title_implied_stale_blocker,
    prices_have_stopped as _prices_have_stopped,
    stale_observation_keys as _stale_observation_keys,
)

# Both bound at MODULE scope deliberately, not called as
# `_futures_snapshot.price_poll_stamp(...)`: `test_futures_market_snapshot_lat_p174`
# walks the scoring loop's AST to prove every market attribute it reads is on the
# snapshot, and it refuses — by design — a call whose callee it cannot name, since
# a market escaping into an unresolvable callee is exactly where an unprojected
# read would hide. A plain module-level name is followable; an attribute call is
# not. (Gotcha #7: never re-import these inside a function — a local rebind raises
# UnboundLocalError at request time, not at import time.)
#
# `opening_baseline_stamp` (#4758) is reached one hop further out, from
# `_biggest_move_from_opening`, and the same analyser follows it there: the
# market is passed positionally into a module-level name, which is exactly the
# escape it is built to trace rather than refuse.
#
# `displayed_price_stamp` (#5809) is the third, and it is not reached off a
# market at all — it takes the printed legs. That is why it is safe under the
# same analyser: no market escapes into it.
#
# `dated_movement_points` (#4079 numeric half) is the fourth, and it is the same
# positional escape as `opening_baseline_stamp`: it reads `market_metadata`,
# which is in `MARKET_COLUMNS`, through `dated_movement_basis`. It is called at
# every site that serves a movement NUMBER, so a projection that stopped loading
# that column would silence badges rather than raise MissingGreenlet inside the
# per-item serializer (gotcha #42) — the refusal the analyser exists to protect.
from app.utils.futures_market_snapshot import (
    CARD_PRICE_AGE_LEG_COUNT,
    dated_movement_points,
    normalized_field_comparisons,
    opening_baseline_stamp,
    unpriced_opening_ids,
    price_poll_stamp as _price_poll_stamp,
    displayed_price_stamp as _displayed_price_stamp,
    outcome_observed_at as _outcome_observed_at,
    outcome_prints_a_price as _outcome_prints_a_price,
)

def _drop_stale_observation_legs(market, outcomes: list, stale_ids=None) -> list:
    """Legs not observed alongside the rest of their own board, gone (#7537).

    🔴 #7274 IS A CONTRACT BETWEEN TWO SURFACES, SO ITS MEMBERSHIP RULES COME
    IN PAIRS. That issue closed on one sentence — "the membership rule is
    SHARED, not the divisor ... so the two surfaces cannot drift into two
    answers about which rungs are real" — and #7537 adds a membership rule to
    `_format_market_detail`. A rule the detail page applies and this file does
    not is #7274 reopening under a new name, which is why this is not optional
    wiring. Codex ruled it directly on 2026-09-20: "Feed/detail (and applicable
    category/timeline consumers) must share eligibility."

    ═══ MEASURED ON THE SERVED FEED, NOT ON THE POPULATION ═══

    Live's census found 100 squeezed boards of 7,933 and could not find one on
    page one, which is true and is the wrong window: page one is the top ~60 by
    score, and the card pool is wider. Over the 115 futures cards `/api/feed`
    actually served on 2026-09-20, FIVE carry a priced stale leg and THREE would
    print a different rounded leader percent on card and page once #7537 lands.
    The worst is live's own specimen, market 3971707 (*Super League Rugby
    Champion*, tier 1, open, ME) — served as a card, not hypothetical:

        leg `Leeds Rhinos`, raw 0.3950 (Kalshi's own midpoint)
          card  36.1%   page  30.2%   <- 5.9 points apart TODAY, already #7274
          card  36.1%   page  39.5%   <- after #7537, page honest, card not
          card  39.5%   page  39.5%   <- with this function

    Eleven of its fourteen legs were last written 2026-09-06 at one microsecond;
    three were written today. The card divides by 1.0951 of fossil-inflated
    mass, the contemporaneous legs sum to 0.6350, and 0.6350 is under
    `_feed_display_scale`'s 1.05 floor — so the card stops scaling at all and
    prints the price Kalshi is quoting. Both surfaces then divide by one
    instant, which is the whole of #7537.

    ⚠️ THE STAMP IS READ THROUGH `_outcome_observed_at`, NEVER OFF
    `last_updated`. A rehydrated snapshot leg does not carry that column at all
    (`OUTCOME_LOAD_ONLY_EXTRA`, not `OUTCOME_COLUMNS`), and `_as_utc` answers
    `None` for a non-datetime rather than raising — so the obvious wiring is not
    a crash, it is a filter that silently does nothing on the cached path while
    passing every ORM-row test. See that function's own note.

    DROPPED HERE, not withheld as the detail page withholds. The two surfaces
    owe each other one DIVISOR, not one render: a detail table row can print "-"
    in a column, a card has no such affordance, and every sibling membership
    rule in this chain (expired rungs, fabricated books, unrankable placeholders)
    already drops. `outcome_count` reads `len(market.outcomes)` off the DB row,
    so the reader's "14 outcomes" is untouched by what this removes — the
    identity add-back #7274 needed is structurally unnecessary here.

    BEFORE THE LEADER PICK, for the phantom filter's reason one line down: a
    fossil that outranks the live prices does not merely inflate the divisor, it
    NAMES THE CARD'S LEADER off a book the venue no longer keeps. The detail
    page reaches the same place from the other side — a withheld row reads as 0
    and can never be crowned.

    OPEN MARKETS ONLY (#7274's own bound, and live's): a settled board is a
    RESULT, and a result shows what ran.

    ⚠️ THE WHOLE BOARD IS ASKED; ONLY A PRICED LEG IS DROPPED — TWO STEPS, AND
    CERT-3188 BLOCKED THE ONE-STEP VERSION. The first cut narrowed the
    GENERATOR to priced legs, which reads as the same rule and is not:
    `stale_observation_keys` measures every stamp against the newest stamp IN
    THE SET IT IS GIVEN, so narrowing the input also moves the reference
    instant. The counterexample the bus found is two eight-day-old priced legs
    beside one freshly-observed `NULL`-priced leg — detail's reference is that
    fresh stamp and it withholds both prices, while a priced-only reference is
    itself eight days old, nothing is stale, and the card keeps both. A tap
    then still turns a number into a blank, which is the exact defect #7537
    exists to close, re-entering by the back door. So the board dates the
    board — the detail half's own generator pairs every row in
    `sorted_outcomes` with the raw stamp column, and that is the same
    population this passes.

    (Named in words rather than quoted as an attribute access on purpose:
    CERT-949's guard scans this module for a per-outcome read of that column,
    stripping `#` comments but not docstrings, so quoting detail's line here
    reddened a shard on prose alone. The rule it protects is real and this
    function obeys it — the stamp is read through `_outcome_observed_at`.)

    The priced test moves to the DROP instead, where #6256's boundary actually
    lives and where it costs nothing: this is a rule about a DIVISOR, and a leg
    rendering no price is in no divisor — so dropping it wins nothing here and
    costs something elsewhere. `test_unpriced_leg_cannot_date_the_mark_6256`
    keeps a specimen (*Which party will win the House in 2026?*) whose whole
    tail is `NULL` and 125 days old, and a blanket drop deletes that card's
    blank rows and with them the shipped guard that they must not date the
    card's age mark. That suite went red on exactly this and was right to.
    `displayed_price_stamp` drew the same line one function over — "a leg that
    prints no number is not a price fact either" — so this is the module's
    existing rule applied again rather than a new exception. A blank row can
    therefore still never be DROPPED, which is all #6256 ever asked; what it
    can now do is date the board, which is what detail already lets it do.

    FAILS OPEN. `stale_observation_keys` measures against the board's own newest
    stamp, so the leg holding that stamp is never stale and the empty set is
    structurally impossible — live confirmed 0 all-stale boards of 7,933. The
    guard below is therefore unreachable by construction and kept anyway,
    because the harmful direction here is taking a card's numbers away: an
    all-stale board keeps every leg rather than becoming a card with nothing on
    it. Note the contrast with the expired-rung block, which `continue`s the
    whole card — an expired rung CANNOT happen, while a stale leg only lacks a
    current witness, and those two facts do not earn the same remedy.
    """
    if getattr(market, "status", None) != "open":
        return outcomes
    stale_ids = _resolve_stale_ids(market, outcomes, stale_ids)
    if not stale_ids:
        return outcomes
    survivors = [
        o
        for o in outcomes
        if o.id not in stale_ids or not _outcome_prints_a_price(o)
    ]
    return survivors or outcomes


def _resolve_stale_ids(market, outcomes: list, stale_ids=None) -> set:
    """The legs this board has not observed lately, computed once per card (#8237).

    The exact counterpart of `_resolve_withheld_ids` below, and it exists for the
    same reason: the DROP above and the DIVISOR GATE must not form two opinions
    about which legs the detail page refused. A caller that has already computed
    the set passes it in; anyone else gets it derived here, from one rule.

    🔴 THE CALLER COMPUTES IT BEFORE THE DROP, AND THAT ORDERING IS THE WHOLE
    POINT. `_drop_stale_observation_legs` removes the PRICED stale legs, so a
    gate that derives this set from the post-drop list sees an empty one on
    exactly the boards whose staleness was priced — the "asked after the drop"
    shape CERT-3330 blocked on #7632's first cut, and the one #8237's own gate
    is placed before `_drop_withheld_price_legs` to avoid. Deriving it here is
    correct only for a caller that has not dropped yet.

    OPEN MARKETS ONLY, the drop's bound and the page's (`futures.py`'s union adds
    this term under the same `status == "open"` test): a settled board is a
    RESULT and keeps every leg.
    """
    if stale_ids is not None:
        return stale_ids
    if getattr(market, "status", None) != "open":
        return set()
    return _stale_observation_keys(
        (o.id, _outcome_observed_at(o)) for o in outcomes
    )


def _drop_withheld_price_legs(market, outcomes: list, withheld_ids=None) -> list:
    """Legs whose price the DETAIL PAGE refuses, gone from the card too (#7632).

    🔴 THE CARD USED TO PRINT PRICES THE PAGE WITHHOLDS. `/futures/{id}` screens
    every leg through five arms — unsupported price, refuted midpoint,
    book-refuted, empty book, unlocated-in-a-broken-field — and renders `-` for
    the ones it refuses. The card ran NONE of them. Three boards on the served
    feed of 2026-09-23 06:09Z, matched by outcome id:

        61960017  WTA Seoul      card: Birrell 49% · Tararudee 49% · Bondar 49%
                                 page: prices 1 of 16 legs; all three refused
        61437318  WTA Singapore  card leader Kasatkina 31%, Tjen 29%
                                 page refuses both (15 of 19); hero Eala 28.5%
        61734333  LPGA NW Ark.   page refuses 100 of 144, prints Yamashita 11%
                                 card divides by the fuller mass, prints 7.65%

    Seoul is the plainest: a card offering three co-favourites at 49% lands on a
    page that will not price any of them. Singapore is the worst kind — the card
    NAMES A LEADER the page refuses, so the story inverts on the tap. LPGA is
    the divisor arm, every leg off by the same 0.6955.

    ═══ THIS IS #7537's RULE, NOT A NEW ONE ═══

    `_drop_stale_observation_legs` one function up exists because "the
    membership rule is SHARED, not the divisor ... so the two surfaces cannot
    drift into two answers about which rungs are real" (#7274). That closed the
    FOSSIL class — a leg nobody observed when its siblings were observed. This
    closes the REFUSED class — a leg the page observed and declined to believe.
    Same contract, second half; the sibling's docstring never claimed this one.

    DROPPED HERE, not withheld as the page withholds, for the sibling's exact
    reason: the two surfaces owe each other one DIVISOR, not one render. A
    detail row can print `-` in a column; a card has no such affordance, and
    every other membership rule in this chain already drops. `outcome_count`
    reads the DB row, so the reader's "16 outcomes" is untouched.

    BEFORE THE LEADER PICK, which is the half Singapore needs: a refused price
    that outranks the believed ones does not merely inflate the divisor, it
    NAMES THE CARD'S LEADER off a number the page will not show.

    ⚠️ `None` IS NOT `[]` AND THE TWO MUST NOT COLLAPSE. `None` means the arms
    never ran for this carrier — a market that did not come through the snapshot
    builder — and drops nothing, which is the pre-#7632 card and the fail-open
    direction. `[]` means they ran and refused nothing. Reading a missing field
    as "refuse everything" would empty cards on any path that skipped the
    builder; reading it as `[]` would let a carrier that never ran the arms look
    identical to a healthy board, which is how a shared artifact becomes "a
    DIFFERENT feed, not a cheaper one". The wire column's note carries the same
    warning from the producing end.

    AN ALL-REFUSED BOARD HAS NO SURVIVORS, AND ITS CARD IS NOT SERVED (#7586).
    This used to fail open — `survivors or outcomes` kept every leg rather than
    leave a card with nothing on it, on the reasoning that taking a card's
    numbers away was the harmful direction. Production answered that: ATP
    Chengdu (62228710, 2026-09-25 08:36Z) was served as "New favorite: Valentin
    Vacherot (49%)" over two more legs at 39%, and its page said "No current
    prices for this market" — `prices_withheld: 16` of 16. That is #7632's
    Seoul shape (three co-favourites at 49% on a page that prices none of
    them) getting back in through the one clause that let it. A card whose
    every number the page refuses is not "no worse than today"; it is the
    defect. So the empty list is returned as it is, and BOTH serializers skip
    the card when this drop emptied a board that had legs — before the leader
    pick, the ranking and the divisor, like the expired-rung `continue`.
    Everything short of all-refused is unchanged: `None` drops nothing, `[]`
    drops nothing, a partly refused board keeps its survivors, and a settled
    board keeps every leg. The stale sibling keeps its `survivors or outcomes`
    (measured: no live board is all-stale), which is out of this scope.

    ═══ TWO CARRIER SHAPES, ONE RULE (CERT-3330) ═══

    `withheld_ids` is for the caller that computed the set but has nowhere to
    put it. Discover hydrates PLAIN carriers through the snapshot builder, so
    its set arrives on `withheld_outcome_ids` and the `__dict__` read below
    finds it. Sports mode (`_score_sports_mode_futures`) loads ORM rows
    directly and never passes through that builder, so on the first cut of
    #7632 its call to this function read `None` on every board and dropped
    nothing — the ship was INERT on the live Sports path while a source-order
    guard reported it present. CERT-3330 blocked exactly that.

    An argument rather than a second field because the ORM row has no honest
    place to keep one: stamping an unmapped key into a mapped instance's
    `__dict__` would make the two surfaces differ in how the set ARRIVES while
    claiming they share how it is APPLIED, which is the drift this function
    exists to prevent. Passing it keeps one rule and makes the wiring visible
    to a test — `None` still means "the arms never ran for this carrier" and
    still drops nothing, so a board the builder omitted (it raised; see
    `withheld_price_outcome_ids_for_markets`) serves at its pre-#7632 numbers
    on both paths.

    OPEN MARKETS ONLY, the sibling's bound and #7274's: a settled board is a
    RESULT, and a result shows what ran.
    """
    if getattr(market, "status", None) != "open":
        return outcomes
    withheld = _resolve_withheld_ids(market, withheld_ids)
    if not withheld:
        return outcomes
    withheld_ids = set(withheld)
    return [o for o in outcomes if o.id not in withheld_ids]


def _resolve_withheld_ids(market, withheld_ids=None):
    """The detail page's withheld set for this carrier, whichever shape it arrives in.

    Lifted out of `_drop_withheld_price_legs` by #8237 so the DROP and the
    DIVISOR GATE cannot form two opinions about which legs the page refused —
    the same one-rule discipline the drop's own docstring applies to membership.

    `__dict__.get`, never `getattr` — a rehydrated snapshot always carries this
    attribute (it is in `DERIVED_MARKET_COLUMNS`), and a carrier that does NOT
    must answer `None` rather than lazy-load or raise inside the per-item
    serializer (gotcha #42, and the module's rule one file over).

    ⚠️ `None` IS NOT `[]`, and both callers depend on it: `None` means the arms
    never ran for this carrier, so the drop drops nothing and the gate refuses
    nothing (the pre-#7632 card, the fail-open direction).
    """
    return (
        withheld_ids
        if withheld_ids is not None
        else getattr(market, "__dict__", _NO_MARKET_DICT).get("withheld_outcome_ids")
    )


def _field_has_withheld_legs(
    market, outcomes: list, withheld_ids=None, stale_ids=None
) -> bool:
    """Did the DETAIL PAGE refuse a price on any leg of THIS card's field (#8237)?

    The answer `normalize_display_probs` gets as `field_complete=False`, asked on
    the card's side of the same field, so the two surfaces stop dividing a
    one-winner field by two different numbers.

    ══ THE PAGE'S SET IS A UNION OF TWO TERMS, AND THE FIRST CUT ASKED ONE ══

    `futures.py` composes the answer this mirrors in three lines:

        _withheld_ids = await _withheld_price_outcome_ids(db, market)   # 5 arms
        if status == "open":
            _withheld_ids |= stale_observation_keys(...)                # + #7537
        _field_complete = not _withheld_ids

    #8237's first cut read the ARMS ONLY, and repaired 10 of its 13 pre-registered
    boards on that alone. The three that stayed split — with two later entrants, 5
    on the served feed of 2026-09-23 17:xxZ — are withheld by the SECOND term, and
    the arms genuinely have nothing to say about them. MEASURED, page beside the
    stored rows (`page_wh` = `prices_withheld`, `storedNULL` = legs whose
    `current_probability` IS NULL):

        128718    MLS Cup Winner        31 legs   storedNULL  1   page_wh  1
        7435308   MLB AL Comeback POY   11 legs   storedNULL  1   page_wh  1
        9962834   NCAA FB 2027 Champ   109 legs   storedNULL 93   page_wh 67
        12764689  DWTS S35 Winner       53 legs   storedNULL 37   page_wh 37
        16634605  Next PM of Romania    49 legs   storedNULL 13   page_wh  1
        ---- the two boards the first cut DID repair, as the contrast arm ----
        52755536  2031 Championship     26 legs   storedNULL  0   page_wh  7
        2417016   Pro Baseball Matchup 225 legs   storedNULL  0   page_wh100

    🔴 EVERY WITHHELD LEG ON THE FIVE IS STORED-NULL, AND EVERY ONE ON THE TWO
    REPAIRED BOARDS CARRIES A REAL PRICE. That is not a coincidence, it is the
    mechanism: `is_empty_book_midpoint` opens `if probability is None: return
    False`, and a price that does not exist cannot be refuted by a book either —
    so all five arms are structurally SILENT on a leg that was never priced. The
    five boards' oldest stamp is `2026-05-12` against a newest of `2026-09-23`,
    four months, so `stale_observation_keys` names them and the page withholds
    on that term alone. The card's gate had no such term and so read `complete`.

    🪤 AND THE DIVISOR IDENTITY IS WHAT SAID SO BEFORE ANY CODE WAS READ. On all
    five, `implied_div == priced_sum` to four decimals (1.0586/1.0585 ·
    1.0760/1.0760 · 1.0522/1.0525 · 1.2937/1.2935 · 1.0771/1.0770). A gate that
    fired and computed a WRONG divisor would not land on the priced sum exactly;
    one that was never asked divides by precisely the legs that carry a number.
    The residual's signature, not its count, is what identified the missing term.

    🔴 CALLED ON THE PRE-DROP LIST, and that is the whole subtlety. #7632 DROPS
    the refused legs from the card (the page nulls them in place), so by the time
    the divisor is computed the card's field no longer contains the evidence that
    it is incomplete — it looks like a healthy 125-leg field that happens to sum
    to 1.291. Asked after the drop, this function would answer `False` on exactly
    the boards it exists to catch.

    🪤 AN INTERSECTION FOR THE ARMS, TRUTHINESS FOR THE STALE TERM, AND THE TWO
    ARE NOT AN INCONSISTENCY. `withheld_outcome_ids` is computed over the WHOLE
    market, so the legs it names need not appear in the list this card is built
    from (dedup, the stale-observation drop and the mixed-binary strip all run
    around here) — hence the intersection. `league_futures.py` makes the same
    distinction in the same words: "what the gate has to describe is what THIS
    payload refused to print". The stale set is already computed FROM this card's
    own list by `_resolve_stale_ids`, so it needs no second narrowing; asking an
    intersection of a set with the list it was derived from is a no-op that reads
    as a safety check. Each term is narrowed exactly once.

    OPEN MARKETS ONLY, the drop's bound and the page's: a settled board keeps
    every leg, so there is nothing for the gate to describe.
    """
    if getattr(market, "status", None) != "open":
        return False
    withheld = _resolve_withheld_ids(market, withheld_ids)
    if withheld:
        withheld_ids = set(withheld)
        if any(
            getattr(o, "id", None) in withheld_ids and open_kalshi_yes_bid(market, o) != 0
            for o in outcomes
        ):
            return True
    # The page's second union term. Reached even when the arms named nothing,
    # which is the whole of the residual: on all five specimens above the arms
    # are empty and this is the only term that can answer.
    return bool(_resolve_stale_ids(market, outcomes, stale_ids))


#: Read-only stand-in for the instance dict of a carrier that has none, so the
#: read above stays a `__dict__` read on every shape. Module-level and never
#: written to, the same construction `futures_market_snapshot` uses.
_NO_MARKET_DICT: dict = {}


def _withhold_unsupported_field_leader(
    item: dict, market, screened_outcomes: list, *, field_incomplete: bool,
    stale_outcome_ids: Collection[int] = (),
) -> None:
    """Keep the market link when the full screened field cannot support a leader."""
    data = item["data"]
    card = data.get("discover_card") or {}
    if (
        data["status"] != "open"
        or data["market_type"] not in ("field", "participation")
        or card.get("suggested_format") != "outcome_distribution"
        or card.get("ladder_treatment_refused")
    ):
        return

    metadata = market.market_metadata
    shape = metadata.get("shape") if isinstance(metadata, dict) else None
    expected = shape.get("expected_winners") if isinstance(shape, dict) else None
    places = field_winner_places(market.name, _market_exclusivity(market), expected)
    field_outcomes = drop_duplicate_legs(market.outcomes, lambda outcome: outcome.external_id)
    graded = {
        outcome.id: getattr(outcome, "is_winner", None) is True
        for outcome in field_outcomes
        if row_carries_a_verdict(getattr(outcome, "resolution_source", None))
    }
    if places is not None:
        places -= sum(graded.values())
    open_prices = {
        outcome.id: outcome.current_probability
        for outcome in screened_outcomes if outcome.id not in graded
    }
    missing_price_ceiling = None
    if places == 1 and getattr(market, "source", None) == "kalshi":
        priced_ids = {
            outcome_id for outcome_id, probability in open_prices.items()
            if probability is not None and isfinite(probability) and 0 <= probability <= 1
        }
        missing = [
            outcome for outcome in field_outcomes
            if outcome.id not in graded and outcome.id not in priced_ids
        ]
        if any(open_kalshi_yes_bid(market, outcome) == 0 for outcome in missing):
            field_incomplete = True
            missing_price_ceiling = greatest_trusted_ask_ceiling(
                getattr(outcome, "current_yes_ask", None)
                if outcome.id not in stale_outcome_ids and open_kalshi_yes_bid(market, outcome) == 0
                else None
                for outcome in missing
            )
    incomplete = field_leader_is_unsupported(
        open_prices.values(),
        places,
        open_outcome_count=len(field_outcomes) - len(graded),
        omitted_contender=field_incomplete,
        missing_price_ceiling=missing_price_ceiling,
    )
    data["field_price_coverage_incomplete"] = incomplete
    if not incomplete:
        return

    notice = "No recent probability"
    item.update(headline=None, reason=notice, context_summary=notice)
    data.update(
        top_outcomes=[],
        hook_description=None,
        price_observed_at=None,
        card_sum_reason=None,
    )
    # Both card formats and their share text pick a leader from these rows.
    data.pop("discover_card", None)
    data.pop("full_field_rendered", None)
    data.pop("matched_outcomes", None)


def _card_price_observed_at(displayed_outcomes: list) -> str | None:
    """WHEN THE PRICES ON THIS CARD WERE LAST SEEN, for the reader (#5752).

    The value is `displayed_price_stamp` over THE VERY LEGS THE CALLER IS ABOUT
    TO PRINT — the argument is `printed_outcomes`, the same list
    `top_outcomes_data` is built from, not a market to re-derive them off — and
    this function exists only to put the result on the wire as an ISO string.
    (Spelled without the attribute dot on purpose: `test_my_stuff_price_
    freshness_cert949` scans this module for per-outcome reads of that column
    and strips `#` comments but not docstrings, so the qualified name in prose
    reads to it as a read.) It is a named function rather than an inline
    expression at each of the two futures serializers because those two have
    drifted before (#1698, CERT-622, #2088 each record a column that landed on
    one and missed the other), and a card that discloses its age on Discover but
    not on the `MORE X` rail is exactly the defect #5752 was filed on.

    ═══ THE OLDEST LEG THE CARD SHOWS — NOT THE NEWEST LEG IT HAS (#5809) ═══

    This read `price_poll_stamp`, the market-wide `MAX`, until #5809 measured
    what that does to the one card the mark exists for. `PriceAgeMark` only
    draws above thirty minutes, so a market with one freshly-touched leg served
    a stamp of ~0 and the card drew NOTHING while the three probabilities it
    printed were a day old. Specimen: market `108445`, "2028 Democratic
    presidential nominee", whose served stamp was byte-identical to the
    observation time of a 1% candidate the card does not display.

    So the value is now `MIN` over the legs the card PRINTS — and the change is
    a narrowing of the SET, not an inversion of the rule.
    `lib/sourceAge.ts`'s `oldestSourceStamp` has always taken the oldest, and
    this now agrees with it for the same reason: three displayed probabilities
    are three facts, one mark speaks for all of them, and the oldest is the only
    claim all three support. `heroFreshness` again — max WITHIN a number, min
    ACROSS facts.

    The measurement the `MAX` was defending is intact and is why the fold is
    over the printed legs rather than all of them: a single dead leg (measured:
    one market's fifth leg at 123 DAYS while its leader was 50 minutes old) must
    not date a card whose prices are current, and it cannot, because the card
    does not print it.

    ═══ THE PRINTED LEGS, NOT THE TOP THREE BY PROBABILITY ═══

    #5809's first half folded per market over the top three by probability,
    which is a close PROXY for "displayed" and is not one. The card prints the
    top three of a list that has been through `drop_duplicate_legs`, the
    expired-rung and fabricated-book gates, `display_rank_order`,
    `drop_incoherent_ladder_outcomes`, `_strip_mixed_binary_meta` and
    `drop_dominant_field_outcomes` — and the two serializers below do not apply
    the same chain as each other. So on any card those filters touch, a
    market-level fold reads a leg the reader cannot see AND skips one they can.
    Nothing computed away from the selection can be right about it, which is why
    this takes the selection as its ARGUMENT and re-derives nothing. The
    per-leg carrier that makes the fold answerable on a rehydrated snapshot is
    `DERIVED_OUTCOME_COLUMNS`; its cost is measured in that module's note.

    ═══ ABSENT IS NOT ZERO ═══

    `None` propagates. `displayed_price_stamp` returns `None` when no printed
    leg carries an observation — "we do not know" — and the client draws nothing
    for it rather than a stamp it cannot support. Serving the key with a null is
    the #2088 rule: null is "checked and there is no stamp", absence is "a
    payload from before this shipped".

    `_utc` for the same naive/aware reason as `resolution_date` beside it: the
    two carriers hand back stamps that differ in tzinfo, and an isoformat with
    no offset is read by `Date.parse` as LOCAL time in the reader's browser,
    which would age a fresh price by the reader's own UTC offset.
    """
    stamp = _utc(_displayed_price_stamp(displayed_outcomes))
    return stamp.isoformat() if stamp else None


def _market_base_trace(market: FuturesMarket, now: datetime) -> dict:
    blockers: list[str] = []
    if market.status != "open":
        blockers.append("not_open")
    if market.event_id is not None:
        blockers.append("event_linked_game_market")
    resolution_date = _utc(market.resolution_date)
    if resolution_date and resolution_date < now:
        blockers.append("past_resolution")
    title_stale_blocker = _market_title_implied_stale_blocker(
        market.name,
        getattr(market, "llm_sport_category", None),
        now,
    )
    if title_stale_blocker:
        blockers.append(title_stale_blocker)
    if re.search(r"\bvs\.?\b", market.name or "", re.IGNORECASE):
        blockers.append("game_name_filtered")

    return {
        "eligible": not blockers,
        "blockers": blockers,
        "checks": {
            "status": market.status,
            "event_id": market.event_id,
            "resolution_date": resolution_date.isoformat() if resolution_date else None,
            "would_be_title_implied_stale": bool(title_stale_blocker),
            "title_implied_stale_reason": title_stale_blocker,
            "game_name_filtered": bool(
                re.search(r"\bvs\.?\b", market.name or "", re.IGNORECASE)
            ),
        },
    }


_GENERIC_BINARY_NAMES = {"yes", "no"}


def _strip_mixed_binary_meta(outcomes: list) -> list:
    """#235 Item 2: drop a Yes/No *parent binary* from a candidate distribution.

    A non-neg-risk Polymarket event ("Who will Taylor Swift's bridesmaids be?")
    folds its base "will it happen at all" Yes/No sub-market AND every nominee
    sub-market onto one parent market (`polymarket_event`). The card then mixes a
    generic "No 64.5% / Yes 35.5%" pair with the nominee list (Gigi Hadid 0.35%,
    …) — a binary merged into a candidate field.

    When the outcome list contains BOTH a generic Yes/No pair AND >=2 non-generic
    named candidates, the Yes/No meta is stripped so the card renders a clean
    nominee distribution. A pure binary market (only Yes/No, no named candidates)
    is returned untouched — one side at 0.5 there is legitimate.
    """
    named = [
        o for o in outcomes
        if (getattr(o, "name", "") or "").strip().lower() not in _GENERIC_BINARY_NAMES
    ]
    generic = [
        o for o in outcomes
        if (getattr(o, "name", "") or "").strip().lower() in _GENERIC_BINARY_NAMES
    ]
    if generic and len(named) >= 2:
        return named
    return outcomes


def _outcomes_are_cumulative_ladder(
    all_sorted_outcomes: list, question: str | None = None,
) -> bool:
    """Is this futures field ONE cumulative ladder? (#7641)

    The object-shaped twin of `_leader_is_ladder_rung`. That one answers for the
    copy on a list of already-serialized dicts; this one answers for the DIVISOR,
    which is decided earlier, on the outcome rows themselves (ORM on the live
    path, rebuilt snapshot rows on the cached one — `name` is in
    `OUTCOME_COLUMNS`, so both carry it).

    Both delegate to `cumulative_outcome_ladder` and neither re-implements the
    grammar, so the card cannot decide it is looking at a ladder for the purpose
    of one sentence and a distribution for the purpose of the numbers in it.

    `dates=True` (#7650) — see `_leader_is_ladder_rung`, which passes it too.

    `question` (#7674) is the market's RAW name, and raw deliberately: this asks
    what the field IS, not what the card calls it. `clean_market_display_name`
    already strips the ` at ___` blank off the EXCLUSIVE twin of this shape, so
    reading the cleaned name would make the answer depend on a display rule that
    is free to change for display reasons. Passed here and at
    `_leader_is_ladder_rung` together, for the reason documented there.
    """
    return (
        cumulative_outcome_ladder(
            [{"name": getattr(o, "name", None)} for o in all_sorted_outcomes],
            name_key="name",
            dates=True,
            question=question,
        )
        is not None
    )


def _market_exclusivity(market) -> bool | None:
    """``FuturesMarket.mutually_exclusive`` as #8224's overround ceiling reads it.

    🪤 THE `getattr` DEFAULT IS HARMLESS BUT ITS ORIGINAL REASON WAS FALSE, and it
    was written here as a load-bearing warning, so it was believed — it cost
    discover/437 and int512 a pass each before anyone read the loader (#8237).
    The retired claim: "a v6 payload still in Redis has no such attribute, so a
    bare `market.mutually_exclusive` would raise inside the card builder". It
    cannot. `SNAPSHOT_SCHEMA_VERSION` is **8**, `mutually_exclusive` has been in
    `MARKET_COLUMNS` since #7808, and `futures_market_snapshot.py` REJECTS a
    version-mismatched payload outright (`payload.get("v") != ...` -> `None`)
    rather than reading it short. There is no degraded-read path to protect
    against; a rehydrated carrier either carries the column or is not used.

    The `getattr` stays, because a default that cannot fire costs nothing and the
    ORM/snapshot pair is exactly where gotcha #42 applies — but it is ordinary
    defensiveness, not the mitigation of a measured hazard. Do not reason from it.

    `None` IS still load-bearing, for a different and real reason: it is read as
    "caller does not know" and keeps BOTH per-class widenings off — #8224's 1.60
    ceiling and #8237's withheld gate — so an unknown field is served exactly as
    it was before either, never a silently widened repair.
    """
    return getattr(market, "mutually_exclusive", None)


def _feed_display_rows(outcomes: list, market=None) -> list[dict]:
    rows = [
        {"id": getattr(o, "id", None), "name": getattr(o, "name", ""),
         "probability": o.current_probability, "is_winner": getattr(o, "is_winner", None),
         "resolution_source": getattr(o, "resolution_source", None)}
        for o in outcomes
    ]
    if getattr(market, "source", None) == "kalshi":
        mark_kalshi_ask_ceilings(market, rows, {o.id: o for o in outcomes})
    return rows


def _feed_display_scale(
    all_sorted_outcomes: list, question: str | None = None, *,
    mutually_exclusive: bool | None = None, field_complete: bool = True, market=None,
) -> float:
    """The detail page's full-field divisor, before the card preview (#11995)."""
    from app.utils.outcome_display import display_probability_divisor

    if _outcomes_are_cumulative_ladder(all_sorted_outcomes, question):
        return 1.0
    return display_probability_divisor(
        _feed_display_rows(all_sorted_outcomes, market),
        mutually_exclusive=mutually_exclusive,
        field_complete=field_complete, question=question,
    ) or 1.0


def _scale_display_probability(prob, scale: float):
    """Apply the card's single display scale to one probability (or None)."""
    if prob is None or scale == 1.0:
        return prob
    return round(float(prob) / scale, 8)


def _dated_movement_on_card_scale(market, outcome, scale: float, now, comparisons=None):
    """The dated 24h move for a printed card row — or `None` when the card's
    own normalization has put the printed percent on a scale the history
    cannot be read on (#4079, codex's scale ruling 2026-09-19).

    ═══ WHY THE SCALE DECIDES WHETHER THERE IS AN ANSWER AT ALL ═══

    `dated_movement_points` is raw−raw: the price the sweep OBSERVED subtracted
    from the price stored now. That is the honest arithmetic and it is the one
    the detail ladder serves. But on an independent-binary card
    `_feed_display_scale` divides every VISIBLE percent by the all-outcome sum,
    and it does not — cannot — divide the bank, because the bank holds a price
    and not a percentage of a denominator that has itself moved since.

    So on a normalized card the raw move is a true number about a quantity the
    reader is not being shown. MEASURED on production page one 2026-09-19: of
    18 movement-carrying cards, 2 were scaled and both drew a badge —
    `58776433` printed **59%** (raw 0.505) beside **+12.5**, where the percent
    the reader actually watched moved **+14.6**. Neither number is wrong; the
    pairing is.

    ═══ AND THE DISPLAY-SCALED SUBTRACTION IS NOT THE REPAIR ═══

    🔴 Dividing the raw delta — or the banked price — by TODAY's denominator
    does not recover what the card printed yesterday. The denominator is the
    sum of every leg's current price, so it moves whenever any leg moves; a
    +14.6 computed that way asserts a historic displayed percent nobody
    observed and no column stores. Codex ruled that out by name. Recovering it
    honestly would need a banked DISPLAY basis, which is a wire contract and a
    writer, not a serving fix.

    What is left is the one thing that is true: on this card, today, there is
    no supported claim about the change in the number on screen. So there is no
    number. Every client already draws nothing for a null movement.

    ═══ WHAT THIS DOES NOT TOUCH ═══

    The PRICE, the card, its rank and its score are untouched — `scale` is read
    here, never written, and the stored column keeps every reader it has
    (`/api/futures/movers`, `compute_futures_highlight`, the confidence signal,
    the archetype's `movement_stored`). This narrows a CLAIM, exactly as the
    dating itself does.

    Nor does it touch the raw-scale readers. `matched_outcomes` serves the raw
    `current_probability` beside its movement, so raw−raw is like-with-like
    there and it goes on calling `dated_movement_points` directly — the rule is
    about the pairing, not about the subtraction.
    """
    if comparisons is not None:
        return comparisons.get(outcome.id, {}).get("probability_change_24h")
    if scale != 1.0:
        return None
    return dated_movement_points(
        market,
        outcome.id,
        outcome.current_probability,
        outcome.probability_change_24h,
        now=now,
    )


def _card_outcome_name(outcome) -> Optional[str]:
    """The club a reader sees on a feed card, completed from the rung's ticker.

    The feed is the FOURTH reader path of the #6479 engine, after the board
    detail (#6479), search (#6447) and the chart legend (#6513) — and the only
    one on page one. `2027 Pro Football Champion` led /sports with a headline
    reading `Los Angeles R leads at 11%`, and `Pro Baseball Champion` with
    `Los Angeles D leads at 31%`. Neither is a club.

    ── WHY THIS IS A LABEL HELPER AND NOT AN UPSTREAM REPAIR ────────────────────

    The obvious fix — repair the name once where the outcomes are loaded — is
    the wrong one, because the same rows feed predicates that are matched
    against PROVIDER text and must keep seeing it: `drop_dominant_field_outcomes`
    dedups on the shipped string, `_team_name_matches` compares a saved team
    against it, and the hook/feature-token derivations tokenise it. Those read
    `o.name` directly and deliberately still do. Only the sites whose value is
    printed go through here.

    Returns the shipped name unchanged whenever the engine declines, which stays
    the common case: it is id-anchored on the rung's own Kalshi outcome ticker
    AND requires the venue's shipped text to agree, so `Chicago C` on a board
    whose ticker says `CWS` is left truncated rather than renamed to the wrong
    club.
    """
    return reader_outcome_name(outcome.external_id, outcome.name) or outcome.name


def _card_display_names(outcomes) -> dict[str, str]:
    """Map each rung's RAW provider name to the label a reader should see.

    🔴 **A name that is printed is also, three times over, a lookup key**
    (#6552, int390's hold on `949549db5`). `leader_name`, `top_mover_name` and
    `top_surprise_name` are each matched by string equality against
    `outcomes_data[*]["name"]` — which is raw `o.name` — and `leader_name` is
    additionally compared with the stored `hook_leader_at_generation`, written
    raw by `enrich_markets`. Completing any of them IN PLACE therefore makes
    the lookup miss on exactly the rows the repair fires on: `leader_opening`
    falls to `None`, which is the DROP branch of both the effectively-resolved
    and the soft-settled-binary gates, and the hook is judged stale so
    `base_score` moves. The card this ship exists to fix was the card that
    vanished.

    So the variables stay raw and the completion happens once, HERE, at the
    print step. The map is keyed on the raw name because that is what every
    producer of those three values hands back.

    Built from the ORM rows rather than from `outcomes_data` because the repair
    is id-anchored: the ticker lives on the outcome, not in the scoring dict.
    """
    display: dict[str, str] = {}
    for o in outcomes:
        raw = getattr(o, "name", None)
        if raw:
            display[raw] = _card_outcome_name(o) or raw
    return display


def _printed_outcome_name(
    raw_name: Optional[str],
    display_names: dict[str, str],
    market_name: str,
    top_outcomes_data: Optional[list[dict]] = None,
) -> Optional[str]:
    """The completed, humanized label for a name that is about to be PRINTED.

    Falsy in, falsy out — the callers' `if name else name` idiom, kept so a
    `None` leader still reaches the headline generators as `None`.
    When ``top_outcomes_data`` is supplied (#11941) and the printed board ties at
    the top across multiple nameable non-ladder outcomes, formats the tied leaders
    together via ``format_tied_leaders``.
    """
    if not raw_name:
        return raw_name
    single = humanize_binary_outcome_name(
        display_names.get(raw_name, raw_name), market_name
    )
    if not top_outcomes_data or len(top_outcomes_data) < 2:
        return single
    top_pct = _printed_leader_percent(top_outcomes_data)
    runner_up_pct = _printed_runner_up_percent(top_outcomes_data)
    if top_pct is None or runner_up_pct is None or top_pct != runner_up_pct:
        return single
    if _leader_is_ladder_rung(top_outcomes_data, market_name):
        return single
    tied_names = [
        str(o.get("name") or "").strip()
        for o in top_outcomes_data
        if o.get("rendered_percent") == top_pct and str(o.get("name") or "").strip()
    ]
    if len(tied_names) < 2:
        return single
    from app.utils.feed_reasons import (
        _negates_market_question,
        _weak_outcome_label,
        format_tied_leaders,
        is_opposing_binary_pair,
    )

    if len(tied_names) == 2 and is_opposing_binary_pair(tied_names):
        return single

    if any(
        n.lower() in {"yes", "no"}
        or _weak_outcome_label(n)
        or _negates_market_question(n, market_name)
        for n in tied_names
    ):
        return single
    return format_tied_leaders(tied_names) or single


def _is_even_two_way_board(
    outcomes_data: list[dict],
    printed_leader: Optional[int],
    printed_runner_up: Optional[int],
    field_is_a_race: Optional[bool],
) -> bool:
    """True when a 2-outcome exclusive board ties evenly on opposing generic labels (e.g. Down 50% / Up 50%) (#13645)."""
    if (
        len(outcomes_data) != 2
        or printed_leader is None
        or printed_runner_up is None
        or int(printed_leader) != int(printed_runner_up)
        or field_is_a_race is False
    ):
        return False
    from app.utils.feed_reasons import is_opposing_binary_pair

    names = [str(o.get("name") or "").strip() for o in outcomes_data]
    return is_opposing_binary_pair(names)


def _normalize_feed_probabilities(
    top_outcomes: list[dict], all_sorted_outcomes: list,
    question: str | None = None, *, mutually_exclusive: bool | None = None,
    field_complete: bool = True, market=None,
) -> list[dict]:
    """Normalize and allocate over the whole field, then project the preview."""
    from app.utils.outcome_display import normalize_display_probs

    full = _feed_display_rows(all_sorted_outcomes, market)
    normalize_display_probs(full, mutually_exclusive=mutually_exclusive,
                            field_complete=field_complete, question=question)
    book_backed = mutually_exclusive is True and any("kalshi_no_bid" in row for row in full)
    by_id = {o["id"]: o for o in full if o["id"] is not None}
    by_name = {o["name"]: o for o in full}
    scale = _feed_display_scale(all_sorted_outcomes, question,
                                mutually_exclusive=mutually_exclusive,
                                field_complete=field_complete, market=market)
    for o in top_outcomes:
        row = by_id.get(o.get("id")) or by_name.get(o.get("name"))
        if row is not None:
            # The feed's pre-existing unknown-semantics band (#8224) stays
            # here; detail/league/search require a known one-winner field.
            o["probability"] = (
                _scale_display_probability(row["probability"], scale)
                if mutually_exclusive is None
                else row["probability"]
            )
            if "rendered_percent" in row:
                o["rendered_percent"] = row["rendered_percent"]
            elif book_backed:
                # Round the supported field's unscaled rows before the card's
                # two-row preview can treat them as complementary sides.
                o["rendered_percent"] = rendered_percent(row["probability"])
        elif mutually_exclusive is None:
            o["probability"] = _scale_display_probability(o.get("probability"), scale)
    return top_outcomes


def _annotate_distribution_allocations(
    card: dict, outcomes: list, question: str | None, *,
    mutually_exclusive: bool | None, field_complete: bool, market=None,
) -> None:
    """Copy the full field's shared whole numbers after classification (#11995)."""
    rows = _normalize_feed_probabilities(
        [{"id": o.id, "name": o.name, "probability": o.current_probability} for o in outcomes],
        outcomes, question, mutually_exclusive=mutually_exclusive,
        field_complete=field_complete, market=market,
    )
    by_id = {row["id"]: row.get("rendered_percent") for row in rows}
    by_label = {_card_outcome_name(o): by_id.get(o.id) for o in outcomes}
    for row in card.get("distribution_outcomes") or []:
        percent = by_label.get(row.get("label"))
        if percent is not None:
            row["rendered_percent"] = percent


# ── THE CARD RULE REACHES DISCOVER (#2088 criterion 3) ──────────────────────────
#
# #2060 gave a two-outcome card ONE rounding (normalize the complement pair, round the
# headline once, derive the other side) and #2088 gave the pair that legitimately does
# not total 100 a sentence saying so. Both shipped on the LABELING surfaces only.
# Discover — the surface an actual reader lands on — never received either: until this
# function there was no `rendered_percent` anywhere in this file, and `FeedCard.tsx`
# printed `Math.round(outcome.probability * 100)` per outcome, independently, exactly
# the arithmetic #2060 exists to replace.
#
# `_feed_display_scale` is NOT that rule and does not stand in for it. Its band is
# ONE-SIDED: it divides down when a field sums above ~1.01 and does nothing at all
# below 1.00. So a pair summing to 0.97 reaches the reader as `57 / 40` with no
# explanation, and a pair summing to exactly 1.00 on the half-cent grid reaches them
# as `85 / 16`. The two compose correctly and that is why this runs AFTER the scale:
# the scale decides the BASIS, this decides what is PRINTED on that basis.
#
# ** MEASURED ON THE DEPLOYED FEED 2026-08-29 ** (`GET /api/feed?limit=100`, 64 futures
# cards carrying printed outcomes): **2 cards print 101 today** — `Which party will win
# the U.S. House?` (0.845/0.155 -> 85 + 16) and `Will Neuralink's valuation hit (HIGH)
# $47.5B` (0.725/0.275 -> 73 + 28) — and **2 print an unexplained non-100** — `Which of
# these parties will win a Riksdag seat?` (29 + 22) and `Texas State House winner?`
# (25 + 16). Four of 64, 6.3%: two get their numbers corrected, two get a sentence.
#
# ** THE PERCENT IS WRITTEN PER OUTCOME, NOT AS A CARD-LEVEL LIST, AND THAT IS
# LOAD-BEARING. ** `FeedCard.tsx` re-orders this list through `leaderFirstSlice` before
# printing it, so a positional array served beside the outcomes would be silently
# mis-paired on exactly the cards where the stored rank disagrees with the probability
# order (UX-P005 class (a): ~23% of feed-surfaced markets). Annotating the dict travels
# with the row through any re-ordering the client does.


def _apply_card_percents(top_outcomes_data: list[dict]) -> str | None:
    """Write `rendered_percent` onto each PRINTED outcome; return the card's sum reason.

    Taken over the already-sliced, already-scaled `top_outcomes_data`, which IS the
    printed card: both call sites build it from `[:3]` and then hand it through
    `_normalize_feed_probabilities`, so the probabilities here are the display basis
    and the arity here is the arity a reader sees. Deriving the rule from anything
    wider (the market's full outcome list) would answer for a card nobody is shown.

    The returned reason is `card_sum_reason`'s, scope note included: **`None` for any
    arity other than two**, meaning "this card makes no claim about a total" and never
    "checked and fine". A card printing two outcomes always has exactly two — the slice
    is `[:3]`, so arity two implies the field itself is two — which is why the reason
    can never land on a card that also says "+20 more" (`remaining_outcome_count` was 0
    on all four affected cards in the measurement above, and is 0 by construction).
    """
    probabilities = [o.get("probability") for o in top_outcomes_data]
    for outcome, percent in zip(top_outcomes_data, rendered_card_percents(probabilities)):
        if "rendered_percent" not in outcome:
            outcome["rendered_percent"] = percent
    return card_sum_reason(probabilities)


def _printed_leader_percent(top_outcomes_data: list[dict]) -> int | None:
    """The percent the card's TOP ROW prints (#4146).

    The sentence beside a card has to state the number the card states. It is
    read off the row here rather than recomputed from the probability, because
    recomputing it is what the defect was: `feed_reasons` rounded the raw value
    with the built-in and disagreed with this row on every .5 boundary.
    """
    if not top_outcomes_data:
        return None
    percent = top_outcomes_data[0].get("rendered_percent")
    return None if percent is None else int(percent)


def _printed_runner_up_percent(top_outcomes_data: list[dict]) -> int | None:
    """The highest percent the card prints BENEATH its top row (#6187).

    The operand `lead_is_printable` compares the leader against, so that a
    caption only says "leads" when the printed board can show a lead.

    ** MAX OVER THE OTHERS, NOT `[1]`. ** Index 1 is the second-highest
    probability (all three builders append from one descending `sorted_outcomes`
    — see `_leader_outcome_is_team`), and half-up rounding is monotonic, so on
    today's data the two are the same number. Taking the max anyway costs one
    pass and removes the dependency entirely: a card is mis-captioned if ANY
    printed row matches the leader, whichever slot it lands in, and this then
    stays correct if `rendered_card_percents` ever renders a card's rows on a
    shared basis rather than one at a time.

    `None` when there is nothing beneath the leader or nothing beneath it is
    priced — a one-row card has no runner-up to tie with, and `lead_is_printable`
    reads `None` as "keep today's copy".
    """
    others = [
        outcome.get("rendered_percent") for outcome in (top_outcomes_data or [])[1:]
    ]
    priced = [int(percent) for percent in others if percent is not None]
    return max(priced) if priced else None


def _card_field_is_a_race(market, top_outcomes_data: list[dict]) -> bool:
    """May this card's copy speak of its rows as rivals for one slot? (#7844)

    The route half of `feed_reasons.field_is_a_race`: it supplies the venue's own
    exclusivity flag and the percents THE CARD PRINTS, read off the same
    `rendered_percent` annotations `_printed_leader_percent` and
    `_printed_runner_up_percent` read, so all three sentences and the board they
    describe are decided on one basis. Taken over `top_outcomes_data`, which is
    the already-sliced, already-scaled printed card (see `_apply_card_percents`),
    because the claim the copy makes is about the rows a reader can see and add
    up — the market's full outcome list would answer for a card nobody is shown.

    `market.mutually_exclusive` is the same column #7808 half two put on the
    snapshot wire for `field_is_mutually_exclusive`, which is why this ship stacks
    on that one: before schema v7 the attribute is simply absent here. The column
    is NOT NULL with a default of True, so a False is an affirmative statement by
    the venue — but an ABSENT or NULL value resolves to True rather than passing
    through as a falsy unknown, because `field_is_a_race` fails to today's copy
    and a bare `bool(None)` would smuggle a refusal in under the name of a venue
    declaration.
    """
    flag = getattr(market, "mutually_exclusive", None)
    return field_is_a_race(
        field_is_mutually_exclusive=True if flag is None else bool(flag),
        rendered_percents=[
            outcome.get("rendered_percent") for outcome in (top_outcomes_data or [])
        ],
    )


def _printed_affirmative_percent(
    top_outcomes_data: list[dict],
    raw_names: list[str],
) -> int | None:
    """The percent the card prints for the AFFIRMATIVE side of a yes/no card.

    Not simply the leader's: #2060's pair rule rounds the leader once and derives
    the other side as `100 - leader`, so when the No side leads, the Yes row's
    printed percent is a DERIVED number that no rounding of the raw affirmative
    probability reproduces. `binary_affirmative_probability` reads the raw names
    (before `humanize_outcome_names_for_feed` rewrites "Yes" into a restatement
    of the question), so this takes the same pre-humanization names to find the
    same row.
    """
    if not top_outcomes_data:
        return None
    if len(top_outcomes_data) == 1:
        return _printed_leader_percent(top_outcomes_data)
    for index, name in enumerate(raw_names[: len(top_outcomes_data)]):
        if (name or "").strip().lower() == "yes":
            percent = top_outcomes_data[index].get("rendered_percent")
            return None if percent is None else int(percent)
    return None


def _leader_outcome_is_team(outcomes_data: list[dict]) -> bool:
    """#4700: is the card's LEADER a linked team, rather than a person?

    `outcomes_data[0]` IS the leader everywhere this is called: all three
    builders append from the same `sorted_outcomes` sequence the leader is taken
    from (`leader = sorted_outcomes[0]`), in order.

    Answers on `FuturesOutcome.team_id` and never on the string, because the
    orthographic rule is wrong in both directions on lines we serve today —
    `Layne Riggs` is a person and `Miami Heat` is a team. Unknown reads False,
    so the copy is unchanged unless team-ness is proven.
    """
    return bool(outcomes_data) and outcomes_data[0].get("team_id") is not None


def _leader_outcome_team_name(outcomes_data: list[dict]) -> str | None:
    """#6550: the FULL stored name of the team the card's leader is linked to.

    Same contract as `_leader_outcome_is_team` directly above — `outcomes_data[0]`
    IS the leader, and unknown reads `None`, which `leader_agreement_verb` takes
    as "keep #4700's wording". The value is `teams.name`, resolved by
    `_team_names_by_id` from the `team_id` this row already carries; it is NOT
    `teams.location`, which authority/383 measured polluted (`North Texas` ->
    `Chelsea`).
    """
    return outcomes_data[0].get("team_name") if outcomes_data else None


async def _team_names_by_id(db: AsyncSession, outcomes: list[Any]) -> dict[int, str]:
    """`{team_id: teams.name}` for the teams a candidate pool's outcomes name (#6550).

    ONE indexed primary-key SELECT per scoring pass, over the `team_id`s already
    loaded on the rows in hand — 832 distinct teams across EVERY futures outcome
    on production, so a 120-market pool asks for a few hundred keys at most.

    Deliberately NOT carried on `FuturesOutcome.team` and NOT added to the
    snapshot wire. The relationship would lazy-load and raise `MissingGreenlet`
    inside the per-item serializer, emptying the whole futures pool (gotcha #42),
    and a rebuilt `FuturesOutcomeSnapshot` has no relationships at all; carrying
    the name as a per-outcome derived column would put one more string per leg
    into a size-capped shared artifact that is already at 62% of its node budget,
    to answer a question about ONE leg per card. This map is plain data, holds no
    ORM rows, and is rebuilt per request, so it can be read from the cached
    snapshot path and the direct ORM path alike.

    An unresolved id is simply absent: the caller reads `None` and keeps today's
    copy, so a team row that vanishes between the two SELECTs cannot change a
    verb.
    """
    team_ids = {
        team_id
        for outcome in outcomes
        if (team_id := outcome.__dict__.get("team_id")) is not None
    }
    if not team_ids:
        return {}
    result = await db.execute(select(Team.id, Team.name).where(Team.id.in_(team_ids)))
    return {team_id: name for team_id, name in result.all() if name}


def _leader_is_ladder_rung(
    outcomes_data: list[dict], question: str | None = None,
) -> bool:
    """#4640: is the card's LEADER a rung of ONE cumulative ladder?

    Same contract as `_leader_outcome_is_team` above — `outcomes_data[0]` IS the
    leader, and unknown reads False so the copy is unchanged unless nestedness is
    proven.

    Answers on the SET, never on the leader's spelling. "Above 116" and "29,900
    to 29,999.99" are both numeric labels, but the first is a rung of a nested
    family (each rung contains the next, so the loosest is dearest by arithmetic
    and there is no contest to lead) and the second is a mutually exclusive band
    (where a favorite is a real thing and a lead change is real news). Only the
    outcome list can tell them apart, which is what `cumulative_outcome_ladder`
    reads — at least two legs, every leg a cumulative threshold, all pointing the
    same way, no duplicate rung.

    `dates=True` (#7650) because a DATE rung nests exactly as hard: "Before Oct 1"
    is contained in "Before Jan 1", so the loosest deadline is dearest by the same
    arithmetic and leads for the same non-reason. Passed here and at
    `_outcomes_are_cumulative_ladder` together — the two must answer one field the
    same way or the card calls it a ladder for its copy and a distribution for its
    numbers, which `test_both_ladder_predicates_answer_the_same_field_the_same_way`
    pins.

    `question` (#7674) likewise, and it is the same pairing argument one shape
    further on: a strike ladder whose comparator lives in the question must be a
    ladder for the copy AND for the divisor, or the card declines to name a
    favorite on a field it is still dividing.
    """
    return cumulative_outcome_ladder(
        outcomes_data, name_key="name", dates=True, question=question
    ) is not None


def _dated_awards_movement_24h(
    market: Any,
    outcome_id: Any,
    current_probability: float | None,
    stored_change: float | None,
    *,
    now: datetime,
) -> float | None:
    """Dated 24h movement fraction for the #13100 awards gravity gate (ranking, not display copy)."""
    return dated_movement_points(
        market,
        outcome_id,
        current_probability,
        stored_change,
        now=now,
    )


def _top_outcomes_for_trace(
    market: FuturesMarket,
    team_names: dict[int, str] | None = None,
    *,
    now: datetime | None = None,
) -> tuple[list[dict], str | None, float | None]:
    # Q480: one condition, one outcome. The TRACE must agree with the card it
    # explains — a debug view that still shows the dropped leg would send the next
    # reader hunting a row the feed no longer serves.
    sorted_outcomes = sorted(
        drop_duplicate_legs(market.outcomes, lambda o: o.external_id),
        key=lambda o: (
            float(o.current_probability) if o.current_probability is not None else 0
        ),
        reverse=True,
    )
    outcomes_data = []
    for outcome in sorted_outcomes[:10]:
        prob = (
            float(outcome.current_probability)
            if outcome.current_probability is not None
            else None
        )
        change = (
            float(outcome.probability_change_24h)
            if outcome.probability_change_24h is not None
            else None
        )
        row = {
            # #4079: the key the dated-movement bank is stored under. This
            # dict is the SCORING row and never reaches the wire (the card's
            # rows are `top_outcomes_data`), so the id costs nothing a
            # reader pays for.
            #
            # `getattr` with a default, like `team_id` below and for the
            # same rule — a reduced fixture that does not carry the
            # attribute must mean UNKNOWN, not raise
            # (`test_an_outcome_object_without_the_attribute_is_unknown_not_a_crash`).
            # It cannot lazy-load: `id` is the primary key and is the first
            # entry in `OUTCOME_COLUMNS`, so it is always loaded and gotcha
            # #42 has nothing to fire on. Unknown degrades to no bank cell,
            # i.e. no dated sentence — the same honest-unavailable path as
            # every other refusal.
            "id": getattr(outcome, "id", None),
            "name": outcome.name,
            # #4700: the leader's subject-verb agreement is decided on THIS,
            # not on the spelling of the name. See `_leader_outcome_is_team`.
            "team_id": getattr(outcome, "team_id", None),
            # #6550: and on whether the printed name reaches the nickname.
            # See `_leader_outcome_team_name`.
            "team_name": (team_names or {}).get(getattr(outcome, "team_id", None)),
            "probability": prob,
            "probability_change_24h": change,
            "rank": outcome.rank,
            "rank_change_24h": outcome.rank_change_24h,
            # #8784 — see `rank_claim_is_evidence`.
            "prior_priced": outcome.probability_change_24h is not None,
            "opening_probability": (
                float(outcome.opening_probability)
                if outcome.opening_probability is not None
                else None
            ),
        }
        if now is not None:
            row["dated_movement_24h"] = _dated_awards_movement_24h(
                market,
                getattr(outcome, "id", None),
                prob,
                change,
                now=now,
            )
        outcomes_data.append(row)

    leader_name = None
    leader_prob = None
    if sorted_outcomes:
        leader = sorted_outcomes[0]
        leader_name = leader.name
        leader_prob = (
            float(leader.current_probability)
            if leader.current_probability is not None
            else None
        )
    return outcomes_data, leader_name, leader_prob


def _biggest_move_from_opening(
    outcomes_data: list[dict],
    market: Any = None,
    comparisons=None,
) -> tuple[str | None, float | None, datetime | None]:
    """The lifetime move a card may talk about, WITH the day it is measured from.

    D1 clause a (#4066). Three serving paths computed the first two of these
    inline, in three identical loops. The THIRD value is the one that decides
    whether the sentence may be written at all — a move "from opening" whose
    opening has no date is not a fact about this morning — so it is returned
    from the same place rather than bolted onto three loops that can drift.

    🟢 #4758 — THE DATE NOW EXISTS, AND IT COMES OFF THE MARKET, NOT THE OUTCOME.
    This function used to read `outcome["opening_captured_at"]`, a key the
    projection deliberately never carried (+12% of a size-capped shared
    artifact for one timestamp per outcome), so `opened_at` was unconditionally
    `None`, every branch gated on it was unreachable, and a market whose only
    signal was a lifetime move rendered with NO caption at all — four of the
    fourteen bundle rows page one served on 2026-09-11. `opening_baseline_stamp`
    reads the market-level fold instead: one datetime per market, published only
    when the market's outcomes agree on one, `None` otherwise. Reading the
    outcome key here again would be an unprojected lazy load inside the
    per-item serializer, i.e. MissingGreenlet and a futures pool of zero
    (CERT-622, gotcha #42), which is what
    `tests/test_feed_outcome_projection_cert622.py` caught on the first draft.

    🔴 A YES/NO QUESTION'S LIFETIME MOVE IS THE AFFIRMATIVE'S, NOT THE BIGGEST.
    `compose_binary_card_copy` states the move against the AFFIRMATIVE's own
    probability ("Up 84 points since Jul 6 — now 7% chance") and is given a
    magnitude with no side attached, so handing it the biggest mover inverts the
    sentence on every binary whose `No` row is the one that travelled. Measured
    on production 2026-09-11: `Putin out as President of Russia by December 31,
    2026?` opened `Yes` at 90.5% and trades at 6.5%, and `No` — the row sorted
    first, therefore the biggest-mover pick — is +84.0. The dated branch was
    unreachable, so this has never been served; making it reachable without
    resolving the side would have shipped "Up 84.0 points … now 7% chance",
    which is exactly backwards. So for a yes/no shape the affirmative's own move
    is the answer, by construction and not by tie-break.
    (`top_mover_change` reaches the same composer with the same blindness on the
    "today" branch, which IS live — filed separately, not repaired here.)

    🔴 #8612 — AN OPENING THAT WAS NEVER A PRICE IS NO BASELINE. "Kanye West
    performs in Russia by October 31: 8% chance, down 86.3 points since Aug 19"
    measured from a 0.94 stored off a 16c/96c book. `update_max_movement`
    lists such legs in `unpriced_opening_ids`, and a listed leg has no lifetime
    move here, so the copy falls through to what it says about a leg with no
    opening. The surprise score (`compute_futures_highlight`'s
    `refused_opening_ids`) and the settled filters (`_leader_opening`) refuse
    the same legs, so a card is neither told nor ranked on that move.
    `opening_probability` itself is untouched: it is calibration's fallback.

    On a board that refusal can hand the sentence to a smaller mover while the
    `*_surprise` reason that licenses it was raised by the refused leg. So once
    anything is refused, the next leg must itself clear the moderate surprise
    rung — the guarantee the biggest mover used to give by being the biggest.
    """
    if comparisons is not None:
        outcomes_data = [
            {
                **row,
                **comparisons.get(
                    row.get("id"),
                    {
                        "probability": None,
                        "opening_probability": None,
                    },
                ),
            }
            for row in outcomes_data
        ]
    opened_at: datetime | None = opening_baseline_stamp(market) if market else None
    refused = unpriced_opening_ids(market) if market is not None else frozenset()

    affirmative = binary_affirmative_outcome(outcomes_data)
    if affirmative is not None:
        opening = affirmative.get("opening_probability")
        current = affirmative.get("probability")
        if opening is None or current is None or affirmative.get("id") in refused:
            return affirmative.get("name"), None, opened_at
        return affirmative.get("name"), current - opening, opened_at

    name: str | None = None
    change: float | None = None
    for outcome in outcomes_data:
        opening = outcome.get("opening_probability")
        current = outcome.get("probability")
        if opening is None or current is None or outcome.get("id") in refused:
            continue
        move = current - opening
        if refused and abs(move) < MODERATE_SURPRISE_THRESHOLD:
            continue
        if change is None or abs(move) > abs(change):
            name = outcome.get("name")
            change = move
    return name, change, opened_at


def _dated_movement_change(
    market: Any,
    outcomes_data: list[dict],
    top_mover_name: str | None,
    now: datetime | None = None,
    comparisons=None,
) -> float | None:
    """The move a card may state as TODAY'S, or None (#4079).

    Three serving paths computed this inline, in three identical loops, and all
    three computed the wrong thing: they handed the copy layer
    `probability_change_24h`, which is `new - previous` at write time for a
    previous write of unknown age, and the copy layer spent it on the word
    "today". Measured over every row that made that claim on production
    2026-09-19: **927 of 2,445 (38%) were supported by a dated comparison.** Of
    the rest, 797 had the right sign and a materially wrong amount — 260 of them
    naming a move the day did not make at all — and 513 had no dated basis of
    any kind.

    ═══ WHAT THIS RETURNS IS A SUBTRACTION, NOT A LOOKUP ═══

    The sweep banks ONE observed price per in-scope outcome with the instant it
    was observed (`dated_movement_basis`, statement A8), and this subtracts it
    from the price the card is already holding. That is what makes the answer
    survive a WRITE BETWEEN SWEEPS: a poll landing thirty seconds after the bank
    changes `probability` and therefore changes this result — to the new,
    correct dated move — where a banked *change* would have gone stale and a
    per-write delta simply is stale. The ten-minute gap between sweeps is not a
    window of wrong numbers here; it is a window of numbers recomputed against a
    slightly older basis, which is the honest thing a dated claim can be.

    🔴 THE SUBTRACTION ITSELF IS `dated_movement_points`, SHARED. This function
    is that calculation plus two things only a SENTENCE needs: the subject the
    highlight picked, and the card floor. The badge drawn beside the sentence
    and the detail ladder's own number now come out of the same helper on the
    same basis (#4079 numeric half), so a card can no longer say one thing in
    prose and print another in a chip — which is exactly what it did while this
    was the only dated reader on the page.

    ═══ IT NARROWS WHAT MAY BE SAID, NEVER WHAT IS SHOWN ═══

    🔴 The SELECTION is untouched and that is deliberate. `top_mover_name` is
    still `compute_futures_highlight`'s pick off `probability_change_24h`, the
    reasons it raised are still in `highlight_result.reasons`, and the market's
    score and rank are exactly what they were. This function only decides
    whether the card may put a NUMBER next to the word "today", and what that
    number is. Letting the bank promote an outcome the highlight did not pick —
    the `US bank failure` specimen, a real -9.0 point dated move whose per-write
    delta is NULL and whose card is silent — would be a new ranking policy, and
    is not done here.

    ═══ EVERY REFUSAL IS THE SAME REFUSAL ═══

    `None` for: no mover, no bank, an unparseable cell, a basis outside the
    window, or a dated move below the card floor. Every caller of
    `top_mover_change` already treats `None` as "no movement sentence" —
    `compose_binary_card_copy`, `generate_futures_headline` and
    `generate_futures_reason` each gate on `is not None` — so the honest-
    unavailable path is the one that already ships, and a card that cannot date
    its move loses a word rather than gaining a wrong one.

    The upper age bound is what makes a STOPPED SWEEP fail closed: a bank nobody
    refreshes only gets older, so it ages out of the window by itself and the
    captions go quiet without anything having to detect the outage.
    """
    if not top_mover_name:
        return None

    # The per-write delta is still the gate on whether there is a mover at all
    # — truthiness, not `is not None`, exactly as the three loops this replaces
    # did, so a stored 0.0 stays a non-mover.
    row = None
    for outcome in outcomes_data:
        if outcome.get("name") == top_mover_name and outcome.get(
            "probability_change_24h"
        ):
            row = outcome
            break
    if row is None:
        return None

    move = (
        comparisons.get(row.get("id"), {}).get("probability_change_24h")
        if comparisons is not None
        else dated_movement_points(
            market,
            row.get("id"),
            row.get("probability"),
            row.get("probability_change_24h"),
            now=now,
        )
    )
    if move is None:
        return None
    # The card floor decides whether a movement chip is drawn at all, so a dated
    # move below it is not a smaller claim — it is no claim. This is the arm
    # that silences the `Phantom Blade Zero` specimen, whose stored delta says
    # 2.5 points and whose day moved 1.35.
    if abs(move) < MODERATE_MOVEMENT_THRESHOLD:
        return None
    return move


# #6219 — THE CARD DRAWS FOUR ROWS AND COLLAPSES THE REST.
#
# `FuturesCard.tsx` renders `leaderFirstSlice(distributionRows, 4)` and folds
# everything below it into "Field and remaining outcomes +N". A movement
# sentence whose subject falls past that cut names something the reader cannot
# find anywhere on the card — measured live on 2026-09-14, three of twenty-one
# ladder cards, worst case `Korea KBO Champion` leading with SSG Landers, rank
# 10 of 10 at 1.4%.
#
# The twin is asserted, not trusted: `test_card_names_an_outcome_it_draws_6219`
# reads the `leaderFirstSlice(distributionRows, 4)` literal out of the TSX and
# fails if this constant and that one ever disagree. Two records of one
# capability must not be allowed to drift silently apart.
CARD_DRAWN_OUTCOME_ROWS = 4


def _outcome_is_drawn_on_card(name: str | None, outcomes_data: list[dict]) -> bool:
    """Can a reader follow a movement sentence about `name` to a row? (#6219)

    Sorted here rather than trusted from the caller because the client sorts
    too (`leaderFirstSlice`), so the row set is defined by probability order and
    not by the order a serving path happened to build its list in.
    """
    target = (name or "").strip().casefold()
    if not target:
        return False
    drawn = sorted(
        outcomes_data,
        key=lambda o: (
            o.get("probability") if o.get("probability") is not None else -1.0
        ),
        reverse=True,
    )[:CARD_DRAWN_OUTCOME_ROWS]
    return any((o.get("name") or "").strip().casefold() == target for o in drawn)


def _leader_opening(
    outcomes_data: list[dict], leader_name: str | None, market: Any
) -> float | None:
    """The leader's opening, or None when it has none a filter may trust.

    #8612: an opening listed in `unpriced_opening_ids` was captured on a book
    that could not price it, so the settled filters treat it exactly as a leg
    with no opening at all. They used to let a stuck leader survive because it
    "opened" below the threshold, on a number nobody ever traded at.
    """
    if not leader_name:
        return None
    refused = unpriced_opening_ids(market) if market is not None else frozenset()
    for outcome in outcomes_data:
        if outcome["name"] == leader_name:
            if outcome.get("id") in refused:
                return None
            return outcome.get("opening_probability")
    return None


def _market_runtime_filter_trace(
    market: FuturesMarket,
    outcomes_data: list[dict],
    leader_name: str | None,
    leader_prob: float | None,
    now: datetime,
    sport_category: str | None = None,
    *,
    newest_outcome_at: datetime | None,
    stale_no_movement_days: float = 2,
    no_resolution_stale_days: float = 5,
    strict_no_movement_days: float | None = None,
    strict_no_resolution_stale_days: float | None = None,
    allow_extreme_odds: bool = False,
) -> dict:
    """Decide whether a market may surface, and say why not when it may not.

    LAT-P105 (#1459): the two ``*_days`` knobs are the ONLY inputs the #1090
    broaden pass varies, and they reach exactly one decision — ``eligible``.
    Passing ``strict_*`` in addition asks for a SECOND verdict from the same
    already-computed intermediates: ``eligible_strict``, the answer the tighter
    thresholds would have given. That is what lets one scoring loop produce both
    the primary and the broadened pool instead of the loop running twice.

    Only the four staleness blockers move with the thresholds, so only those are
    re-derived. Everything else is threshold-independent and is shared verbatim
    between the two verdicts — which is the reason the second verdict costs three
    comparisons rather than a second pass over the outcomes.
    """
    blockers: list[str] = []
    # Blockers the STRICT thresholds would add on top of the ones computed below.
    # Empty (and unread) unless a caller asked for the second verdict.
    strict_only_blockers: list[str] = []

    # Past resolution date — market should have resolved already
    resolution_date = _utc(getattr(market, "resolution_date", None))
    if resolution_date and resolution_date < now:
        blockers.append("past_resolution_date")
    title_stale_blocker = _market_title_implied_stale_blocker(
        getattr(market, "name", None),
        sport_category,
        now,
    )
    if title_stale_blocker:
        blockers.append(title_stale_blocker)

    probs_available = [
        o["probability"] for o in outcomes_data if o["probability"] is not None
    ]
    prices_stopped = _prices_have_stopped(newest_outcome_at, now)
    # Q8 (#9878 / #11040): a genuinely open cumulative deadline-family question at
    # 97%+ remains eligible locally while it carries a qualifying recent dated move
    # on its bound Yes outcome inside the 12h–24h dated-basis window. Expires
    # automatically with its supporting evidence and never overrides settlement,
    # currentness, unknown identity, or invalid evidence.
    deadline_near_certain_mover = qualifies_for_deadline_near_certain_exception(
        name=getattr(market, "name", None),
        source=getattr(market, "source", None),
        external_id=getattr(market, "external_id", None),
        group_id=getattr(market, "group_id", None),
        status=getattr(market, "status", None),
        resolution_date=resolution_date,
        description=market.__dict__.get("description"),
        market_metadata=getattr(market, "market_metadata", None),
        outcomes=getattr(market, "outcomes", None),
        prices_stopped=prices_stopped,
        now=now,
    )
    all_settled = len(probs_available) >= 2 and all(
        p < 0.05 or p > 0.95 for p in probs_available
    )
    if all_settled and not deadline_near_certain_mover and not allow_extreme_odds:
        blockers.append("all_outcomes_settled")
    if (
        leader_prob is not None
        and leader_prob >= 0.97
        and not deadline_near_certain_mover
        and not allow_extreme_odds
    ):
        blockers.append("locked_market")
    if (
        leader_prob is not None
        and leader_prob <= 0.03
        and len(probs_available) <= 2
        and not allow_extreme_odds
    ):
        blockers.append("near_zero_binary")
    # Dead market: all outcomes at zero probability
    if probs_available and all(p < 0.001 for p in probs_available):
        blockers.append("all_outcomes_zero")
    # UX-P251: the prices themselves have stopped. Deliberately NOT folded into
    # the `market.updated_at` staleness below — that column is an `onupdate`
    # touch-stamp on the PARENT row and answers a different question at a
    # different scale. `prices_have_stopped` carries the tier census that proves
    # sharing one constant would have deleted the whole season-futures shelf.
    if prices_stopped:
        blockers.append("prices_stopped")

    leader_opening = _leader_opening(outcomes_data, leader_name, market)

    has_any_movement = any(
        outcome["probability_change_24h"] is not None
        and abs(outcome["probability_change_24h"]) > 0.001
        for outcome in outcomes_data
    )
    max_recent_movement = max(
        (
            abs(o["probability_change_24h"])
            for o in outcomes_data
            if o["probability_change_24h"] is not None
        ),
        default=0.0,
    )

    days_stale = None
    movement_evidence_status = "missing" if not has_any_movement else "unknown"
    updated_at = _utc(market.updated_at)
    if updated_at:
        days_stale = (now - updated_at).total_seconds() / 86400
        if has_any_movement:
            if days_stale > stale_no_movement_days:
                movement_evidence_status = "stale"
                blockers.append("stale_movement_evidence")
            else:
                movement_evidence_status = "fresh"
        if days_stale > stale_no_movement_days and not has_any_movement:
            blockers.append("stale_no_movement")
        if resolution_date is None and days_stale > no_resolution_stale_days:
            if has_any_movement:
                blockers.append("stale_no_resolution_stale_movement")
            else:
                blockers.append("stale_no_resolution_no_movement")
        # LAT-P105: the same four rules at the STRICT thresholds. Deliberately
        # re-evaluated rather than derived by subtraction — a subtraction would be
        # correct only while the relaxed thresholds are provably the looser pair,
        # and the whole point of a second verdict is that it must stay right if
        # that ever stops being true.
        if strict_no_movement_days is not None:
            _strict_nores = (
                no_resolution_stale_days
                if strict_no_resolution_stale_days is None
                else strict_no_resolution_stale_days
            )
            if has_any_movement and days_stale > strict_no_movement_days:
                strict_only_blockers.append("stale_movement_evidence")
            if days_stale > strict_no_movement_days and not has_any_movement:
                strict_only_blockers.append("stale_no_movement")
            if resolution_date is None and days_stale > _strict_nores:
                strict_only_blockers.append(
                    "stale_no_resolution_stale_movement"
                    if has_any_movement
                    else "stale_no_resolution_no_movement"
                )

    resolved_threshold, opening_threshold = _effective_resolution_thresholds(
        sport_category
    )
    is_effectively_resolved = (
        leader_prob is not None and leader_prob >= resolved_threshold
    )
    is_sports_category = _is_sports_market_category(sport_category)
    sports_effectively_settled = (
        is_sports_category
        and is_effectively_resolved
        and leader_opening is not None
        and leader_opening < opening_threshold
        and any(o["probability_change_24h"] is not None for o in outcomes_data)
        and max_recent_movement < 0.01
    )
    if sports_effectively_settled:
        blockers.append("sports_effectively_settled")
    elif (
        is_effectively_resolved
        and (leader_opening is None or leader_opening >= opening_threshold)
        and not deadline_near_certain_mover
        and not allow_extreme_odds
    ):
        blockers.append("effectively_resolved")

    # Soft-settled binary market: leader >=60% with negligible movement.
    # Catches elimination/advancement markets stuck below the 90% threshold.
    # Only applied to sports categories where elimination makes a market
    # de facto resolved even when the exchange hasn't formally settled it.
    soft_settled = False
    if (
        is_sports_category
        and not sports_effectively_settled
        and leader_prob is not None
        and leader_prob >= 0.60
        and len(probs_available) == 2
    ):
        if max_recent_movement < 0.02:
            if leader_opening is None or leader_opening >= 0.50:
                soft_settled = True
                blockers.append("soft_settled_binary")

    commence_time = _utc(market.commence_time)
    golf_started_too_long_ago = (
        (sport_category or "").lower() == "golf"
        and commence_time is not None
        and commence_time < now - timedelta(days=6)
    )
    if golf_started_too_long_ago:
        blockers.append("stale_golf_tournament")

    return {
        "eligible": not blockers,
        # LAT-P105: absent unless the caller asked for it, so no existing reader
        # of this dict can start depending on it by accident. When present it is
        # the verdict the STRICT thresholds give, and it implies `eligible`.
        **(
            {"eligible_strict": not blockers and not strict_only_blockers}
            if strict_no_movement_days is not None
            else {}
        ),
        "blockers": blockers,
        "checks": {
            "all_outcomes_settled": all_settled,
            "leader_probability": leader_prob,
            "leader_opening_probability": leader_opening,
            "effective_resolution_threshold": resolved_threshold,
            "effective_resolution_opening_threshold": opening_threshold,
            "sports_effectively_settled": sports_effectively_settled,
            "has_any_movement": has_any_movement,
            "movement_evidence_status": movement_evidence_status,
            "movement_evidence_updated_at": (
                updated_at.isoformat() if updated_at else None
            ),
            "max_recent_movement": round(max_recent_movement, 4),
            "soft_settled_binary": soft_settled,
            "locked_market": bool(leader_prob is not None and leader_prob >= 0.97),
            "deadline_family_near_certain_mover_exception": deadline_near_certain_mover,
            "deadline_family_q8_saved": bool(
                deadline_near_certain_mover
                and (
                    all_settled
                    or (leader_prob is not None and leader_prob >= 0.97)
                    or (
                        not sports_effectively_settled
                        and is_effectively_resolved
                        and (leader_opening is None or leader_opening >= opening_threshold)
                    )
                )
            ),
            "near_zero_binary": bool(
                leader_prob is not None
                and leader_prob <= 0.03
                and len(probs_available) <= 2
            ),
            "all_outcomes_zero": bool(
                probs_available and all(p < 0.001 for p in probs_available)
            ),
            "would_be_title_implied_stale": bool(title_stale_blocker),
            "title_implied_stale_reason": title_stale_blocker,
            "days_stale": round(days_stale, 2) if days_stale is not None else None,
            "commence_time": commence_time.isoformat() if commence_time else None,
            "commence_time_staleness_applied": golf_started_too_long_ago,
        },
    }


def build_effective_settlement_followup_item(
    market: FuturesMarket,
    now: datetime,
) -> dict | None:
    """Return admin follow-up data for sports futures hidden as effectively settled."""
    outcomes_data, leader_name, leader_prob = _top_outcomes_for_trace(market)
    runtime_filters = _market_runtime_filter_trace(
        market,
        outcomes_data,
        leader_name,
        leader_prob,
        now,
        sport_category=market.llm_sport_category,
        newest_outcome_at=_price_poll_stamp(market),
    )
    if "sports_effectively_settled" not in runtime_filters["blockers"]:
        return None

    checks = runtime_filters.get("checks") or {}
    leader_opening = checks.get("leader_opening_probability")
    updated_at = _utc(market.updated_at)
    resolution_date = _utc(market.resolution_date)
    commence_time = _utc(market.commence_time)
    days_since_update = (
        round((now - updated_at).total_seconds() / 86400, 2) if updated_at else None
    )
    if days_since_update is None:
        age_bucket = "unknown"
    elif days_since_update <= 2:
        age_bucket = "recent_source_update"
    elif days_since_update <= 14:
        age_bucket = "aging_source_update"
    else:
        age_bucket = "old_source_update"

    source = (market.source or "").lower()
    if source == "kalshi":
        suggested_action = (
            "Run or inspect Kalshi settlement/API winner backfill for this market."
        )
    elif source == "polymarket":
        suggested_action = (
            "Run or inspect Polymarket settlement lookup/backfill for this market."
        )
    else:
        suggested_action = (
            "Inspect source settlement state and polling freshness for this market."
        )

    return {
        "market_id": market.id,
        "source": market.source,
        "name": market.name,
        "status": market.status,
        "category": market.category,
        "llm_sport_category": market.llm_sport_category,
        "event_id": market.event_id,
        "group_id": market.group_id,
        "canonical_market_key": market.canonical_market_key,
        "external_id": market.external_id,
        "leader_name": leader_name,
        "leader_probability": leader_prob,
        "leader_opening_probability": leader_opening,
        "max_recent_movement": checks.get("max_recent_movement"),
        "updated_at": updated_at.isoformat() if updated_at else None,
        "days_since_update": days_since_update,
        "age_bucket": age_bucket,
        "resolution_date": resolution_date.isoformat() if resolution_date else None,
        "commence_time": commence_time.isoformat() if commence_time else None,
        "blockers": runtime_filters["blockers"],
        "checks": checks,
        "top_outcomes": outcomes_data[:5],
        "suggested_action": suggested_action,
    }


async def _discover_candidate_pool_trace(
    db: AsyncSession,
    now: datetime,
    market_id: int,
) -> dict:
    """Admin trace: which candidate pool(s) surfaced ``market_id``, and where.

    Queue 286: this consumes the SAME ``_discover_candidate_pool_specs`` the
    production builder (``_compute_ordered_candidate_ids``) runs, so the trace can
    never drift from the real pools again. It previously kept a private copy of
    the specs and had silently gone stale (``sports`` 50 vs 80, ``nonsports_volume``
    180 vs 120, ``nonsports_movement`` 160 vs 100 and still ordering by the retired
    correlated ``max(abs(probability_change_24h))`` subquery instead of the
    denormalized ``max_movement_24h`` column, ``nonsports_enriched`` 160 vs 100,
    both editorial-recall/timely pools 120 vs 80) — i.e. it was answering "why is
    this market not a candidate?" against pools the feed no longer runs.
    """
    id_filters, pool_specs = _discover_candidate_pool_specs(now)

    pools = []
    candidate_ids: list[int] = []
    external_curator_ids = await _external_curator_recall_market_ids(
        db,
        id_filters,
        row_limit=_EXTERNAL_CURATOR_RECALL_POOL_LIMIT,
        market_limit=_EXTERNAL_CURATOR_RECALL_POOL_LIMIT,
        now=now,
    )
    candidate_ids.extend(external_curator_ids)
    pools.append(
        {
            "name": "external_curator_recall",
            "limit": _EXTERNAL_CURATOR_RECALL_POOL_LIMIT,
            "candidate_count": len(external_curator_ids),
            "included": market_id in external_curator_ids,
            "position": (
                external_curator_ids.index(market_id) + 1
                if market_id in external_curator_ids
                else None
            ),
        }
    )
    for name, query, limit in pool_specs:
        result = await db.execute(query)
        ids = list(result.scalars().all())
        candidate_ids.extend(ids)
        pools.append(
            {
                "name": name,
                "limit": limit,
                "candidate_count": len(ids),
                "included": market_id in ids,
                "position": ids.index(market_id) + 1 if market_id in ids else None,
            }
        )

    from app.utils.discover_fun_tags import (
        all_fun_market_ids,
        is_discover_fun_admission_enabled,
    )

    if is_discover_fun_admission_enabled():
        fun_ids = await _discover_fun_admission_market_ids(db, now)
        candidate_ids.extend(fun_ids)
        pools.append(
            {
                "name": "fun_admission",
                "limit": len(all_fun_market_ids()),
                "candidate_count": len(fun_ids),
                "included": market_id in fun_ids,
                "position": (
                    fun_ids.index(market_id) + 1 if market_id in fun_ids else None
                ),
            }
        )

    deduped: list[int] = []
    seen: set[int] = set()
    for candidate_id in candidate_ids:
        if candidate_id in seen:
            continue
        seen.add(candidate_id)
        deduped.append(candidate_id)

    return {
        "included": market_id in seen,
        "deduped_candidate_count": len(deduped),
        "candidate_position": (
            deduped.index(market_id) + 1 if market_id in seen else None
        ),
        "pools": pools,
    }


def _get_cached_interestingness(market_id: int) -> dict | None:
    """Read a single interestingness score from Redis for admin trace output."""
    try:
        from app.tasks.redis_state import get_redis_client

        r = get_redis_client()
        raw = r.get(f"interestingness:{market_id}")
        if raw is not None:
            return _json_module.loads(raw.decode() if isinstance(raw, bytes) else raw)
    except Exception:
        pass
    return None


def _score_market_trace(
    market: FuturesMarket,
    now: datetime,
    source_count: int,
    *,
    is_external_curator_recall: bool = False,
    team_names: dict[int, str] | None = None,
) -> dict:
    # #6550: the trace exists to reproduce the card, so it takes the same team
    # names the serializers resolve. Absent, the leader's verb is #4700's — a
    # debug view that disagreed with the card about a word would send the next
    # reader hunting the wrong rule.
    outcomes_data, leader_name, leader_prob = _top_outcomes_for_trace(
        market, team_names, now=now
    )
    runtime_filters = _market_runtime_filter_trace(
        market,
        outcomes_data,
        leader_name,
        leader_prob,
        now,
        sport_category=market.llm_sport_category,
        newest_outcome_at=_price_poll_stamp(market),
    )

    # #3513: printed vs interpreted — see `_score_sports_mode_futures`. The
    # trace exists to reproduce the card, so its copy is composed from the same
    # string the card prints; the raw stored `name` is served separately by
    # `build_discover_market_trace`.
    display_name = fill_market_display_name_blank(
        futures_reader_name(market),
        leader_name,
        outcome_count=len(outcomes_data),
    )
    # #6470 — read off the RAW name: `display_name` is that string with
    # this very word removed, so deriving it from the cleaned title would
    # ask the question after deleting the answer.
    deadline_preposition = elided_trailing_preposition(market.name)

    highlight_result = compute_futures_highlight(
        market_tier=market.market_tier,
        sport_category=market.llm_sport_category,
        resolution_date=market.resolution_date,
        outcomes=outcomes_data,
        source_count=source_count,
        now=now,
        market_name=market.name,
        volume_24h=market.volume_24h,
        curation_score_adj=market.__dict__.get("curation_score_adj", 0) or 0,
        refused_opening_ids=unpriced_opening_ids(market),
    )

    top_mover_name = highlight_result.top_mover_name
    # #4079 — the DATED move, not the per-write delta this loop used to lift off
    # the row. The trace composes its copy from the same string the card prints,
    # so it must ask the same question the card asks.
    top_mover_change = _dated_movement_change(
        market, outcomes_data, top_mover_name, now=now
    )

    (
        top_surprise_name,
        top_surprise_change,
        top_surprise_opened_at,
    ) = _biggest_move_from_opening(outcomes_data, market)

    # #6219 — decided on the RAW names, for the same reason the block below is:
    # the card's rows carry raw outcome names, so a humanized subject would stop
    # matching the very rows it is being checked against.
    top_surprise_is_printed = _outcome_is_drawn_on_card(top_surprise_name, outcomes_data)
    top_mover_is_printed = _outcome_is_drawn_on_card(top_mover_name, outcomes_data)

    # D1 clause b (#4066) — computed from the RAW outcome names, before any
    # humanization; a yes/no question has no field and takes no "leads" copy.
    affirmative_probability = binary_affirmative_probability(outcomes_data)

    headline = (
        generate_futures_headline(
            highlight_reasons=highlight_result.reasons,
            top_mover_name=top_mover_name,
            top_mover_change=top_mover_change,
            top_surprise_name=top_surprise_name,
            top_surprise_change=top_surprise_change,
            top_surprise_is_printed=top_surprise_is_printed,
            top_mover_is_printed=top_mover_is_printed,
            leader_name=leader_name,
            leader_is_team=_leader_outcome_is_team(outcomes_data),
            leader_team_name=_leader_outcome_team_name(outcomes_data),
            leader_is_ladder_rung=_leader_is_ladder_rung(outcomes_data, market.name),
            leader_deadline_preposition=deadline_preposition,
            leader_probability=leader_prob,
            source_count=source_count,
            market_name=display_name,
            affirmative_probability=affirmative_probability,
            top_surprise_opened_at=top_surprise_opened_at,
            now=now,
        )
        or highlight_result.primary_reason
    )
    context_summary = generate_futures_context_summary(
        headline=headline,
        highlight_reasons=highlight_result.reasons,
        market_name=display_name,
        leader_name=leader_name,
        leader_is_team=_leader_outcome_is_team(outcomes_data),
        leader_team_name=_leader_outcome_team_name(outcomes_data),
        leader_is_ladder_rung=_leader_is_ladder_rung(outcomes_data, market.name),
        leader_deadline_preposition=deadline_preposition,
        leader_probability=leader_prob,
        source_count=source_count,
        affirmative_probability=affirmative_probability,
        top_mover_change=top_mover_change,
        top_surprise_change=top_surprise_change,
        top_surprise_opened_at=top_surprise_opened_at,
        now=now,
    )

    # Snippet v2: prefer cached angle-based snippet when flag is on
    _snippet_v2 = (market.market_metadata or {}).get("snippet_v2") if market.__dict__.get("market_metadata") else None
    if _snippet_v2 and isinstance(_snippet_v2, dict) and _snippet_v2.get("snippet_text"):
        from app.tasks.redis_state import get_redis_client as _rc
        try:
            _flag = _rc().get("snippet_v2:enabled")
            if _flag and _flag.decode().lower() in ("true", "1", "yes"):
                context_summary = _snippet_v2["snippet_text"]
        except Exception:
            pass

    quality = classify_market_quality(
        market_name=market.name,
        sport_category=market.llm_sport_category,
        outcome_names=[outcome.name for outcome in market.outcomes if outcome.name],
        external_id=market.external_id,
        persisted_story_key=market.__dict__.get("story_key"),
        status=market.__dict__.get("status"),  # R6: resolved sports never surface
    )
    # === DISPLAY score chain (capped) ===
    quality_score = apply_quality_score(highlight_result.score, quality)
    explanation_score = apply_explanation_quality_score(
        quality_score,
        hook_description=market.hook_description,
        headline=headline,
        quality=quality,
    )
    _awards_gravity_deferred = (
        "awards_gravity_deferred" in highlight_result.reasons
    )
    _effective_curator_recall = (
        is_external_curator_recall and not _awards_gravity_deferred
    )
    curator_bonus = (
        _EXTERNAL_CURATOR_RECALL_SCORE_BONUS if _effective_curator_recall else 0
    )
    explanation_score = _apply_external_curator_recall_score(
        explanation_score,
        highlight_result.reasons,
        is_external_curator_recall=_effective_curator_recall,
    )
    if _awards_gravity_deferred and is_external_curator_recall:
        highlight_result.reasons.append(
            "external_curator_recall_deferred_awards"
        )
    p_result = compute_futures_multiplier(
        ctx=PersonalizationContext(),
        sport_category=market.llm_sport_category,
        outcome_team_ids=[o.team_id for o in market.outcomes if o.team_id is not None],
        futures_market_id=market.id,
        sport_key=market.sport.key if market.sport else None,
        outcome_names=[o.name for o in market.outcomes if o.name],
    )
    final_score = min(98, int(explanation_score * p_result.multiplier))

    # === UNCAPPED ORDERING score chain (de-saturated; #141/Item 1 & Item 4) ===
    # Mirror the feed's _rank_score so the trace explains the value that actually
    # decides ordering. Personalization here uses an anonymous context (baseline).
    curation_adj = market.__dict__.get("curation_score_adj", 0) or 0
    rank_after_quality = quality_score_rank(highlight_result.raw_score, quality)
    rank_after_explanation = explanation_score_rank(
        rank_after_quality,
        hook_description=market.hook_description,
        headline=headline,
        quality=quality,
    )
    rank_after_curator = rank_after_explanation + curator_bonus
    rank_final = max(0.0, rank_after_curator * p_result.multiplier)

    # === Machine-readable per-card score anatomy ===
    # Every additive term, cap, multiplier, and blend contribution with values.
    # This is the explainability substrate all later RANK eval work reads.
    # NOTE: the interestingness blend is applied at serve time with a
    # Redis-controlled weight (default 0.2, kill switch 0); the cached signal is
    # surfaced here but the served blend delta depends on the live weight.
    cached_interest = _get_cached_interestingness(market.id)
    score_anatomy = {
        "category_base": CATEGORY_BASE_SCORES.get(
            (market.llm_sport_category or "").lower(),
            SPORTS_CATEGORY_BASE if market.llm_sport_category else 0,
        ),
        "highlight_reasons": list(highlight_result.reasons),
        "curation_adj": curation_adj,
        "highlight_raw_uncapped": highlight_result.raw_score,
        "highlight_display_capped": highlight_result.score,
        "highlight_cap_delta": highlight_result.score - highlight_result.raw_score,
        "quality_class": quality.quality_class,
        "quality_adjustment": quality_score_adjustment(quality),
        "display": {
            "after_quality": quality_score,
            "after_explanation": explanation_score,
            "external_curator_recall_bonus": curator_bonus,
            "personalization_multiplier": p_result.multiplier,
            "final_capped": final_score,
        },
        "ranking": {
            "after_quality_uncapped": rank_after_quality,
            "after_explanation_uncapped": rank_after_explanation,
            "external_curator_recall_bonus": curator_bonus,
            "personalization_multiplier": p_result.multiplier,
            "final_uncapped": rank_final,
        },
        "personalization_reasons": list(p_result.reasons),
        "interestingness_cached": (
            cached_interest.get("score") if cached_interest else None
        ),
        "interestingness_blend_note": (
            "blended at serve time on the UNCAPPED ranking score with the "
            "Redis-controlled weight (default 0.2, kill switch 0). #143/RANK-3: "
            "the cached score is 0-100 and blended directly (no *100), with NO "
            "+15 cap on the ranking chain — weight w is the only influence bound. "
            "The display chain (L2-79) now blends the same 0-100 quantities "
            "directly (no *100) and keeps its bounded +15/0-98 cap, so display "
            "scores are de-saturated and the <15/<55 serving filters are honest."
        ),
    }

    blockers = list(runtime_filters["blockers"])
    if quality.quality_class == "suppress":
        blockers.append("quality_suppressed")
    if final_score < 15:
        blockers.append("below_score_floor")

    return {
        "eligible_before_caps": not blockers,
        "blockers": blockers,
        "runtime_filters": runtime_filters,
        "scores": {
            "highlight": highlight_result.score,
            "highlight_raw": highlight_result.raw_score,
            "after_quality": quality_score,
            "after_explanation": explanation_score,
            "personalization_multiplier": p_result.multiplier,
            "final": final_score,
            "rank_final": rank_final,
        },
        "score_anatomy": score_anatomy,
        "highlight": {
            "headline": headline,
            "context_summary": context_summary,
            "reason": generate_futures_reason(
                market_name=display_name,
                highlight_reasons=highlight_result.reasons,
                top_mover_name=top_mover_name,
                top_mover_change=top_mover_change,
                top_surprise_name=top_surprise_name,
                top_surprise_change=top_surprise_change,
                top_surprise_is_printed=top_surprise_is_printed,
                top_mover_is_printed=top_mover_is_printed,
                leader_name=leader_name,
                leader_is_team=_leader_outcome_is_team(outcomes_data),
                leader_team_name=_leader_outcome_team_name(outcomes_data),
                leader_is_ladder_rung=_leader_is_ladder_rung(outcomes_data, market.name),
                leader_deadline_preposition=deadline_preposition,
                leader_probability=leader_prob,
                source_count=source_count,
                affirmative_probability=affirmative_probability,
                top_surprise_opened_at=top_surprise_opened_at,
                now=now,
            ),
            "primary_reason": highlight_result.primary_reason,
            "reasons": highlight_result.reasons,
            "leader_name": leader_name,
            "leader_probability": leader_prob,
            "top_mover_name": top_mover_name,
            "top_mover_change": top_mover_change,
            "top_surprise_name": top_surprise_name,
            "top_surprise_change": top_surprise_change,
        },
        "quality": {
            "class": quality.quality_class,
            "family_key": quality.family_key,
            "story_key": quality.story_key,
            "reasons": quality.reasons,
        },
        "explanation": {
            "has_hook": bool(market.hook_description),
            "has_image": bool(market.image_url),
            "headline_ok": bool(headline),
        },
        "interestingness": _get_cached_interestingness(market.id),
        "top_outcomes": outcomes_data[:5],
    }


def _suggest_trace_fix(trace: dict) -> str:
    if not trace["base_eligibility"]["eligible"]:
        blockers = trace["base_eligibility"]["blockers"]
        if "event_linked_game_market" in blockers:
            return "Leave out of Discover; route this to event detail or a game-market module."
        if "not_open" in blockers or "past_resolution" in blockers:
            return "No ranking fix; this market is closed or stale by source state."
        return "Fix base eligibility only if this class should intentionally appear in Discover."
    if not trace["candidate_pools"]["included"]:
        return "Add or retune a targeted candidate pool for this market class."
    blockers = trace["score_trace"]["blockers"]
    if "quality_suppressed" in blockers:
        return "Tune the quality classifier if this is genuinely editorial."
    if (
        "stale_no_movement" in blockers
        or "effectively_resolved" in blockers
        or "sports_effectively_settled" in blockers
    ):
        return "No ranking fix; inspect settlement/backfill diagnostics for the stale source state."
    rank_phases = trace.get("rank_phases") or {}
    if rank_phases.get("dropped_by_canonical_dedupe"):
        return (
            "Inspect canonical dedupe; this market is being collapsed behind a sibling."
        )
    returned_rank = rank_phases.get("returned_rank")
    if returned_rank and returned_rank <= 50:
        return "No immediate fix; the market is eligible and present in the returned diagnostic feed."
    if not trace["final_ranking"]["survived_final_caps"]:
        return "Inspect quality family caps, story deduping, and first-page diversity for this story."
    if (
        rank_phases.get("post_diversity_rank")
        and rank_phases["post_diversity_rank"] > 50
    ):
        return "Inspect Discover diversity repair and category/story caps before tuning score."
    if (
        trace["final_ranking"]["final_futures_rank"]
        and trace["final_ranking"]["final_futures_rank"] > 50
    ):
        return "Tune scoring inputs only if this should beat stronger same-category stories."
    return "No immediate fix; the market is eligible and present in the scored feed."


async def _discover_rank_phase_trace(
    db: AsyncSession,
    now: datetime,
    market_id: int,
    *,
    include_events: bool,
    event_pct: float | None,
    limit: int,
) -> dict:
    """Trace a futures market through the same assembly phases as GET /feed."""
    ctx = PersonalizationContext()
    event_items: list[dict] = []
    tournament_items: list[dict] = []
    if include_events:
        event_items = await _score_events(db, now, None, ctx)
        tournament_items = await _score_golf_tournaments(db, now, None, ctx)

    raw_futures = await _score_futures(
        db,
        now,
        sport_filter=None,
        ctx=ctx,
        my_teams_only=False,
    )
    raw_futures_rank = _rank_futures_market(raw_futures, market_id)

    deduped_futures = _dedupe_futures_by_canonical(raw_futures)
    post_dedupe_rank = _rank_futures_market(deduped_futures, market_id)
    dropped_by_canonical_dedupe = (
        raw_futures_rank is not None and post_dedupe_rank is None
    )
    canonical_replacement = None
    if dropped_by_canonical_dedupe:
        target = next(
            (item for item in raw_futures if _futures_market_id(item) == market_id),
            None,
        )
        target_key = (target or {}).get("data", {}).get("canonical_market_key")
        if target_key:
            replacement = next(
                (
                    item
                    for item in deduped_futures
                    if (item.get("data") or {}).get("canonical_market_key")
                    == target_key
                ),
                None,
            )
            if replacement:
                canonical_replacement = {
                    "id": _futures_market_id(replacement),
                    "name": (replacement.get("data") or {}).get("name"),
                    "score": replacement.get("score"),
                }

    feed_items = event_items + tournament_items + deduped_futures
    feed_items.sort(key=_rank_key, reverse=True)
    post_initial_sort_rank = _rank_futures_market(feed_items, market_id)

    post_event_demote_rank = post_initial_sort_rank
    if event_pct is not None and event_pct < 0.3:
        # #4681 — the probe reports a rank a market holds AFTER the demotion, so
        # it has to demote the same set the served chain demotes. This trace is
        # already a documented subset (no noise filter), but a subset that
        # demotes a card the page keeps would misreport the rank of every
        # futures market sitting beside it.
        # #4898 — and the imminent-kickoff set for the same reason. Left off, the
        # probe would cap a marquee pre-game card the served page keeps, and so
        # misreport the rank of every futures market ranked against it.
        _demote_non_exceptional_discover_events(
            feed_items,
            _recent_marquee_final_ids(feed_items, now),
            _imminent_marquee_kickoff_ids(feed_items, now),
        )
        feed_items.sort(
            key=_rank_key, reverse=True
        )
        post_event_demote_rank = _rank_futures_market(feed_items, market_id)

    post_event_mix_rank = post_event_demote_rank
    if event_pct is not None and event_pct >= 0.2:
        # #4921, then #5101 — the same window the served chain takes. This
        # trace exists to report the rank a market holds on the PAGE, so a
        # window this stage sizes differently from the served chain would
        # misreport every rank downstream of it. That is why the constant has
        # to be followed here too: the moment the served chain stopped sizing
        # from `limit`, a `min(20, limit)` left here would have re-opened the
        # same divergence for every trace taken below 20.
        feed_items = _ensure_feed_diversity(
            feed_items, DISCOVER_COMPOSITION_WINDOW, event_pct=0.6
        )
        post_event_mix_rank = _rank_futures_market(feed_items, market_id)

    post_diversity_rank = post_event_mix_rank
    if (event_pct is not None and event_pct < 0.3) or not include_events:
        feed_items = diversify_discover_first_page(
            feed_items, first_page_size=DISCOVER_COMPOSITION_WINDOW,
            cold_start=not ctx.discover_category_affinities,
        )
        feed_items = backfill_discover_editorial_tail(
            feed_items,
            window_size=min(50, len(feed_items)),
            preserve_top=min(20, len(feed_items)),
        )
        post_diversity_rank = _rank_futures_market(feed_items, market_id)

    probe_returned_rank = _rank_futures_market(feed_items[:limit], market_id)

    # === SERVED DISPOSITION — the shared chain, not a fourth copy (#1982) ===
    #
    # Everything above is a per-phase PROBE: a partial build re-implemented here
    # because a single call cannot give a rank reading *between* phases. It is
    # deliberately a subset — no noise filter, no category-mix balance, no
    # bundles, no lead composition, and since #2602 no concept spacing — which is
    # fine for "where in the pipeline did this card move" and NOT fine for "is
    # this card on the page".
    #
    # #2602 SCOPING, stated rather than assumed: `space_discover_concept_families`
    # is the LAST writer of Discover order, so a `post_*_rank` above is a reading
    # taken BEFORE it and may be one to four slots off the served slot. That is
    # the probe's standing contract, not a new defect — and it is why the
    # disposition below must stay on the shared chain. `assembled_rank` and
    # `returned_rank` come from `apply_discover_display_chain`, so they include
    # the spacing stage automatically and need no edit here; only the
    # `probe_*`/`post_*` fields omit it.
    #
    # It was answering both. `returned` came off the probe, so the trace shipped a
    # confident verdict about the served page derived from a build the server does
    # not do. The measured cost (#1982): the probe put the Meta card at 17 while
    # production served it at 16 — the exact offset of the bundle/lead prefix the
    # probe omits — and `final_ranking.final_futures_rank` reported 81 of 81, dead
    # last, for a card on the first screen.
    #
    # So the DISPOSITION now runs `apply_discover_display_chain`, the same
    # function `get_feed` calls, over the same pre-chain preparation `get_feed`
    # does. The probes stay, under names that say they are probes.
    served_items = _suppress_zero_probability_cards(
        event_items + tournament_items + deduped_futures
    )[0]
    served_items, _served_chain_meta = apply_discover_display_chain(
        served_items,
        limit=limit,
        ctx=ctx,
        event_pct=event_pct,
        include_events=include_events,
        my_teams_only=False,
        now=now,
    )
    assembled_rank = _rank_futures_market(served_items, market_id)
    returned_rank = _rank_futures_market(served_items[:limit], market_id)

    return {
        "mode": {
            "include_events": include_events,
            "event_pct": event_pct,
            "limit": limit,
        },
        "raw_futures_rank": raw_futures_rank,
        "post_canonical_dedupe_rank": post_dedupe_rank,
        "post_initial_sort_rank": post_initial_sort_rank,
        "post_event_demote_rank": post_event_demote_rank,
        "post_event_mix_rank": post_event_mix_rank,
        "post_diversity_rank": post_diversity_rank,
        # The disposition fields — from the SHARED chain (`apply_discover_display_chain`).
        "returned_rank": returned_rank,
        "returned": returned_rank is not None,
        "assembled_rank": assembled_rank,
        "assembled_count": len(served_items),
        # The probe's own answer, kept and LABELLED so the divergence between the
        # partial build and the served build stays visible instead of being the
        # silent thing that made this endpoint wrong.
        "probe_returned_rank": probe_returned_rank,
        "probe_assembled_count": len(feed_items),
        "raw_futures_count": len(raw_futures),
        "post_dedupe_futures_count": len(deduped_futures),
        "dropped_by_canonical_dedupe": dropped_by_canonical_dedupe,
        "canonical_replacement": canonical_replacement,
        "served_item_score": next(
            (
                item.get("score")
                for item in served_items
                if _futures_market_id(item) == market_id
            ),
            None,
        ),
    }


async def build_discover_market_trace(
    db: AsyncSession,
    market_id: int,
    now: datetime | None = None,
    *,
    include_events: bool = False,
    event_pct: float | None = 0.15,
    limit: int = 50,
) -> dict | None:
    """Build an admin-only pipeline trace for a single Discover market."""
    now = now or datetime.now(timezone.utc)
    result = await db.execute(
        select(FuturesMarket)
        .options(
            selectinload(FuturesMarket.outcomes), selectinload(FuturesMarket.sport)
        )
        .where(FuturesMarket.id == market_id)
    )
    market = result.scalars().first()
    if not market:
        return None

    canonical_counts = await _get_canonical_source_counts(db)
    source_count = (
        canonical_counts.get(market.canonical_market_key, 1)
        if market.canonical_market_key
        else 1
    )
    base_eligibility = _market_base_trace(market, now)
    candidate_pools = await _discover_candidate_pool_trace(db, now, market_id)
    score_trace = _score_market_trace(
        market,
        now,
        source_count,
        is_external_curator_recall=any(
            pool.get("name") == "external_curator_recall" and pool.get("included")
            for pool in candidate_pools.get("pools", [])
        ),
        team_names=await _team_names_by_id(db, list(market.outcomes)),
    )

    rank_phases = await _discover_rank_phase_trace(
        db,
        now,
        market_id,
        include_events=include_events,
        event_pct=event_pct,
        limit=limit,
    )

    trace = {
        "market": {
            "id": market.id,
            # #3513: deliberately the RAW stored value, not the cleaned display
            # form. This block is the row as it sits in the database, and a
            # diagnostic that silently tidies the field it is there to show is
            # worse than no diagnostic. The trace's card COPY is composed from
            # the cleaned name (see `_score_market_trace`), so the two together
            # say both "what we store" and "what a reader sees".
            "name": market.name,
            "source": market.source,
            "status": market.status,
            "category": market.category,
            "llm_sport_category": market.llm_sport_category,
            "market_tier": market.market_tier,
            # #1698 — belt AND braces; the braces are the `load_only` lists that
            # now select this column.
            #
            # A bare `market.market_type` is an attribute access that SILENTLY
            # becomes a lazy load when the column was not selected. Under async
            # SQLAlchemy that raises MissingGreenlet — here, inside the per-item
            # serializer — so one unloaded column did not drop one card, it
            # emptied the ENTIRE futures pool and anonymous Discover served zero
            # futures (gotcha #42: one bad item must never wipe a whole pass).
            #
            # `__dict__.get()` reads only what is already loaded and can never
            # trigger the lazy load — unlike `getattr(market, "market_type", None)`,
            # which triggers it and then raises, so the usual defensive idiom is
            # the one thing that does NOT help here.
            "market_type": market.__dict__.get("market_type"),
            "external_id": market.external_id,
            "canonical_market_key": market.canonical_market_key,
            "source_count": source_count,
            "volume_24h": (
                float(market.volume_24h) if market.volume_24h is not None else None
            ),
            "resolution_date": (
                _utc(market.resolution_date).isoformat()
                if _utc(market.resolution_date)
                else None
            ),
            "updated_at": (
                _utc(market.updated_at).isoformat() if _utc(market.updated_at) else None
            ),
        },
        "base_eligibility": base_eligibility,
        "candidate_pools": candidate_pools,
        "score_trace": score_trace,
        "rank_phases": rank_phases,
        # === FINAL RANKING — what the page actually did with this card (#1982) ===
        #
        # `final_futures_rank` used to be `rank_phases["raw_futures_rank"]`: the
        # card's INDEX IN THE UNSORTED RAW POOL. `_score_futures` returns
        # candidate-pool order and never sorts, so that number was not a rank at
        # all — it was a position in an arbitrary list, exported under the name
        # `final`. On the #1982 specimen it read 81 of 81 for a card production
        # served at 16, and `_suggest_trace_fix` branches on it at `> 50`, so the
        # instrument's own recommendation was computed from the wrong number.
        #
        # The raw-pool position is still useful (it says which pool found the
        # card), so it is kept — under a name that describes it.
        "final_ranking": {
            "survived_final_caps": rank_phases["returned"],
            "final_futures_rank": rank_phases["returned_rank"],
            "assembled_rank": rank_phases["assembled_rank"],
            "raw_pool_position": rank_phases["raw_futures_rank"],
            # The score the SERVED payload carries for this card. The
            # `score_trace` recompute below is a second, independent path
            # (anonymous context, its own highlight/quality pass) and the two
            # disagree — 23 served vs 18 traced on the #1982 specimen. Both are
            # reported; only one of them is what a user's page shows.
            "final_score": rank_phases["served_item_score"],
            "score_trace_final": (
                score_trace["scores"]["final"]
                if rank_phases["raw_futures_rank"]
                else None
            ),
            "scored_futures_count": rank_phases["raw_futures_count"],
        },
        # === WHAT THIS TRACE DOES NOT MODEL (#1982 acceptance) ===
        #
        # The acceptance criterion is explicit: if the trace cannot model a
        # serve-time term, it says so IN THE RESPONSE rather than emitting a
        # confident wrong verdict. These are the terms a served page has and this
        # reconstruction does not.
        "unmodeled_serve_time_terms": [
            "personalization — this trace always uses an anonymous "
            "PersonalizationContext; a signed-in or session-carrying request "
            "applies category/feature/entity affinities and dismiss suppression, "
            "so its order will differ.",
            "manual review decisions — `_apply_manual_review_decisions` is a "
            "database pass `get_feed` runs before the display chain; it is skipped "
            "here.",
            "reviewed-key filtering — admin/debug only (`exclude_reviewed`), never "
            "applied to a served anonymous page, and not applied here.",
            "response cache — a served page may be a build from an earlier `now` "
            "(`x-feed-cache: hit`/`stale_hit`). This trace always builds fresh, so "
            "compare it against a response whose `x-feed-cache` is `miss`.",
            "pool drift — candidate pools, Redis interestingness and 24h volume "
            "move continuously; a trace and a page taken minutes apart can differ "
            "for that reason alone.",
        ],
    }
    trace["suggested_fix"] = _suggest_trace_fix(trace)
    return trace


def _net_active_like_interactions(
    events,
) -> tuple[dict[str, int], dict[tuple[str, str, str], int]]:
    """Reconcile chronological ``like`` and ``like_undo`` events per card.

    ``like_undo`` cancels that reader's prior ``like`` on the same card and does
    nothing else: ``like -> like_undo`` nets ``0``, ``like -> like_undo -> like``
    nets ``1``, and an unmatched ``like_undo`` is a no-op (never negative).
    """
    active_by_card: dict[tuple[str, str], list[tuple[str, str | None, str | None]]] = {}
    for item_type, item_id, category, item_name, action in events:
        card_key = (
            str(item_type or "").strip(),
            str(item_id or "").strip(),
        )
        if action == "like":
            active_by_card.setdefault(card_key, []).append(
                (
                    str(item_type or "futures"),
                    item_name,
                    category,
                )
            )
        elif action == "like_undo":
            active_by_card.pop(card_key, None)

    category_likes: dict[str, int] = {}
    feature_likes: dict[tuple[str, str, str], int] = {}
    for card_likes in active_by_card.values():
        for itype, iname, cat in card_likes:
            if cat is not None:
                category_likes[cat] = category_likes.get(cat, 0) + 1
            if iname is not None and cat is not None:
                fkey = (itype, iname, cat)
                feature_likes[fkey] = feature_likes.get(fkey, 0) + 1
    return category_likes, feature_likes


async def _load_personalization_context(
    db: AsyncSession,
    user: Optional[User],
    *,
    session_id: str | None = None,
    config: dict[str, float | bool] | None = None,
) -> PersonalizationContext:
    """Load all user personalization data into a context object.

    The queries below are SEQUENTIAL round trips on one ``AsyncSession``, not
    parallel ones — a session is not safe for concurrent use, so there is no
    ``gather`` to be had here. (A previous docstring called them "parallel-ish";
    it was describing an intention, not the code, and this lane has now been
    misled by an optimistic comment often enough to say plainly what runs.)

    That makes the ROUND-TRIP COUNT the cost driver rather than the work in any
    one query, which is why the user-scoped reads are skipped outright for an
    anonymous principal instead of being filtered to nothing. See LAT-P113.
    """
    if not user and not session_id:
        return PersonalizationContext()

    interaction_cutoff = datetime.now(timezone.utc) - timedelta(days=30)
    config = config or _discover_runtime_config_defaults()
    interaction_suppression_enabled = bool(
        config.get("interaction_suppression_enabled", True)
    )
    seen_cutoff = datetime.now(timezone.utc) - timedelta(
        hours=float(config.get("seen_suppression_hours", 48))
    )
    dismiss_cutoff = datetime.now(timezone.utc) - timedelta(
        days=float(config.get("dismiss_suppression_days", 14))
    )

    interaction_identity_filters = []
    if user:
        interaction_identity_filters.append(DiscoverInteraction.user_id == user.id)
    if session_id:
        interaction_identity_filters.append(
            DiscoverInteraction.session_id == session_id
        )
    interaction_identity_clause = or_(*interaction_identity_filters)

    # --- LAT-P113: the three user-scoped reads are SKIPPED, not filtered ------
    #
    # These were `select(...).where(False)` whenever `user` was None — three
    # statements that cannot return a row by construction. Production's own
    # planner says exactly that: each plans to a bare `Result` node with no
    # table access at all (EXPLAIN ANALYZE on prod, 2026-08-28: 0.016 / 1.225 /
    # 0.024 ms for `user_favorites` / `user_preferences` / `user_pins`). They
    # cost ~nothing to RUN and a full round trip to ASK — and the anonymous,
    # session-only principal that asked all three on every Discover open is, by
    # LAT-P089's own census, very nearly the whole population of cold opens
    # (2 users have EVER recorded a Discover interaction).
    #
    # Why this is the lever rather than a micro-optimisation, measured on the
    # deployed slug `f0b512b8` at the native first-paint shape, six fresh
    # `x-session-id`s: the `personalization` stage is **66-86% of the entire
    # request** for a brand-new install (36.7 ms p50 against a 44.5 ms total;
    # the whole remainder is an ~8 ms `cache_shared_hit`). Meanwhile the four
    # REAL queries execute in 0.877 / 3.408 / 0.046 ms server-side for a
    # principal the database has never seen. Server-side work is ~5 ms of a
    # ~37 ms stage, so the stage is round TRIPS, and deleting three provably
    # empty ones removes 3/7 of the dominant term with no behaviour to change.
    #
    # And the whole context is then discarded anyway: for an inert principal it
    # compares equal to `PersonalizationContext()` and the request takes the
    # LAT-P089 shared entry. This does NOT replace that check with a cheaper
    # predicate — LAT-P089 chose structural equality deliberately so that a
    # field added later is covered without anyone remembering a probe, and that
    # reasoning is untouched here. The only claim being made is narrower and
    # needs no equality argument: do not ask a question whose answer is fixed.
    favorites: list[UserFavorite] = []
    prefs: UserPreference | None = None
    pins: list[UserPin] = []
    if user:
        favorites_result = await db.execute(
            select(UserFavorite).where(UserFavorite.user_id == user.id)
        )
        prefs_result = await db.execute(
            select(UserPreference).where(UserPreference.user_id == user.id)
        )
        pins_result = await db.execute(
            select(UserPin).where(UserPin.user_id == user.id)
        )
        favorites = list(favorites_result.scalars().all())
        prefs = prefs_result.scalar_one_or_none()
        pins = list(pins_result.scalars().all())

    # #9645 / #9236 (Alex, 2026-09-29): "No preference is learned without
    # sign-in; browsing remains free." The two rollups below are the LEARNING
    # reads — category and feature affinities — so they run only for a signed-in
    # reader and read only rows that reader wrote while signed in
    # (`user_id == user.id`, never the session arm). A signed-out swipe is still
    # recorded (released clients keep their contract, diagnostics keep the row)
    # and still hides its exact card via the recent-items read, which DOES keep
    # the session arm; it just cannot teach a taste — neither to the anonymous
    # session nor to the account that later signs in on it.
    category_interaction_rows: list = []
    feature_interaction_rows: list = []
    if user:
        interactions_result = await db.execute(
            select(
                DiscoverInteraction.category,
                DiscoverInteraction.action,
                func.count(DiscoverInteraction.id).label("count"),
            )
            .where(
                DiscoverInteraction.user_id == user.id,
                DiscoverInteraction.created_at >= interaction_cutoff,
                DiscoverInteraction.category.isnot(None),
            )
            .group_by(DiscoverInteraction.category, DiscoverInteraction.action)
        )
        # #5453: materialise once — `Result.all()` is single-use and both
        # builders read the same (category, action, count) rollup.
        category_interaction_rows = interactions_result.all()
        feature_interactions_result = await db.execute(
            select(
                DiscoverInteraction.item_type,
                DiscoverInteraction.item_name,
                DiscoverInteraction.category,
                DiscoverInteraction.action,
                func.count(DiscoverInteraction.id).label("count"),
            )
            .where(
                DiscoverInteraction.user_id == user.id,
                DiscoverInteraction.created_at >= interaction_cutoff,
                DiscoverInteraction.item_name.isnot(None),
                DiscoverInteraction.category.isnot(None),
                DiscoverInteraction.action.in_(
                    (
                        "detail_click",
                        "open",
                        "share",
                        "like",
                        "unlike",
                        "dismiss",
                        "group_expand",
                        "context_expand",
                    )
                ),
            )
            .group_by(
                DiscoverInteraction.item_type,
                DiscoverInteraction.item_name,
                DiscoverInteraction.category,
                DiscoverInteraction.action,
            )
        )
        feature_interaction_rows = feature_interactions_result.all()
        if any(
            action == "like_undo" and int(count or 0) > 0
            for _, action, count in category_interaction_rows
        ):
            like_events_result = await db.execute(
                select(
                    DiscoverInteraction.item_type,
                    DiscoverInteraction.item_id,
                    DiscoverInteraction.category,
                    DiscoverInteraction.item_name,
                    DiscoverInteraction.action,
                )
                .where(
                    DiscoverInteraction.user_id == user.id,
                    DiscoverInteraction.created_at >= interaction_cutoff,
                    DiscoverInteraction.action.in_(("like", "like_undo")),
                )
                .order_by(
                    DiscoverInteraction.created_at.asc(),
                    DiscoverInteraction.id.asc(),
                )
            )
            active_cat_likes, active_feat_likes = _net_active_like_interactions(
                like_events_result.all()
            )
            category_interaction_rows = [
                (category, action, count)
                for category, action, count in category_interaction_rows
                if action not in ("like", "like_undo")
            ] + [
                (category, "like", count)
                for category, count in active_cat_likes.items()
                if count > 0
            ]
            feature_interaction_rows = [
                (item_type, item_name, category, action, count)
                for item_type, item_name, category, action, count in feature_interaction_rows
                if action not in ("like", "like_undo")
            ] + [
                (item_type, item_name, category, "like", count)
                for (item_type, item_name, category), count in active_feat_likes.items()
                if count > 0
            ]
    recent_items_result = await db.execute(
        select(
            DiscoverInteraction.item_type,
            DiscoverInteraction.item_id,
            DiscoverInteraction.action,
            func.max(DiscoverInteraction.created_at).label("last_seen"),
            func.max(DiscoverInteraction.item_name).label("item_name"),
            func.max(DiscoverInteraction.category).label("category"),
        )
        .where(
            interaction_identity_clause,
            # The string-keyed card types are read too (#5951). Web labels a
            # dismissed concept `grid`, native labels it `concept`, and rows
            # written before the ingest allowlist learned the word carry
            # `futures` — so the label cannot be trusted to tell a row id from a
            # key, and the loop below decides that by PARSING the id instead.
            # Listing them here is what lets those rows reach the loop at all.
            DiscoverInteraction.item_type.in_(
                ("event", "futures", "grid", "tournament", "concept", "bundle")
            ),
            DiscoverInteraction.action.in_(("impression", "dismiss", "unlike")),
            DiscoverInteraction.created_at >= dismiss_cutoff,
        )
        .group_by(
            DiscoverInteraction.item_type,
            DiscoverInteraction.item_id,
            DiscoverInteraction.action,
        )
        .order_by(func.max(DiscoverInteraction.created_at).desc())
    )

    team_relations: dict[int, set[str]] = {}
    team_weights: dict[int, float] = {}
    for fav in favorites:
        if fav.team_id not in team_relations:
            team_relations[fav.team_id] = set()
        team_relations[fav.team_id].add(fav.relation_type)
        team_weights[fav.team_id] = float(fav.weight) if fav.weight else 1.0

    sport_affinities = (
        prefs.sport_affinities if prefs and prefs.sport_affinities else {}
    )

    pinned_event_ids = {p.target_id for p in pins if p.pin_type == "event"}
    pinned_futures_ids = {p.target_id for p in pins if p.pin_type == "future"}

    # #5453: both builders read the ONE materialised rollup above. Calling
    # `.all()` twice would hand the second builder an empty list, which is
    # exactly the silent-zero shape that left `discover_category_negative_counts`
    # write-dead in the first place.
    category_affinities = _build_discover_category_affinities(category_interaction_rows)
    category_negative_counts = _build_discover_category_negative_counts(
        category_interaction_rows
    )
    feature_affinities = _build_discover_feature_affinities(feature_interaction_rows)
    recent_seen_event_ids: set[int] = set()
    recent_seen_futures_ids: set[int] = set()
    recent_seen_keys: set[str] = set()
    recent_seen_event_at: dict[int, datetime] = {}
    recent_seen_futures_at: dict[int, datetime] = {}
    recent_dismissed_event_ids: set[int] = set()
    recent_dismissed_futures_ids: set[int] = set()
    recent_dismissed_keys: set[str] = set()
    recent_dismissed_story_keys: set[str] = set()
    recent_dismissed_group_ids: set[str] = set()
    recent_dismissed_feature_token_sets: list[set[str]] = []
    if interaction_suppression_enabled:
        for (
            item_type,
            item_id_raw,
            action,
            last_seen,
            item_name,
            category,
        ) in recent_items_result.all():
            # A non-numeric id is a card KEY, not a row id — and it used to
            # `continue` here, which threw the whole row away before the
            # negative-action branch below could read it. That cost more than the
            # id: the story-key and semantic-token suppression underneath never
            # saw these swipes either, so a dismissed concept card was not even
            # softly penalised by name. Parse, don't skip.
            item_id: int | None
            try:
                item_id = int(item_id_raw)
            except (TypeError, ValueError):
                item_id = None
                if not (isinstance(item_id_raw, str) and item_id_raw.strip()):
                    continue
            last_seen_dt = _utc(last_seen)
            if action in _DISCOVER_NEGATIVE_ACTIONS:
                if item_id is None or item_type == "bundle":
                    recent_dismissed_keys.add(str(item_id_raw).strip())
                elif item_type == "event":
                    recent_dismissed_event_ids.add(item_id)
                elif item_type == "futures":
                    recent_dismissed_futures_ids.add(item_id)
                if item_name:
                    sk = compute_story_key(item_name, category or "")
                    if sk:
                        recent_dismissed_story_keys.add(sk)
                    # #9645 / CERT-3826: a sports negative carries NO
                    # resemblance set. Dropping only its `team:`/`region:` tokens
                    # was not enough — the `term:` tokens left behind still
                    # softly penalised a distinct card by wording ("Aaron Judge
                    # over 40 home runs" swiped ⇒ "over 50" at 0.70). The exact
                    # card and its story key above are the whole of it.
                    if (
                        user
                        and len(recent_dismissed_feature_token_sets) < 50
                        and not _is_sports_feedback(category, item_type)
                    ):
                        recent_dismissed_feature_token_sets.append(
                            _discover_semantic_tokens(
                                item_name=item_name,
                                category=category,
                                item_type=item_type,
                            )
                        )
            elif (
                action == "impression"
                and last_seen_dt
                and last_seen_dt >= seen_cutoff
            ):
                # The numeric seen sets and their timestamp maps are keyed by
                # ROW ID and are read as such (`market.id in …`,
                # `.get(market.id)`). A key-shaped impression is recorded in
                # `recent_seen_keys` (#12376, Decide 32-C) and never inserted
                # as `None` into the row-id sets or recycling timestamps.
                if item_id is None:
                    recent_seen_keys.add(str(item_id_raw).strip())
                elif item_type == "event":
                    recent_seen_event_ids.add(item_id)
                    recent_seen_event_at[item_id] = last_seen_dt
                elif item_type == "futures":
                    recent_seen_futures_ids.add(item_id)
                    recent_seen_futures_at[item_id] = last_seen_dt

    # Supplement seen IDs from user_seen_markets table (written by the
    # predictions/Higher-Lower flow). This table tracks markets the user
    # has already been shown as guess cards, so re-showing them in
    # Discover is redundant.
    if interaction_suppression_enabled:
        from app.models.models import UserSeenMarket

        usm_identity_filters = []
        if user:
            usm_identity_filters.append(UserSeenMarket.user_id == user.id)
        if session_id:
            usm_identity_filters.append(UserSeenMarket.session_id == session_id)
        if usm_identity_filters:
            usm_result = await db.execute(
                select(UserSeenMarket.item_type, UserSeenMarket.item_id).where(
                    or_(*usm_identity_filters),
                    UserSeenMarket.seen_at >= seen_cutoff,
                )
            )
            for item_type_usm, item_id_usm in usm_result.all():
                if item_type_usm == "event":
                    recent_seen_event_ids.add(item_id_usm)
                elif item_type_usm == "futures":
                    recent_seen_futures_ids.add(item_id_usm)

    if recent_dismissed_futures_ids:
        gid_result = await db.execute(
            select(FuturesMarket.group_id).where(
                FuturesMarket.id.in_(recent_dismissed_futures_ids),
                FuturesMarket.group_id.isnot(None),
            )
        )
        for (gid,) in gid_result.all():
            recent_dismissed_group_ids.add(str(gid))

    # Load roster player names from followed teams for player-futures matching
    roster_player_names: set[str] = set()
    followed_team_ids = [
        tid
        for tid, rels in team_relations.items()
        if "follow" in rels or "local" in rels or "alma_mater" in rels
    ]
    if followed_team_ids:
        teams_result = await db.execute(
            select(Team.roster_players).where(
                Team.id.in_(followed_team_ids),
                Team.roster_players.isnot(None),
            )
        )
        for (roster,) in teams_result.all():
            if isinstance(roster, list):
                for item in roster:
                    if isinstance(item, dict):
                        name = item.get("name")
                    elif isinstance(item, str):
                        name = item
                    else:
                        continue
                    if name:
                        roster_player_names.add(name.lower())

    return PersonalizationContext(
        team_relations=team_relations,
        team_weights=team_weights,
        sport_affinities=sport_affinities,
        pinned_event_ids=pinned_event_ids,
        pinned_futures_ids=pinned_futures_ids,
        roster_player_names=roster_player_names,
        discover_category_affinities=category_affinities,
        discover_category_negative_counts=category_negative_counts,
        discover_feature_affinities=feature_affinities,
        recent_seen_event_ids=recent_seen_event_ids,
        recent_seen_futures_ids=recent_seen_futures_ids,
        recent_seen_keys=recent_seen_keys,
        recent_seen_event_at=recent_seen_event_at,
        recent_seen_futures_at=recent_seen_futures_at,
        recent_dismissed_event_ids=recent_dismissed_event_ids,
        recent_dismissed_futures_ids=recent_dismissed_futures_ids,
        recent_dismissed_keys=recent_dismissed_keys,
        recent_dismissed_story_keys=recent_dismissed_story_keys,
        recent_dismissed_group_ids=recent_dismissed_group_ids,
        recent_dismissed_feature_token_sets=recent_dismissed_feature_token_sets,
        is_authenticated=bool(user),
    )


def _discover_admission_score(
    base_score: float,
    p_result,
    *,
    recycled: bool = False,
) -> int:
    """The score an admission gate is allowed to read. CERT-2676.

    ONE function rather than the same expression written at the event gate and
    the futures gate, because the two drifted for exactly the reason this
    repair exists: both were computing `base_score * multiplier` and neither
    could be changed without remembering the other. `personalized_score` — the
    full penalty — remains what RANKS; this is only ever compared to a floor.

    The recycle penalty is inside it on the futures path: a recycled card
    ranking below fresh ones is a deliberate implicit serving floor, not a
    swipe-derived downrank, so it keeps deciding eligibility.
    """
    score = min(98, int(base_score * p_result.admission_multiplier))
    if recycled:
        score = max(1, int(score - FEED_RECYCLE_PENALTY))
    return score


def _build_discover_category_affinities(rows) -> dict[str, float]:
    """Convert recent Discover interaction counts into bounded category deltas.

    Cold-start fast-lane: when session has < 20 total interactions, all weights
    are doubled so early swipes bend the feed faster (#850). This means 2
    same-category dismisses reach the -0.40 floor that previously took 3+.
    """
    raw_scores: dict[str, float] = {}
    action_counts: dict[str, int] = {}
    negative_counts: dict[str, int] = {}
    base_weights = {
        "detail_click": 1.5,
        "open": 1.5,
        "share": 3.0,
        "like": 2.0,
        "group_expand": 0.75,
        "challenge_start": 0.5,
        "challenge_complete": 1.0,
        "context_expand": 0.35,
        "context_collapse": 0.0,
        "unlike": -1.0,
        "dismiss": -2.0,
    }
    all_rows = [
        (category, action, count)
        for category, action, count in rows
        if action != "like_undo"
    ]
    total_interactions = sum(int(count or 0) for _, _, count in all_rows)
    _cold_start = total_interactions < 20
    cold_start_boost = 2.0 if _cold_start else 1.0
    weights = {k: v * cold_start_boost for k, v in base_weights.items()}
    for category, action, count in all_rows:
        if action not in weights:
            continue
        # #9645: a sports negative is exact/story scoped (the recent-items loop
        # in `_load_personalization_context`). It neither lowers the sport's
        # score nor counts toward the two-action minimum, so unrelated MLB
        # swipes cannot cancel the Red Sox opens beside them.
        if _is_sports_negative(category, action):
            continue
        # CERT-2672: the rollup is keyed by ONE canonical category, not by
        # whichever vocabulary the card that produced the swipe happened to use.
        # An event card writes the sport-key root (`americanfootball`), a
        # futures card writes the LLM category (`football`), and the scorer
        # looks up the latter — so 151 of Alex's own event swipes were being
        # counted into a bucket nothing reads. Canonicalising HERE rather than
        # at the write is deliberate: it repairs the rows already in the table,
        # which a write-side normaliser cannot reach, and it leaves the column
        # itself carrying what the client actually said (story keys and the
        # admin engagement rollups read that same column and must not be
        # silently re-keyed — gotcha #25).
        key = canonical_discover_category(category)
        if not key:
            continue
        n = int(count or 0)
        raw_scores[key] = raw_scores.get(key, 0.0) + weights[action] * n
        action_counts[key] = action_counts.get(key, 0) + n
        if action in _DISCOVER_NEGATIVE_ACTIONS:
            negative_counts[key] = negative_counts.get(key, 0) + n

    affinities: dict[str, float] = {}
    for category, score in raw_scores.items():
        if action_counts.get(category, 0) < 2:
            continue
        # Escalate penalty when negative swipes dominate: 3+ dismiss/unlike
        # actions with a strongly negative raw score unlock a deeper floor.
        n_negative = negative_counts.get(category, 0)
        # Cold-start: halve thresholds so early dismisses reach deeper floors
        _t8, _t5, _t3 = (4, 3, 2) if _cold_start else (8, 5, 3)
        _s12, _s8, _s4 = (-6.0, -4.0, -2.0) if _cold_start else (-12.0, -8.0, -4.0)
        if n_negative >= _t8 and score < _s12:
            floor = -0.80
        elif n_negative >= _t5 and score < _s8:
            floor = -0.60
        elif n_negative >= _t3 and score < _s4:
            floor = -0.40
        else:
            floor = -0.15
        affinities[category] = max(floor, min(0.18, score / 20.0))
    return affinities


def _build_discover_category_negative_counts(rows) -> dict[str, int]:
    """How many "I do not want this" actions each category has taken recently.

    #5453. ``PersonalizationContext.discover_category_negative_counts`` is read by
    ``personalization._category_dismiss_floor`` to unlock the escalated dismissal
    floors (``-0.60`` at 5 swipes, ``-0.80`` at 8). Until this function existed the
    field was declared and read but **never written**, so the floor was always the
    shallow ``CATEGORY_DISMISS_MAX_PENALTY`` (``-0.40``) and
    ``_category_affinity_bonus``'s closing ``max(floor, value)`` clamped away the
    deeper floors ``_build_discover_category_affinities`` had already computed.

    The reader-visible effect, which is what Alex reported on TestFlight build 7:
    swiping away the eighth boring card in a category pushed that category down
    exactly as hard as swiping away the third, so the feed kept refilling the slot
    from the same family. The escalation constants and their unit tests
    (``tests/test_personalization.py``) had been green throughout — they construct
    the context directly, so they proved the ladder works *if fed* and never that
    anything fed it.

    Counts the same action set the hard suppression and the affinity score use
    (``_DISCOVER_NEGATIVE_ACTIONS``), over the same ``(category, action, count)``
    rollup ``_build_discover_category_affinities`` consumes, so the two cannot
    disagree about what a negative is.
    """
    counts: dict[str, int] = {}
    for category, action, count in rows:
        if action not in _DISCOVER_NEGATIVE_ACTIONS:
            continue
        # #9645: the escalation ladder is a whole-category downrank, which a
        # sports negative no longer teaches — same skip as the affinity builder.
        if _is_sports_negative(category, action):
            continue
        # Same canonical key as the affinity builder above (CERT-2672). These
        # two dictionaries are looked up with one category by
        # `_category_affinity_bonus`/`_category_dismiss_floor`; keyed
        # differently, the floor would silently read 0 for exactly the sports
        # whose two vocabularies disagree.
        key = canonical_discover_category(category)
        if not key:
            continue
        counts[key] = counts.get(key, 0) + int(count or 0)
    return counts


_REGIONAL_FEATURE_ALIASES: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "boston",
        ("region:boston", "region:massachusetts", "region:new_england"),
    ),
    (
        "massachusetts",
        ("region:massachusetts", "region:new_england"),
    ),
    (
        "red sox",
        (
            "region:boston",
            "region:massachusetts",
            "region:new_england",
            "team:boston_red_sox",
        ),
    ),
    (
        "celtics",
        (
            "region:boston",
            "region:massachusetts",
            "region:new_england",
            "team:boston_celtics",
        ),
    ),
    (
        "bruins",
        (
            "region:boston",
            "region:massachusetts",
            "region:new_england",
            "team:boston_bruins",
        ),
    ),
    (
        "patriots",
        ("region:massachusetts", "region:new_england", "team:new_england_patriots"),
    ),
    (
        "new england",
        ("region:new_england",),
    ),
    (
        "connecticut",
        ("region:connecticut", "region:new_england"),
    ),
    (
        "rhode island",
        ("region:rhode_island", "region:new_england"),
    ),
    (
        "new hampshire",
        ("region:new_hampshire", "region:new_england"),
    ),
    (
        "vermont",
        ("region:vermont", "region:new_england"),
    ),
    (
        "maine",
        ("region:maine", "region:new_england"),
    ),
)

# The alias list is a module constant, so its word-boundary patterns are knowable
# at import. Building them per alias per call cost a cold Discover build 8,544
# runtime re.escape + re._compile cache lookups (LAT-P223 profile, 712 calls).
_REGIONAL_FEATURE_ALIAS_PATTERNS: tuple[tuple[re.Pattern[str], tuple[str, ...]], ...] = (
    tuple(
        (re.compile(rf"\b{re.escape(alias)}\b"), region_tokens)
        for alias, region_tokens in _REGIONAL_FEATURE_ALIASES
    )
)


def _discover_feature_tokens(
    *,
    item_name: str | None,
    category: str | None,
    item_type: str | None = None,
) -> set[str]:
    """Derive cheap story/entity tokens used for fast swipe personalization.

    A thin shell over the memoised derivation. It always hands back a **fresh
    mutable set**, so the cached value can never be mutated by a caller — the
    signature and return type callers see are unchanged. Arguments are passed
    positionally so one input always produces one cache key.
    """
    return set(
        _discover_feature_tokens_cached(item_name, category, item_type)
    )


@lru_cache(maxsize=8192)
def _discover_feature_tokens_cached(
    item_name: str | None,
    category: str | None,
    item_type: str | None,
) -> frozenset[str]:
    """Derive the token set once per distinct ``(name, category, type)``.

    Why the memo cannot go stale, stated before it was built and pinned by a
    test: the value is a pure function of these three strings and nothing else
    — not price, status, time, outcomes, source count, volume or tier. Every
    pattern it consults is a module constant compiled at import with no writer
    anywhere, and ``editorial_archetype`` is likewise pure on the name and the
    category. The key is the whole input, so a renamed or recategorised item is
    a different key and can never be served an old verdict; and changing a
    pattern means editing this file, which means a deploy, which means a fresh
    process and an empty cache. (LAT-P228.)

    A ``frozenset`` is cached rather than a ``set`` so the shared value is
    immutable at the type level, not merely by convention.
    """
    name = item_name or ""
    normalized_category = (category or "other").strip().lower() or "other"
    tokens = {f"category:{normalized_category}"}
    if item_type:
        tokens.add(f"type:{str(item_type).lower()}")

    archetype = editorial_archetype(name, normalized_category)
    tokens.add(f"archetype:{archetype}")

    lower = name.lower()
    if " vs " in lower or " v. " in lower:
        tokens.add("format:matchup")
    if any(
        term in lower
        for term in (
            "spotify",
            "billboard",
            "album",
            "song",
            "box office",
            "oscar",
            "grammy",
        )
    ):
        tokens.add("topic:entertainment_charts")
    if any(
        term in lower
        for term in ("fed", "rate cut", "inflation", "cpi", "recession", "jobs report")
    ):
        tokens.add("topic:macro")
    if any(
        term in lower
        for term in ("openai", "anthropic", "gpt", "ai", "nvidia", "spacex", "tesla")
    ):
        tokens.add("topic:ai_tech")
    if any(
        term in lower
        for term in ("president", "election", "senate", "house", "primary")
    ):
        tokens.add("topic:elections")
    for alias_pattern, region_tokens in _REGIONAL_FEATURE_ALIAS_PATTERNS:
        if alias_pattern.search(lower):
            tokens.update(region_tokens)

    # Entity-ish tokens: proper-name bigrams catch artists, teams, politicians,
    # companies, and places without a separate entity extraction service.
    proper_tokens = re.findall(r"\b[A-Z][A-Za-z'&.-]{2,}\b", name)
    stop = {
        "Will",
        "What",
        "When",
        "Which",
        "Market",
        "Yes",
        "No",
        "The",
        "This",
        "Next",
        "Week",
        "Month",
        "Year",
        "Today",
        "Tomorrow",
        "Over",
        "Under",
    }
    filtered = [t for t in proper_tokens if t not in stop]
    for first, second in zip(filtered, filtered[1:]):
        entity = re.sub(r"[^a-z0-9]+", "_", f"{first}_{second}".lower()).strip("_")
        if entity and len(entity) <= 60:
            tokens.add(f"entity:{entity}")
    for token in filtered[:4]:
        entity = re.sub(r"[^a-z0-9]+", "_", token.lower()).strip("_")
        if entity and len(entity) >= 3:
            tokens.add(f"entity:{entity}")

    return frozenset(tokens)


_DISCOVER_SEMANTIC_STOPWORDS = {
    "about",
    "after",
    "again",
    "against",
    "before",
    "between",
    "from",
    "into",
    "market",
    "month",
    "next",
    "over",
    "than",
    "that",
    "the",
    "their",
    "this",
    "today",
    "tomorrow",
    "under",
    "week",
    "when",
    "what",
    "which",
    "will",
    "with",
    "year",
    "yes",
    "no",
    "who",
    "wins",
    "win",
    "winner",
    "winning",
    "champion",
    "champions",
    "championship",
}


def _discover_semantic_tokens(
    *,
    item_name: str | None,
    category: str | None,
    item_type: str | None = None,
    feature_tokens: set[str] | None = None,
) -> set[str]:
    """Derive compact semantic tokens for soft dismiss propagation.

    ``feature_tokens`` lets a caller that has already computed
    ``_discover_feature_tokens`` for this same ``(item_name, category,
    item_type)`` hand the result in rather than pay for it twice. It is read
    and filtered, never mutated. Omit it and this derives its own — the two
    scoring loops are the only callers that already hold one.
    """
    if feature_tokens is None:
        feature_tokens = _discover_feature_tokens(
            item_name=item_name,
            category=category,
            item_type=item_type,
        )
    tokens = {
        token
        for token in feature_tokens
        if token.startswith(("topic:", "region:", "team:"))
    }
    lower = (item_name or "").lower()
    if re.search(
        r"\b(champion|champions|championship|winner|winning|wins|win)\b",
        lower,
    ):
        tokens.add("term:win")
    if "primera division" in lower:
        tokens.add("term:league")

    for word in re.findall(r"\b[a-z][a-z0-9]{3,}\b", lower):
        if word in _DISCOVER_SEMANTIC_STOPWORDS:
            continue
        if word in {"champions", "champion", "championship", "winner", "winning"}:
            tokens.add("term:win")
            continue
        if word in {"league", "division"}:
            tokens.add("term:league")
            continue
        tokens.add(f"term:{word}")
        if len(tokens) >= 16:
            break
    return tokens


def _build_discover_feature_affinities(rows) -> dict[str, float]:
    """Convert recent item interactions into bounded story/entity deltas."""
    weights = {
        "detail_click": 1.0,
        "open": 1.0,
        "share": 2.5,
        "like": 2.0,
        "group_expand": 0.6,
        "context_expand": 0.3,
        "unlike": -1.0,
        # Older clients may still send dismiss; treat it as a stronger soft
        # downrank for related features, while exact suppression is separate.
        "dismiss": -1.5,
    }
    raw_scores: dict[str, float] = {}
    for item_type, item_name, category, action, count in rows:
        if action not in weights:
            continue
        # #9645: every token a sports card derives — `category:`, `type:`,
        # `format:matchup`, `archetype:`, `region:`, `team:`, both teams'
        # `entity:` names — is broader than the card. A sports negative adds to
        # none of them; its exact card and story are suppressed separately.
        if _is_sports_negative(category, action, item_type):
            continue
        tokens = _discover_feature_tokens(
            item_name=item_name,
            category=category,
            item_type=item_type,
        )
        weighted = weights[action] * int(count or 0)
        for token in tokens:
            raw_scores[token] = raw_scores.get(token, 0.0) + weighted

    affinities: dict[str, float] = {}
    for token, score in raw_scores.items():
        value = score / 18.0
        if abs(value) < 0.03:
            continue
        affinities[token] = max(-0.12, min(0.12, value))
    return affinities


def _personalization_category_from_sport_key(sport_key: str | None) -> str | None:
    if not sport_key:
        return None
    root = sport_key.split("_")[0].lower()
    if root == "americanfootball":
        return "football"
    if root == "icehockey":
        return "hockey"
    return root


def _sport_key_compatible_sql(followed_keys: Collection[str] | None):
    """SQL twin of ``same_sport_same_gender(fk, Sport.key)`` for My Stuff filtering.

    Matches across competitions within the same sport family (e.g., an Arsenal
    Premier League follow in ``soccer_epl`` keeps ``soccer_uefa_champs_league``)
    while rejecting cross-sport matches (e.g., football vs basketball) and
    men's/women's crossovers when the key identifies competition gender.
    """
    if not followed_keys:
        return None

    low_key = func.lower(Sport.key)
    womens_sql = or_(
        low_key.in_(sorted(_WOMENS_COMPETITION_KEYS)),
        low_key.like("%/_women%", escape="/"),
        low_key == "tennis_wta",
        low_key.like("tennis/_wta/_%", escape="/"),
    )
    catch_all_sql = low_key.like("%/_other", escape="/")

    clauses = []
    for fk in sorted(followed_keys):
        fam = sport_family_key(fk)
        if fam is None:
            return true()
        fam_lower = fam.lower()
        escaped_fam = (
            fam_lower.replace("/", "//").replace("%", "/%").replace("_", "/_")
        )
        if fam_lower == "rugby":
            fam_cond = low_key.like("rugby%")
        elif fam_lower in ("rugbyleague", "rugbyunion"):
            fam_cond = or_(
                low_key == fam_lower,
                low_key.like(f"{escaped_fam}/_%", escape="/"),
                low_key == "rugby",
                low_key == "rugby_other",
            )
        else:
            fam_cond = or_(
                low_key == fam_lower,
                low_key.like(f"{escaped_fam}/_%", escape="/"),
            )

        gender = competition_gender(fk)
        if gender is None:
            clauses.append(fam_cond)
        elif gender == "women":
            clauses.append(and_(fam_cond, or_(catch_all_sql, womens_sql)))
        else:
            clauses.append(and_(fam_cond, or_(catch_all_sql, not_(womens_sql))))

    return or_(*clauses) if clauses else None


def _build_personalization_trace(
    *,
    ctx: PersonalizationContext,
    item_type: str,
    category: str | None,
    base_score: int | float,
    final_score: int | float,
    p_result,
) -> dict | None:
    """Return compact per-card personalization diagnostics for authenticated feeds."""
    if not ctx.is_authenticated:
        return None

    normalized_category = (category or "other").lower()
    category_delta = ctx.discover_category_affinities.get(normalized_category, 0.0)
    multiplier = float(p_result.multiplier)
    base = int(round(base_score))
    final = int(round(final_score))
    return {
        "item_type": item_type,
        "category": normalized_category,
        "base_score": base,
        "final_score": final,
        "score_delta": final - base,
        "multiplier": round(multiplier, 3),
        "is_personalized": bool(p_result.is_personalized),
        "reasons": list(p_result.reasons),
        "category_affinity_delta": round(float(category_delta), 3),
        "feature_affinity_reasons": [
            r for r in p_result.reasons if r.startswith("discover_feature_")
        ],
        "bounded": 0.3 <= multiplier <= 3.0,
    }


#: Above this many matched ``Sport`` rows (e.g. tennis ~60 tournament rows,
#: soccer ~35+ leagues), ``Event.sport_id.in_(...)`` lures Postgres into
#: bitmap-scanning tens of thousands of historical rows via ``ix_events_sport_id``
#: instead of scanning the small 24h/36h time window via
#: ``ix_events_status_commence``. Using ``(Event.sport_id + 0).in_(...)`` keeps
#: Postgres on the time-window index while still filtering inside SQL (#11931).
_EVENT_SPORT_ID_INDEX_CAP = 8


def _set_event_attr_untracked(event: Any, attr: str, value: Any) -> None:
    """Apply a serve-time folded value without dirtying an ORM session (#13142)."""
    if hasattr(event, "_sa_instance_state"):
        set_committed_value(event, attr, value)
    else:
        setattr(event, attr, value)


async def _apply_proven_duplicate_folds(
    db: AsyncSession, events: list[Any]
) -> dict[int, tuple[int, ...]]:
    """Fold suppressed ``provenance:duplicate-of:<id>`` twins onto feed events (#13142).

    ``event_candidate_ids`` already excludes tagged duplicates in SQL via
    ``not_a_proven_duplicate()``, so ``fold_twin_events(events)`` never sees
    them. Calling ``folded_card_numbers_batch`` here — the same batch lookup
    ``routes/events.py``, ``containers.py`` and ``league_futures.py`` use —
    keeps each tagged duplicate's live prediction-market prices and opening
    line on the canonical card on ``/sports`` and Discover.

    Returns ``{canonical_event_id: absorbed_twin_ids}`` for rows that absorbed
    at least one tagged duplicate.
    """
    if not events:
        return {}
    from app.utils.proven_duplicates import folded_card_numbers_batch

    folded_map = await folded_card_numbers_batch(db, events)
    absorbed_by_canonical: dict[int, tuple[int, ...]] = {}
    for ev in events:
        fn = folded_map.get(ev.id)
        if fn is None or not fn.absorbed_ids:
            continue
        absorbed_by_canonical[ev.id] = fn.absorbed_ids
        if fn.win_probability_sources:
            _set_event_attr_untracked(
                ev, "win_probability_sources", fn.win_probability_sources
            )
        open_h, open_a = fn.opening
        if open_h is not None and getattr(ev, "opening_home_probability", None) is None:
            _set_event_attr_untracked(ev, "opening_home_probability", open_h)
        if open_a is not None and getattr(ev, "opening_away_probability", None) is None:
            _set_event_attr_untracked(ev, "opening_away_probability", open_a)
    return absorbed_by_canonical


async def _score_events(
    db: AsyncSession,
    now: datetime,
    sport_filter: Optional[str],
    ctx: PersonalizationContext,
    my_teams_only: bool = False,
    my_team_names: Optional[list] = None,
    my_team_sport_keys: Optional[dict[str, set[str]]] = None,
    tag_filter: Optional[list[str]] = None,
    static_tag_filter: Optional[list[str]] = None,
    price_refresh_events: list | None = None,
    sports_mode: bool = False,
    share_inputs: bool = False,
    projection_budget_s: Callable[[], float] | None = None,
    *,
    share_scored_events: bool = False,
    defer_personalization: bool = False,
    timing_records: Optional[list[dict[str, float | str]]] = None,
    timing_started_at: Optional[float] = None,
    precomputed_unified_reads: Any | None = None,
) -> list[dict]:
    """Score and format events for the feed.

    PERFORMANCE: Uses opening odds (already on Event model) for scoring
    instead of re-aggregating from odds_snapshots. This avoids the expensive
    window-function query that was taking 25+ seconds with 130+ live events.
    Opening odds are accurate enough for ranking — the full aggregated odds
    are shown when the user clicks through to the event detail page.

    Tag filtering uses a two-tier approach:
    - Static tags (sport, league, tier, etc.) are pushed to SQL via GIN index
    - Dynamic tags (status, signal, timing, etc.) are filtered inline for freshness

    ``sports_mode`` (#10001): the ``mode=sports`` request is the scoreboard, so
    Discover's seen/dismiss suppression does not run on it. Those sets record
    what a reader scrolled past or swiped on the DISCOVER deck; applied here
    they deleted every MLB playoff game Alex had scrolled past there 80 minutes
    earlier from his iPhone Sports tab, including one that was live and that he
    had swiped. The sports-mode futures half (`_score_sports_mode_futures`)
    already reads neither set.

    ``share_inputs`` (#1480): the snapshot fallback and the prematch prior are
    read through `principal_independent_cache`, so readers of the same candidate
    set reuse one answer. Only `/api/feed`'s build passes it, and it is ignored
    for My Teams and for a price refresh, which read directly as before.
    """
    _ev_timing_started = (
        timing_started_at if timing_started_at is not None else time.perf_counter()
    )
    _ev_timing_prev = time.perf_counter()

    def _mark_event_stage(stage: str) -> None:
        nonlocal _ev_timing_prev
        if timing_records is not None:
            _ev_timing_prev = _record_feed_timing(
                timing_records, _ev_timing_started, _ev_timing_prev, f"events.{stage}"
            )

    _defer_pers = (
        defer_personalization and not my_teams_only and price_refresh_events is None
    )
    _from_shared_cache = False
    if (
        share_scored_events
        and not my_teams_only
        and price_refresh_events is None
        and not defer_personalization
        and _pic.shared_build_ttl_s("events_scored") > 0
    ):
        _events_cache_key = (
            "v1",
            sport_filter or "all",
            tuple(sorted(static_tag_filter)) if static_tag_filter else (),
            tuple(sorted(tag_filter)) if tag_filter else (),
        )

        async def _build_shared_events() -> list[dict]:
            # Fresh inner inputs so this artifact's stored_wall is the true age
            # of every reading inside it (#11931).
            with _pic.max_shared_age_scope(0.0):
                return await _score_events(
                    db,
                    now,
                    sport_filter,
                    PersonalizationContext(),
                    my_teams_only=False,
                    tag_filter=tag_filter,
                    static_tag_filter=static_tag_filter,
                    sports_mode=True,
                    projection_budget_s=projection_budget_s,
                    defer_personalization=True,
                    timing_records=timing_records,
                    timing_started_at=_ev_timing_started,
                )

        scored_items = await _pic.get_or_build(
            "events_scored",
            _events_cache_key,
            _build_shared_events,
        )
        events = []
        _from_shared_cache = True

    if not _from_shared_cache:
        # Wider time windows for my_teams_only — users want to see all their
        # team's upcoming games and recent results.
        # 72h completed window ensures yesterday's and weekend games are visible
        # when checking on Monday morning (24h was too tight — games disappeared).
        if my_teams_only:
            recent_cutoff = now - timedelta(hours=72)
            upcoming_cutoff = now + timedelta(days=7)
            # Already 7 days forward for every sport, so there is nothing for the
            # marquee arm to widen — it stays off on this branch (#6690).
            marquee_upcoming_cutoff = None
        else:
            # Tighter time windows than the full events list to keep query fast
            recent_cutoff = now - timedelta(hours=24)
            upcoming_cutoff = now + timedelta(hours=12)
            # #6690 — the Tier 1+2 slate reaches a full day and a half forward, so
            # a reader who opens the app in the evening can see tomorrow's games.
            # 12h forward from 9 PM Pacific stops at 9 AM Pacific, which is before
            # the first pitch of anything; the NFL game measured 20.0h out was not a
            # candidate at all. 36h clears a full next-day slate with margin.
            # Scoped to `MARQUEE_UPCOMING_SPORT_KEYS` — the canonical Tier 1/2
            # authority — rather than applied to every sport on purpose; see
            # `candidate_window_conditions` for why widening for everyone starves
            # the games it is meant to carry, and the constant's own note for why
            # the narrower My Stuff list is the wrong authority here.
            marquee_upcoming_cutoff = now + timedelta(hours=MARQUEE_UPCOMING_WINDOW_HOURS)
        # Guard against events incorrectly stuck in "live" status with future
        # commence_times (e.g., from Scores API returning upcoming events as
        # completed=False). Only include "live" events that have actually started.
        live_start_cutoff = now + timedelta(hours=1)  # Small buffer for clock drift

        # Candidate predicate, accumulated in ONE list so the duplicate-collapse /
        # per-tier-quota pass below can be computed over exactly the rows this
        # request asked for (#2065). Quotas taken over an unfiltered pool would hand
        # a filtered request the wrong slice.
        # SUSPENDED IS ADMITTED, ON THE FINISHED WINDOW (live/048, CERT-786).
        #
        # Without that arm the ship inverted itself: live/048 stopped a rain-delayed
        # match printing a false Final, and the row then matched no arm of this
        # predicate, so the match left Discover entirely the moment the staleness
        # net touched it. A reader looking for the US Open match that was 1-2 in
        # sets found nothing at all, which is not an improvement on finding a wrong
        # Final — it is the same wrong answer with no card to argue with.
        #
        # It takes `recent_cutoff` rather than the live arm's unbounded lower bound
        # DELIBERATELY. A suspended row is exactly as recent as a just-finished one
        # and occupies the same band of interest, so the two share a window; the
        # live arm's open floor would have carried every suspended row forward
        # forever, and the measured population (~500/day, 89% esports whose only
        # source went dark) never resumes and never settles. Same window as the
        # Final it replaced: the card stops lying, and it ages out where that Final
        # would have.
        #
        # The predicate itself lives in `feed_event_candidates` because the
        # executing test needs the SAME object, not a copy of it — see that
        # function's docstring for why a copy could not have caught this.
        candidate_conditions = candidate_window_conditions(
            now=now,
            live_start_cutoff=live_start_cutoff,
            upcoming_cutoff=upcoming_cutoff,
            recent_cutoff=recent_cutoff,
            marquee_upcoming_cutoff=marquee_upcoming_cutoff,
            marquee_sport_keys=MARQUEE_UPCOMING_SPORT_KEYS,
        )

        if sport_filter:
            if isinstance(db, AsyncSession):
                # Resolve matching sport IDs from the ~80-row `sports` table so
                # `event_candidate_ids` can filter `events` directly via
                # `ix_events_sport_id` instead of joining on `Sport.key ILIKE`.
                sport_id_rows = (
                    await db.execute(
                        select(Sport.id).where(Sport.key.ilike(f"%{sport_filter}%"))
                    )
                ).scalars().all()
                matching_sport_ids = list(sport_id_rows)
                if not matching_sport_ids:
                    return []
                if len(matching_sport_ids) > _EVENT_SPORT_ID_INDEX_CAP:
                    # Large multi-league/tournament families (tennis, soccer,
                    # basketball) span dozens of sport_ids and tens of thousands
                    # of historical rows; keep Postgres on
                    # `ix_events_status_commence` instead of `ix_events_sport_id`.
                    candidate_conditions.append(
                        (Event.sport_id + 0).in_(matching_sport_ids)
                    )
                else:
                    candidate_conditions.append(Event.sport_id.in_(matching_sport_ids))
            else:
                candidate_conditions.append(Sport.key.ilike(f"%{sport_filter}%"))

        # Push static tags to SQL via GIN containment index (@>)
        # Only for tags that don't change after event creation (sport, league, tier, etc.)
        if static_tag_filter:
            from app.utils.jsonb_containment import jsonb_contains

            candidate_conditions.append(
                jsonb_contains(Event.event_tags, static_tag_filter)
            )

        query = (
            select(Event)
            .join(Sport, Event.sport_id == Sport.id)
            .options(selectinload(Event.sport))
            # #1480: THE BOX SCORE STAYS IN THE DATABASE, as it does for the live
            # poll since #9047. This read hands back up to 500 candidate rows on
            # every Sports/Discover miss and on every My Teams build, and the
            # asyncpg dialect json-decodes every JSONB value on every row at fetch
            # time, on the event loop. Nothing on this path reads `box_score_data`:
            # the cards, the scoring, the twin fold and the two snapshot reads use
            # the other columns, all still selected. `raiseload` so a future reader
            # fails by name instead of lazy-loading inside the async session.
            # Pinned by `test_feed_candidate_unread_columns_1480.py`.
            .options(defer(Event.box_score_data, raiseload=True))
            .where(*candidate_conditions)
        )

        # For my_teams_only, push team filtering to SQL so we don't miss events
        # beyond the safety cap (the 7-day window can have 1000+ events across
        # all sports, but only ~20-40 involve the user's teams).
        if my_teams_only:
            team_conditions = []
            user_team_ids_list = (
                list(set(ctx.team_relations.keys())) if ctx.team_relations else []
            )
            if user_team_ids_list:
                team_conditions.append(Event.home_team_id.in_(user_team_ids_list))
                team_conditions.append(Event.away_team_id.in_(user_team_ids_list))
            if my_team_names:
                for tn in dict.fromkeys(my_team_names):
                    escaped = (
                        tn.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
                    )
                    name_cond = or_(
                        Event.home_team_name.ilike(f"%{escaped}%"),
                        Event.away_team_name.ilike(f"%{escaped}%"),
                    )
                    if my_team_sport_keys is not None:
                        allowed_keys = my_team_sport_keys.get(tn)
                        sport_cond = _sport_key_compatible_sql(allowed_keys)
                        if sport_cond is None:
                            continue
                        team_conditions.append(and_(name_cond, sport_cond))
                    else:
                        team_conditions.append(name_cond)
            if team_conditions:
                query = query.where(or_(*team_conditions))
            else:
                # No teams → nothing to show
                return []
            # Restrict to Tier 1+2 sports — prevents false positives from name
            # collisions with Tier 3 sports (e.g., "Boston" matching Boston College
            # hockey, Boston Breach esports, Boston River soccer). BR42/BR43.
            query = query.where(Sport.key.in_(MY_STUFF_ALLOWED_SPORT_KEYS))

            # #2213 — collapse duplicate rows for one fixture, exactly as the
            # Discover/Sports pool has since #2065.
            #
            # This branch never had it. The `else:` arm below routes through
            # `event_candidate_ids`, which collapses duplicates AND quotas the tiers;
            # My Stuff took this arm and got neither. So the surface Alex actually
            # opens was the one surface with no duplicate guard, and on 2026-08-25 it
            # rendered "Live Now (2)" for a single Red Sox–Marlins game as two cards
            # printing different probabilities (57/43 from the ESPN/odds row,
            # 50/50 from the StatPal row).
            #
            # Only the collapse is reused, not the quotas — see
            # `deduplicated_event_ids` for why a 200/150/150 split on a 40-row pool
            # would be a cut that either never binds or drops one of Alex's games.
            #
            # The `where` clauses have to be re-derived rather than read back off
            # `query`: they carry the team filter and the sport allowlist added just
            # above, and a collapse computed over a wider pool would pick a survivor
            # this request cannot see.
            my_stuff_conditions = [
                *candidate_conditions,
                or_(*team_conditions),
                Sport.key.in_(MY_STUFF_ALLOWED_SPORT_KEYS),
            ]
            query = query.where(
                Event.id.in_(deduplicated_event_ids(my_stuff_conditions))
            )
            query = query.limit(200)  # Safety cap (user's teams only)
        else:
            # #2065: one ORDER BY + one LIMIT 500 across all three status tiers let a
            # single tier — and a single SPORT — starve every other one. On
            # 2026-08-21 it did: 2,911 live `esports` rows resolving to TEN distinct
            # matchups (mean 291 copies each, zero singletons) took 488 of the 500
            # slots, so ZERO scheduled and ZERO finished events were admitted and the
            # feed served one real game, twice.
            #
            # Admit ids through an exact-duplicate collapse followed by per-tier
            # quotas instead. Same total budget (500), same within-tier ordering; the
            # fix is how the budget is DIVIDED. Still one round trip — the pass is an
            # inlined subquery, not a second execute.
            query = query.where(
                Event.id.in_(
                    event_candidate_ids(
                        candidate_conditions, MARQUEE_UPCOMING_SPORT_KEYS
                    )
                )
            )
            # Retained so ordering downstream of this function is unchanged, and as a
            # belt-and-braces bound if the quotas are ever edited to sum higher.
            query = query.order_by(
                case(
                    # Q438/CERT-1924: live AND started. This tiering is the feed's
                    # own (finished ranks ABOVE upcoming here, unlike the rails), so
                    # only the first branch is shared — but it is the branch that
                    # decides whether a game nobody has kicked off yet enters the
                    # candidate pool as though it were in progress.
                    (started_live(now), 0),
                    # live/048 — `suspended` rides with the finished tier, not with
                    # the `else_` that holds `scheduled`. Tier 2 is sorted by
                    # commence_time DESC over rows whose times are in the FUTURE, so
                    # a suspended row (commence_time in the past, by construction)
                    # would have sorted to the very bottom of it and been the first
                    # thing the candidate budget cut. Same tier as the Final it
                    # replaced, so the budget treats it the same way.
                    (
                        Event.status.in_(["completed", "closed", EVENT_SUSPENDED]),
                        1,
                    ),
                    else_=2,
                ),
                Event.commence_time.desc(),
            )
            query = query.limit(EVENT_CANDIDATE_BUDGET)  # Safety cap (all events)

        if price_refresh_events is None:
            result = await db.execute(query)
            events = result.scalars().all()
            _mark_event_stage("query")
        else:
            # Already-painted exact identities, freshly loaded/folded by price-cards.
            # No candidate pool, pagination, ranking or response cache is traversed.
            events = list(price_refresh_events)

        if not events:
            return []

        # ── ONE GAME, ONE CARD (#4100) ────────────────────────────────────────────
        #
        # Alex saw page one of `/sports` carry the same MLB game twice, five cards
        # apart, quoting two different probabilities and spelling the team's name
        # two ways ("St. Louis Cardinals" 24/76 with a score; "St.Louis Cardinals"
        # 38/62 with none). They are two `events` rows, each anchored to a different
        # provider's game id, which is why ruling 048 correctly refuses to merge them
        # in the registry. `app/utils/event_twin_fold.py` carries the full reasoning.
        #
        # The fold happens HERE, above everything, rather than at card assembly, so
        # that every stage below sees one row per fixture: the snapshot fallback, the
        # prematch prior read, scoring, diversity caps and the story caps all count
        # the fixture once. Folding at the end would leave a capped surface having
        # spent two of its slots on one game.
        #
        # `set_committed_value` is the union's delivery mechanism and is load-bearing:
        # it writes the merged venues onto the hydrated row WITHOUT marking it dirty,
        # so no later flush can persist a serve-time blend into `events`. A plain
        # attribute assignment would be a write waiting for a commit (gotcha #4's
        # neighbourhood), and threading the merged dict through the four downstream
        # readers by hand would give a card whose source list and whose probability
        # disagreed about which venues exist.
        # Gotcha #42, applied to a whole stage rather than one row: the fold is an
        # improvement to the page, never a precondition for having one. If anything
        # in it raises, the feed serves the unfolded candidate set — the bug Alex
        # reported — instead of serving nothing.
        _unified_feed = precomputed_unified_reads
        _proven_absorbed_by_canonical: dict[int, tuple[int, ...]] = {}
        three_way_books_by_event: dict[int, tuple[float, float]] = {}

        if _unified_feed is None and price_refresh_events is None:
            from app.utils.proven_duplicates import folded_card_numbers_batch
            from app.utils.unified_game_read import load_unified_game_reads

            _unified_feed = await load_unified_game_reads(
                db,
                events,
                sport_key=sport_filter,
                collapse_in_page=True,
                include_same_league_external=True,
                include_odds=True,
                fold_card_fn=folded_card_numbers_batch,
                fault_tolerant_external=True,
                fault_tolerant_odds=True,
                now=now,
            )
            events = _unified_feed.events
            if _unified_feed.fold_result.dropped_ids:
                logger.info(
                    "feed twin fold: %d duplicate event rows collapsed, %d cards gained "
                    "a venue (dropped=%s)",
                    _unified_feed.fold_result.folded_count,
                    len(_unified_feed.fold_result.merged_sources),
                    _unified_feed.fold_result.dropped_ids[:20],
                )
            _mark_event_stage("unified_read")
        if _unified_feed is not None:
            _proven_absorbed_by_canonical = {
                eid: read.absorbed_ids
                for eid, read in _unified_feed.by_id.items()
                if read.absorbed_ids
            }
            three_way_books_by_event = {
                eid: read.three_way_books
                for eid, read in _unified_feed.by_id.items()
                if read.three_way_books is not None
            }

        def _ev_blend_view(ev):
            if _unified_feed is None:
                return ev
            _read = _unified_feed.by_id.get(int(ev.id))
            return _read.blend_view if _read is not None else ev

        snapshot_fallbacks: dict[int, float] = {}
        events_needing_fallback = [] if price_refresh_events is not None else [
            e for e in events
            if _compute_aggregate_probability(_ev_blend_view(e)) is None
            and getattr(_ev_blend_view(e), "opening_home_probability", None) is None
            and not (
                (settled_hero := resolve_hero(_ev_blend_view(e))) is not None
                and settled_hero.source == "settled"
            )
        ]
        # #1480: both id sets below come from the candidates alone — after the twin
        # fold, before any per-reader suppression — so every reader of one candidate
        # set presents the same key. A followed-teams page is never shared.
        _share_inputs = share_inputs and not my_teams_only and price_refresh_events is None
        if events_needing_fallback:
            fallback_ids = [e.id for e in events_needing_fallback]
            from app.utils.feed_snapshot_fallback import (
                SNAPSHOT_FALLBACK_SHARED_NAMESPACE,
                read_snapshot_fallback_artifact,
                read_snapshot_fallbacks,
                snapshot_fallback_share_key,
            )

            if _share_inputs:
                _fallback_answer = await _pic.get_or_build(
                    SNAPSHOT_FALLBACK_SHARED_NAMESPACE,
                    snapshot_fallback_share_key(fallback_ids),
                    lambda: read_snapshot_fallback_artifact(db, fallback_ids, now=now),
                )
            else:
                _fallback_answer = await read_snapshot_fallbacks(db, fallback_ids, now=now)
            for event_id, home in _fallback_answer.items():
                snapshot_fallbacks[event_id] = round(float(home), 6)
            _mark_event_stage("fallbacks")

        # ── WHAT EACH PREDICTION MARKET SAID BEFORE THE MATCH (ux/1036 Tier A) ──
        #
        # Alex, on /sports "Just Happened" at phone width: "How come none of these
        # show pre-event probability?" The card had one grey "Opened 40/60" footnote
        # and nothing else, and that number is the SPORTSBOOK median — the only
        # writer of `Event.opening_*`. His ladder (#2747, given for the tennis hub
        # the same day and reused verbatim): Kalshi -> Polymarket -> books.
        #
        # The two upper rungs live only here, in the snapshot table. `captured_at <=
        # commence_time` is the whole guard: the same table holds the in-play and
        # post-settlement readings, and a settled market prices the winner at ~100%,
        # so an unfiltered "latest snapshot" would render the result back as a
        # forecast on every card.
        #
        # Restricted to settled events because a scheduled or live card does not
        # print this.
        #
        # 🔴 LAT-P222: the cutoff comes from the CALLER, not from a join. The first
        # shape of this read joined `win_prob_snapshots` back to `events` for
        # `commence_time` — a bound the planner cannot evaluate until it holds the
        # snapshot row, so it probed `events_pkey` 24,528 times to return 53 rows and
        # became 86% of this whole stage (935.9 ms of 1,088.2 ms, measured on a
        # production dyno 2026-09-04). Every one of those cutoffs is already on the
        # hydrated `Event` objects in `events`, ten lines up. `prematch_prior_binds`
        # reads them off in one pass; the statement then touches one table.
        #
        # Both shapes timed in ONE probe against ONE id list, four interleaved reps,
        # production dyno: **p50 1,126.9 ms -> 117.5 ms, 1,075,139 buffers -> 19,859,
        # and the same 53 rows**. Equivalence is a CI gate, not a claim:
        # `tests/integration/test_prematch_prior_lateral_equivalence_pg.py`.
        #
        # #6277 — the row's shape is defined once, beside the statement that
        # produced it (`read_prematch_priors`), so a member cannot be dropped here
        # without a test noticing.
        prematch_by_event: dict[int, dict[str, tuple]] = {}
        pm_binds = prematch_prior_binds(events)
        if pm_binds is not None:
            if _share_inputs:
                prematch_by_event = await _pic.get_or_build(
                    PREMATCH_PRIOR_SHARED_NAMESPACE,
                    prematch_prior_share_key(pm_binds),
                    lambda: read_prematch_priors(db, pm_binds),
                )
            else:
                prematch_by_event = await read_prematch_priors(db, pm_binds)
            # #13142: if a settled canonical event absorbed a tagged duplicate
            # holding pre-game Kalshi/Polymarket snapshots, fill any missing
            # source from the twin without mutating a shared cache dict.
            if _proven_absorbed_by_canonical:
                twin_ids: list[int] = []
                twin_cutoffs: list[datetime] = []
                twin_to_canonical: dict[int, int] = {}
                for _ev in events:
                    _abs_ids = _proven_absorbed_by_canonical.get(_ev.id)
                    if not _abs_ids:
                        continue
                    if getattr(_ev, "status", None) not in ("completed", "closed"):
                        continue
                    _cutoff = getattr(_ev, "commence_time", None)
                    if _cutoff is None:
                        continue
                    for _tid in _abs_ids:
                        twin_ids.append(_tid)
                        twin_cutoffs.append(_cutoff)
                        twin_to_canonical[_tid] = _ev.id
                if twin_ids:
                    try:
                        _twin_priors = await read_prematch_priors(
                            db,
                            {
                                "ids": twin_ids,
                                "cutoffs": twin_cutoffs,
                                "sources": list(pm_binds["sources"]),
                            },
                        )
                        if _twin_priors:
                            prematch_by_event = {
                                _k: dict(_v) for _k, _v in prematch_by_event.items()
                            }
                            for _tid, _srcs in _twin_priors.items():
                                _cid = twin_to_canonical.get(_tid)
                                if _cid is None:
                                    continue
                                _dest = prematch_by_event.setdefault(_cid, {})
                                for _src_name, _reading in _srcs.items():
                                    _dest.setdefault(_src_name, _reading)
                    except Exception:
                        logger.exception(
                            "feed proven-duplicate prematch prior merge failed"
                        )
            _mark_event_stage("prematch")

        # Score each event using aggregate probabilities from all available sources
        scored_items = []
        user_team_ids = set(ctx.team_relations.keys()) if my_teams_only else set()

        champ_probs = {} if price_refresh_events is not None else await _get_championship_probabilities(db)
        _mark_event_stage("champ_probs")

        from app.utils.feed_scoring import (
            apply_completed_freshness_decay,
            compute_base_score,
            format_event_data,
        )
        # #4541: calendar-declared marquee FIXTURES. Loaded once per build, exactly as
        # the concept pin loads its entries, and best-effort — an unreadable calendar
        # means no pin, never a broken feed.
        try:
            from app.utils.majors_calendar import (
                fixture_marquee_pinned,
                marquee_fixture_entries,
            )

            _marquee_fixtures = marquee_fixture_entries()
        except Exception:
            _marquee_fixtures = []

            def fixture_marquee_pinned(*_a, **_k):  # type: ignore[misc]
                return False


        from app.utils.draw_priced_winner import (
            resolve_three_way_probabilities as _resolve_three_way_probs,
            sport_prices_a_draw as _sport_prices_a_draw,
        )

    for event in events:
        try:
            if not my_teams_only and price_refresh_events is None:
                if (
                    event.status == "live"
                    and event.commence_time
                    and event.commence_time < now - timedelta(hours=8)
                ):
                    continue

            # my_teams_only: skip events that don't involve the user's teams
            if my_teams_only:
                # Try team_id matching first (fast, when IDs are linked)
                event_team_ids = {event.home_team_id, event.away_team_id} - {None}
                matched_by_id = bool(event_team_ids & user_team_ids)

                # Fall back to name matching (handles events without team_id links)
                matched_by_name = False
                if not matched_by_id and my_team_names:
                    home_name = event.home_team_name or ""
                    away_name = event.away_team_name or ""
                    event_sport_key = (
                        event.sport.key if getattr(event, "sport", None) else None
                    )
                    for team_name in my_team_names or []:
                        if my_team_sport_keys is not None:
                            allowed_keys = my_team_sport_keys.get(team_name)
                            if not allowed_keys or not any(
                                same_sport_same_gender(fk, event_sport_key)
                                for fk in allowed_keys
                            ):
                                continue
                        if _team_name_matches(team_name, home_name):
                            matched_by_name = True
                            break
                        if _team_name_matches(team_name, away_name):
                            matched_by_name = True
                            break

                if not matched_by_id and not matched_by_name:
                    continue

            _uread = (
                _unified_feed.by_id.get(int(event.id))
                if _unified_feed is not None
                else None
            )
            _ev_view = _uread.blend_view if _uread is not None else event

            _open_h = getattr(_ev_view, "opening_home_probability", None)
            _open_a = getattr(_ev_view, "opening_away_probability", None)
            opening_home_prob = float(_open_h) if _open_h else None
            opening_away_prob = float(_open_a) if _open_a else None
            # #12824 (226: A, Fable's item 4): an ESPN-only pregame number is a
            # model, not a market, so it is never measured against the opening
            # line ("odds shifted N% since open", the swing bonus).
            from app.utils.aggregation import pregame_blend_rests_on_espn_alone

            if pregame_blend_rests_on_espn_alone(_ev_view):
                opening_home_prob = opening_away_prob = None

            # Always compute aggregate from all available sources (ESPN, stat model,
            # Kalshi, Polymarket, sportsbook consensus). Falls back through tiers.
            current_home_prob = _compute_aggregate_probability(_ev_view)
            if current_home_prob is None:
                # #12824: removing an opening quote must not remove a verified
                # final. Use the same settled result as the card, never its
                # historical line, when ranking a finished game.
                final_hero = resolve_hero(_ev_view)
                if final_hero is not None and final_hero.source == "settled":
                    current_home_prob = final_hero.home_probability
            if current_home_prob is None and event.id in snapshot_fallbacks:
                current_home_prob = snapshot_fallbacks[event.id]
            current_away_prob = (
                round(1.0 - current_home_prob, 6) if current_home_prob is not None else None
            )
            if price_refresh_events is not None:
                # The displayed quote is the same authoritative folded hero as
                # detail. Opening-only/final-unresolved is not a current quote.
                from app.utils.draw_priced_winner import printable_away

                price_hero = resolve_hero(_ev_view)
                current_home_prob = None
                current_away_prob = None
                if price_hero is not None and price_hero.source in ("blend", "settled"):
                    current_home_prob = price_hero.home_probability
                    current_away_prob = price_hero.away_probability
                    if price_hero.source != "settled":
                        current_away_prob = printable_away(
                            current_away_prob, current_home_prob,
                            event.sport.key if event.sport else None,
                        )

            # Skip events without any probability data:
            # - Scheduled: StatPal-created events not yet matched to Odds API
            # - Completed/closed with no scores: no odds movement, no final score
            #   = terrible UX (empty chart, no data). These are typically niche
            #   sports where only StatPal has schedules but no odds coverage.
            if price_refresh_events is None and current_home_prob is None and event.status == "scheduled":
                continue
            # live/048 — `suspended` joins this skip, and admitting it to the
            # candidate query above is exactly why it has to. A row with no
            # probability AND no score has nothing to render in either state:
            # the finished version is an empty chart, the suspended version is a
            # badge saying no result was reported beside no score and no line,
            # which tells a reader nothing they did not know from the match
            # being absent. That is most of the 89% esports mass, and this is
            # where it stops — on having no data, not on being suspended.
            if (
                price_refresh_events is None
                and current_home_prob is None
                and event.status in ("completed", "closed", EVENT_SUSPENDED)
                and not event.home_score
                and not event.away_score
            ):
                continue

            # Track whether we have sportsbook-specific data or only aggregate
            has_sportsbook_odds = opening_home_prob is not None
            prob_source = (
                None
                if has_sportsbook_odds
                else ("aggregate" if current_home_prob is not None else None)
            )

            # Auto-detect preseason as exhibition from sport key when
            # llm_importance isn't set (ESPN doesn't sync preseason sport keys)
            importance = event.llm_importance
            if not importance or importance == "unknown":
                sport_key_str = event.sport.key if event.sport else ""
                if "preseason" in sport_key_str:
                    importance = "exhibition"

            # ── #5324 — THE CARD STOPS SAYING LIVE BEFORE ANYONE HAS SERVED ────
            #
            # `events.status` is a LATCH. `transition_event_statuses` promotes
            # `scheduled → live` when `commence_time <= now` and nothing ever
            # re-derives it, so when ESPN slides a start forward — which we
            # ingest correctly — the row keeps asserting `live` against its own
            # start time. ux/1198 caught it on a US Open semifinal: at 19:04Z
            # the row read `status=live, 0–0, period null, clock null` while its
            # own `commence_time` said 19:05Z and ESPN's order-of-play said
            # `upcoming`. Our tournament hub rendered the same match, the same
            # minute, as a normal scheduled card. Two of our surfaces
            # contradicted each other about whether a Slam semifinal was on.
            #
            # `served_event_status` is the rule that already exists for exactly
            # this ("a public surface may not print `live` before the start it
            # is derived from"), and `routes/events.py`, `teams.py`,
            # `league_futures.py`, `march_madness.py` and `futures.py` all go
            # through it. THIS MODULE NEVER IMPORTED IT — every card served the
            # raw column, so the one surface with no repair was the feed.
            #
            # Computed ONCE and handed to the consumers that DESCRIBE the row to
            # a reader. Deliberately NOT handed to:
            #   * `compute_highlight` — it takes `commence_time` and already
            #     enforces the same invariant itself (`flags.is_live = status ==
            #     "live" and live_start_satisfied(...)`). It is also the SCORING
            #     input, and re-deriving a score from a repaired status would
            #     move rankings for a display fix (ruling 021 — share the
            #     decision, not the ingredient).
            #   * the `event_status=` snapshot filters below, which are data
            #     selection, not description, and whose numbers must not move.
            #
            # Terminal statuses are untouched: the helper only ever rewrites
            # `live`, and only when this row's own start is still ahead of us.
            served_status = served_event_status(
                event.status, event.commence_time, now
            )

            highlight_result = compute_highlight(
                status=event.status,
                commence_time=event.commence_time,
                sport_key=event.sport.key if event.sport else None,
                current_home_prob=current_home_prob,
                current_away_prob=current_away_prob,
                current_home_spread=(
                    float(event.opening_home_spread) if event.opening_home_spread else None
                ),
                current_over_under=(
                    float(event.opening_over_under) if event.opening_over_under else None
                ),
                opening_home_prob=opening_home_prob,
                opening_away_prob=opening_away_prob,
                opening_home_spread=(
                    float(event.opening_home_spread) if event.opening_home_spread else None
                ),
                opening_over_under=(
                    float(event.opening_over_under) if event.opening_over_under else None
                ),
                opening_favorite=event.opening_favorite,
                now=now,
                home_team_name=event.home_team_name,
                away_team_name=event.away_team_name,
                importance=importance,
                end_time=event.statpal_end_time,
                completed_at=event.completed_at,
                period=event.period,
                # #4580 — the scoreboard, so a sentence that names the field can
                # check it. This is the page-one path the opener was served on.
                home_score=event.home_score,
                away_score=event.away_score,
                # #10561 — and its own observation stamp, so the pill may say
                # "Upset brewing" only about a score read in the last five
                # minutes. `getattr` because the price-card path hands a
                # `FoldedBlendView`, which forwards these to the row.
                score_source=getattr(event, "score_source", None),
                score_observed_at=getattr(event, "score_observed_at", None),
            )

            sport_key = event.sport.key if event.sport else None
            _event_tags = event.event_tags or []

            _source_count = (
                len(_ev_view.win_probability_sources)
                if _ev_view.win_probability_sources
                else 0
            )
            _game_progress, _ = parse_game_progress(event.period, sport_key)

            base_score, extra_reasons = compute_base_score(
                highlight_score=highlight_result.score,
                highlight_reasons=highlight_result.reasons,
                home_champ_prob=(
                    champ_probs.get(event.home_team_id, 0) if event.home_team_id else 0
                ),
                away_champ_prob=(
                    champ_probs.get(event.away_team_id, 0) if event.away_team_id else 0
                ),
                sport_key=sport_key,
                now=now,
                event_tags=_event_tags,
                event_status=event.status,
                raw_ei=float(event.raw_ei) if event.raw_ei else None,
                get_season_multiplier_fn=get_season_multiplier,
                get_league_tier_fn=get_league_tier,
                home_score=event.home_score,
                away_score=event.away_score,
                source_count=_source_count,
                game_progress=_game_progress,
                ei_metadata=event.ei_metadata,
            )
            highlight_result.reasons = extra_reasons

            # Apply personalization multiplier. The two token derivations take the
            # same name and category, and the semantic one is a filter over the
            # feature one — so derive it once and hand it down (LAT-P224).
            _pers_item_name = f"{event.away_team_name} vs {event.home_team_name}"
            _pers_category = _personalization_category_from_sport_key(sport_key)
            _pers_feature_tokens = _discover_feature_tokens(
                item_name=_pers_item_name,
                category=_pers_category,
                item_type="event",
            )
            _pers_all_tokens = list(_pers_feature_tokens) + list(
                _discover_semantic_tokens(
                    item_name=_pers_item_name,
                    category=_pers_category,
                    item_type="event",
                    feature_tokens=_pers_feature_tokens,
                )
            )
            # Personalization, admission gating, and final freshness decay run
            # in the unified pass below so shared-cache hits and direct builds
            # evaluate the exact same gate (#11931 / #3484).
            personalized_score = min(98, int(base_score))
            admission_score = float(base_score)
            _rank_score = float(base_score)
            _display_score, _rank_score, _staleness_reasons = (
                apply_completed_freshness_decay(
                    display_score=personalized_score,
                    rank_score=_rank_score,
                    event_status=event.status,
                    hours_since_finish=highlight_result.hours_since_finish,
                )
            )
            if _staleness_reasons:
                highlight_result.reasons = (
                    list(highlight_result.reasons) + _staleness_reasons
                )

            # #13131: resolve three-way probabilities for draw-priced sports
            # BEFORE composing the live claim / reason so the card's printed
            # percentages and its headline/reason sentence always read the exact
            # same numbers (and a card with no 3-way books emits no orphan chance).
            _card_home_prob = current_home_prob
            _card_away_prob = current_away_prob
            _card_draw_prob: float | None = None
            _sport_key_for_card = event.sport.key if event.sport else ""
            _books_t3 = three_way_books_by_event.get(int(event.id))
            if (
                _card_home_prob is None
                and served_status == "live"
                and _books_t3 is not None
            ):
                _card_home_prob = round(float(_books_t3[0]), 6)
                _card_away_prob = round(1.0 - _card_home_prob, 6)
            if _sport_prices_a_draw(_sport_key_for_card) and event.status not in (
                "completed",
                "closed",
            ):
                if _books_t3 is not None:
                    _bh, _ba = _books_t3
                elif served_status == "scheduled":
                    _bh, _ba = opening_home_prob, opening_away_prob
                else:
                    _bh, _ba = None, None
                _card_3 = _resolve_three_way_probs(
                    _card_home_prob,
                    books_home=_bh,
                    books_away=_ba,
                    sport_key=_sport_key_for_card,
                )
                if _card_3 is not None:
                    _card_home_prob, _card_away_prob, _card_draw_prob = _card_3
                else:
                    _card_home_prob = None
                    _card_away_prob = None
                    _card_draw_prob = None

            # T10-1 (#5439) — the one claim this live card is entitled to make,
            # composed once and used twice: as the `reason` sentence (inside
            # `generate_event_reason`, which calls the same composer) and as the
            # `headline` the web caption chain actually renders. None on every
            # non-live card and on any live card whose evidence supports nothing.
            #
            # #12279 — and its current percent is the one the card prints. The
            # serializer below rounds this same pair once, as a duel, into
            # `current_odds.*_rendered_percent`; the sentence used to round its
            # own side alone, which is one point higher on a trailing side that
            # sits on a half-percent (0.335: card 33, sentence 34).
            if (
                _card_home_prob is not None
                and _card_away_prob is not None
                and _card_draw_prob is not None
            ):
                from app.utils.draw_priced_winner import rendered_three_way_percents

                _hp3, _dp3, _ap3 = rendered_three_way_percents(
                    _card_home_prob, _card_draw_prob, _card_away_prob
                )
                _live_percents = {"home": _hp3, "away": _ap3}
            else:
                _live_percents = (
                    duel_percents_by_side(
                        away_probability=_card_away_prob,
                        home_probability=_card_home_prob,
                    )
                    if _card_home_prob is not None
                    else None
                )
            _live_claim = compose_live_claim(
                home_team=event.home_team_name,
                away_team=event.away_team_name,
                # #5324 — this composer has no `commence_time`, so it cannot
                # enforce the invariant itself; it must be handed a status that
                # already has. Its whole contract is "the one claim this LIVE
                # card may make", and a match nobody has served in may make none.
                status=served_status,
                home_probability=_card_home_prob,
                away_probability=_card_away_prob,
                opening_home_prob=opening_home_prob,
                home_score=event.home_score,
                away_score=event.away_score,
                # #6238 — a caption that names the away side quotes the board's
                # own away price, not `1 − home`, which on a draw-priced sport
                # is "the home team does not win" (the served duel withholds
                # exactly this number; the sentence was still saying it).
                sport=_sport_key_for_card,
                opening_away_prob=opening_away_prob,
                # #10561 — "leading" is present tense: the event's own score
                # observation, judged against this request's one clock.
                score_source=getattr(event, "score_source", None),
                score_observed_at=getattr(event, "score_observed_at", None),
                now=now,
                live_percents=_live_percents,
            )

            # #6181 — THE PRE-MATCH ROW AND THE SENTENCE UNDER IT ARE ONE ANSWER.
            #
            # Resolved here, from the same inputs and through the same two pure
            # functions the serializer below uses for `prematch_odds`, so the
            # settled card's row and its result line cannot state two different
            # pre-game numbers for one team. The serializer is left resolving its
            # own — the contract that matters is on the SERVED payload (the
            # sentence's percent equals the card's rendered percent), and that is
            # what the guard asserts, rather than an internal that a later
            # refactor could satisfy while the payload drifts.
            _prematch_reading = resolve_prematch_reading(
                by_source=prematch_by_event.get(event.id),
                books_home=opening_home_prob,
                books_away=opening_away_prob,
                # #7514 — the same sport the caption above is already given, for
                # the same reason: this row and that sentence are one answer
                # (#6181), so they have to agree about which away figure is a
                # real price rather than `1 - home`.
                sport=event.sport.key if event.sport else "",
            )
            _prematch_percents = (
                duel_percents_by_side(
                    away_probability=_prematch_reading["away_probability"],
                    home_probability=_prematch_reading["home_probability"],
                )
                if _prematch_reading is not None
                else None
            )

            # Generate reason text
            reason = generate_event_reason(
                home_team=event.home_team_name,
                away_team=event.away_team_name,
                # #5324 — the card's sentence. Same argument as the claim above.
                status=served_status,
                highlight_reasons=highlight_result.reasons,
                home_probability=_card_home_prob,
                away_probability=_card_away_prob,
                opening_home_prob=opening_home_prob,
                home_score=event.home_score,
                away_score=event.away_score,
                event_tags=_event_tags,
                prematch_percents=_prematch_percents,
                # #6238 — same two arguments as the claim above; this call
                # composes the same sentence for the `reason` field.
                sport=event.sport.key if event.sport else "",
                opening_away_prob=opening_away_prob,
                # #10561 — same provenance and clock as the claim above, or
                # `reason` and `headline` could disagree about one card.
                score_source=getattr(event, "score_source", None),
                score_observed_at=getattr(event, "score_observed_at", None),
                now=now,
                # #12279 — same printed percents as the claim above.
                live_percents=_live_percents,
            )

            # Compute event_tags on-the-fly (fresh, not stale persisted)
            inline_tags = compute_event_tags(
                sport_key=event.sport.key if event.sport else "",
                # #5324 — it takes `commence_time` but does not enforce on it,
                # so it emitted `status:live` on a row whose start was still
                # ahead. The tag travels in the payload beside the repaired
                # `status`; leaving it raw is how one response contradicts
                # itself.
                status=served_status,
                commence_time=event.commence_time,
                llm_importance=importance,
                llm_gender=getattr(event, "llm_gender", None),
                llm_level=getattr(event, "llm_level", None),
                llm_league=getattr(event, "llm_league", None),
                raw_ei=float(event.raw_ei) if event.raw_ei else None,
                broadcast_info=getattr(event, "broadcast_info", None),
                highlight_result=highlight_result,
            )

            if tag_filter:
                if not all(t in inline_tags for t in tag_filter):
                    continue

            ended_at = (
                finished_event_end_time(event)
                if event.status in ("completed", "closed")
                else None
            )
            hero_inputs: list[tuple[str, float]] = []
            hero_method: list[str] = []
            card_hero = resolve_hero(
                _ev_view, source_inputs=hero_inputs, source_method=hero_method,
            )
            if card_hero is not None and card_hero.source == "settled":
                _card_home_prob = current_home_prob
                _card_away_prob = current_away_prob
                _card_draw_prob = None

            event_data = format_event_data(
                event_id=event.id,
                external_id=event.external_id,
                sport_key=sport_key,
                sport_name=event.sport.name if event.sport else None,
                home_team=event.home_team_name,
                away_team=event.away_team_name,
                commence_time=event.commence_time,
                # #5324 — THE CARD'S OWN `status`, and the reader's LIVE chip.
                # `frontend/app/events/[id]/page.tsx` derives `isLive` from this
                # field; every other surface already hands it the repaired one.
                status=served_status,
                home_score=event.home_score,
                away_score=event.away_score,
                current_home_prob=_card_home_prob,
                current_away_prob=_card_away_prob,
                current_draw_prob=_card_draw_prob,
                opening_home_prob=opening_home_prob,
                opening_away_prob=opening_away_prob,
                opening_favorite=event.opening_favorite,
                win_probability_sources=_ev_view.win_probability_sources,
                prob_source=prob_source,
                game_clock=getattr(event, "game_clock", None),
                period=event.period,
                broadcast_info=getattr(event, "broadcast_info", None),
                highlight_label=get_highlight_label(highlight_result),
                raw_ei=float(event.raw_ei) if event.raw_ei else None,
                inline_tags=inline_tags,
                ended_at=ended_at,
                # #8954 / #8841 — the STORED tags, where the start-placeholder mark
                # lives; `inline_tags` above are recomputed and never carry it.
                stored_tags=event.event_tags,
                # #10880 — where the stored start came from, read only from
                # loaded state and through the price door's FoldedBlendView
                # (see `loaded_commence_time_source`).
                commence_time_source=loaded_commence_time_source(event),
                prematch_by_source=prematch_by_event.get(event.id),
                # #4971 / D136 rung 3 — the card carries the one number, resolved
                # by the same cascade the event page calls. `event` and not a
                # re-read: the twin fold above already merged `win_probability_sources`
                # onto this row, so the blend arm sees the folded sources exactly
                # as `current_home_prob` did, and the settled and opening arms are
                # fold-invariant by construction (they read status/scores/openings,
                # which the fold does not touch).
                hero=card_hero,
                bookmaker_count=(
                    _uread.bookmaker_count if _uread is not None else None
                ),
            )
            # #12581: the feed carries the exact headline trace, including
            # the folded inputs and their original price-read clocks. The
            # fresh price-card route uses this same projection.
            from app.utils.draw_priced_winner import printable_away
            from app.utils.source_mark import headline_source_marks

            _card_effective_hero = (
                None
                if (
                    card_hero is not None
                    and card_hero.source != "settled"
                    and event_data.get("hero_probability") is None
                )
                else card_hero
            )
            away_available = (
                _card_effective_hero is not None
                and (
                    _card_effective_hero.source == "settled"
                    or event_data.get("hero_probability_draw") is not None
                    or printable_away(
                        _card_effective_hero.away_probability,
                        _card_effective_hero.home_probability,
                        sport_key,
                    ) is not None
                )
            )
            _card_three_way = (
                (_card_home_prob, _card_away_prob, _card_draw_prob)
                if (
                    _card_home_prob is not None
                    and _card_away_prob is not None
                    and _card_draw_prob is not None
                )
                else None
            )
            event_data["source_mark"], event_data["away_source_mark"] = headline_source_marks(
                _ev_view, _card_effective_hero, hero_inputs,
                method=hero_method[0] if hero_method else None,
                away_available=away_available,
                three_way_probs=_card_three_way,
                books_three_way=_books_t3,
            )
            # #10582: score provenance belongs to the scoreboard, not the blend.
            # The same projection serves cached feed and fresh price-card reads.
            if isinstance(getattr(event, "score_observed_at", None), datetime):
                event_data.update(score_observation_fields(event))
            event_data.update(
                score_source_unavailable_fields(
                    event,
                    sport_key=sport_key,
                    status=served_status,
                    payload=event_data,
                )
            )
            event_data["temporal_badge"] = _compute_temporal_badge(
                # #5324 — this one takes NO `commence_time` at all, so `live`
                # in, "Live" badge out, unconditionally. It is the second of the
                # two live assertions a Discover card makes.
                status=served_status,
                now=now,
            )
            event_data["sport_label"] = _get_sport_label(sport_key)
            # ux/1052 item 5: a tennis card showed initials because the payload
            # carried no face, not because the renderer refused to draw one.
            # Individual sports only, resolved from the pinned-and-verified
            # tournament register — never from a name lookup, which returns the
            # wrong person with a photo at HTTP 200 (17 of 378 measured), and
            # never from the browser (#1600: ~600 failed requests on one draw).
            # All four keys are served even when all four are null; see the
            # helper for why absence and "no photo" must not look alike.
            event_data.update(
                participant_images_for_event(
                    home_team=event.home_team_name,
                    away_team=event.away_team_name,
                    sport_key=sport_key,
                )
            )
            # #490: confidence signal (1-3 bars) for game cards — driven by how
            # many win-prob sources priced the game and whether the line moved
            # off open. Volume isn't a game-card signal, so it's omitted.
            # L2-172: also record the two calibration-ready signals (not scored
            # yet) — cross-source agreement from the win-prob source spread, and
            # whether a closing line has landed on the event.
            _event_conf = confidence_signal(
                source_count=_source_count,
                has_recent_movement=(
                    current_home_prob is not None
                    and opening_home_prob is not None
                    and abs(current_home_prob - opening_home_prob) > 0.001
                ),
                sources_agree=cross_source_agreement(
                    _numeric_source_probs(_ev_view.win_probability_sources)
                ),
                has_closing_line=(
                    getattr(event, "closing_home_probability", None) is not None
                ),
            )
            if _event_conf:
                event_data["confidence_tier"] = _event_conf["tier"]
                event_data["confidence_score"] = _event_conf["score"]
                if _event_conf.get("signals"):
                    event_data["confidence_signals"] = _event_conf["signals"]

            sort_time = event.commence_time.timestamp()
            if event.status == "live":
                sort_time = now.timestamp() + 86400

            item = {
                "type": "event",
                "score": _display_score,
                # De-saturated ORDERING score (#141/Item 1): the uncapped
                # base*multiplier so events share one sort scale with de-saturated
                # futures, but never below the display floor (respects the "Nah"
                # championship override at 35). compute_base_score does not clamp at
                # 98, so this genuinely de-saturates line-move / high-EI events too.
                # Both are computed together above the reason text, where the
                # completed-game freshness decay scales them by one shared factor.
                "_rank_score": _rank_score,
                # #1927 (Brief24A) — the ELIGIBILITY reading, carried past the
                # gate so Discover's editorial chain can ask "is this game
                # exceptional?" of the same number the gate read
                # (`_discover_admission_score`: rank-only negatives out, every
                # positive term in) instead of the penalised display score.
                # Read by `_discover_event_excitement_score`; private, scrubbed
                # with every other `_` key before the payload is published.
                "_admission_score": admission_score,
                "reason": reason,
                # T10-1 (#5439) resolves #4596 HERE, through claim selection.
                #
                # `feedContextSnippet` (frontend/components/discover/utils.ts)
                # reads `item.headline || item.reason` on an unsettled card, so
                # on a live card the caption line has always been the same
                # bucket label the pill is already showing — measured at 11 of
                # 11 live cards on #4596's census — and the specific sentence in
                # `reason` was never rendered at all.
                #
                # NOT the blanket `reason || headline` flip that #4596 costed
                # out: its census found that would improve 2 cards, probably
                # improve 4 and make 3 flatter, because "Virtually even" and
                # "Coin flip" are synonyms and the pill is the punchier of the
                # two. The caption takes the sentence only when the sentence is
                # a supported CLAIM, which is the case where it carries a number
                # or names a side; every other card keeps the label it has.
                #
                # The pill is untouched: `data.highlight.label` is still
                # `get_highlight_label`, so the card reads as label + sentence
                # (#4596's option 1, "merge rather than choose") using the two
                # fields the payload already has — no migration, per the ship.
                "headline": (
                    _live_claim.sentence
                    if _live_claim is not None
                    else get_highlight_label(highlight_result)
                ),
                "data": event_data,
                "_sort_time": sort_time,
                # #10561 — the ranking bucket, kept from before the score-age
                # gate. The pill (`data.highlight.label`) now says "Odds moved"
                # instead of "Upset brewing" when the score is expired or
                # unattributed; the demotion predicate keys on "upset" in the
                # label, so reading the pill would have demoted those cards for
                # a wording fix. Underscore-private: scrubbed before publishing.
                "_highlight_rank_label": get_highlight_label(
                    highlight_result, for_ranking=True
                ),
            }
            # #12279 — which current percent the sentence above states, and whose.
            # The web card repaints its number when a venue moves (#10090's
            # preview) before the next read brings a sentence for that number;
            # this lets it hide a sentence that no longer states the number on
            # the card instead of printing two numbers for one team. Absent when
            # the sentence states no current percent.
            if _live_claim is not None and _live_claim.stated_side is not None:
                item["live_claim_percent"] = {
                    "side": _live_claim.stated_side,
                    "percent": _live_claim.stated_percent,
                }

            # #4541: a marquee GAME leads the tab on its OCCASION, not on its drama.
            #
            # Everything above this line scores an event on what is happening inside
            # it — closeness, upsets, swings, lead changes. That model has no term for
            # how much the fixture MATTERS, so the NFL season opener (tier 1, primetime,
            # national TV, twenty sportsbooks) scored 66 against 98 for a routine
            # Tuesday MLB game whose only distinction was being a coin flip, and sat at
            # rank 30 seven minutes after kickoff.
            #
            # A pin rather than a score boost, deliberately: the drama stack tops out
            # near the 98 display cap, so any additive term large enough to guarantee
            # the lead would have to be large enough to distort everything it touches.
            # A pin guarantees the position and changes no score at all — `compose_lead`
            # emits `pinned + games + tail`, and it already anticipated this case
            # ("A marquee that is itself an eligible game is already leading").
            #
            # Curated, not inferred. The alternatives measured tonight both fail: the
            # `timing:national_tv` tag is coverage-biased (only MLB/NFL/MLS/UCL carry
            # broadcast_info at all — tennis and MMA carry none), and `timing:primetime`
            # is any 19:00-23:59 ET start, which is most of the slate.
            if fixture_marquee_pinned(
                sport_key, event.commence_time, now, entries=_marquee_fixtures
            ):
                item[MARQUEE_PIN_KEY] = True

            item["_event_pers_inputs"] = {
                "event_id": int(event.id),
                "event_status": str(event.status) if event.status is not None else "",
                "hours_since_finish": (
                    float(highlight_result.hours_since_finish)
                    if highlight_result.hours_since_finish is not None
                    else None
                ),
                "base_score": (
                    base_score
                    if type(base_score) in (int, float)
                    else float(base_score)
                ),
                "importance": str(importance) if importance is not None else None,
                "sport_key": str(sport_key) if sport_key is not None else None,
                "home_team_id": (
                    int(event.home_team_id)
                    if event.home_team_id is not None
                    else None
                ),
                "away_team_id": (
                    int(event.away_team_id)
                    if event.away_team_id is not None
                    else None
                ),
                "home_score": (
                    int(event.home_score)
                    if event.home_score is not None
                    else None
                ),
                "away_score": (
                    int(event.away_score)
                    if event.away_score is not None
                    else None
                ),
                "feature_tokens": [str(t) for t in _pers_all_tokens],
            }

            scored_items.append(item)
        except Exception as _score_err:
            # One malformed event (e.g. a dup row with bad data) must never
            # wipe the entire event feed — skip it and keep the rest (#1091).
            logger.warning(
                "Feed: skipping event %s — scoring error: %s",
                getattr(event, "id", "?"),
                _score_err,
            )
            continue

    if not _from_shared_cache:
        # #11295 — the sportsbooks' projected final, read once for the cards built
        # above (see `card_projected_pair`). After the loop, so only cards that were
        # admitted are read. `projection_budget_s` is the request budget still left
        # (the events stage passes it), so the optional read is bounded inside it.
        # Reuse owner-scoped snapshots already loaded by `load_unified_game_reads`
        # so the feed build never executes `latest_odds_per_bookmaker_query` twice.
        from app.utils.unified_game_read import UnifiedGameReadBatch

        _preloaded_card_snaps: dict[int, list] | None = None
        if (
            isinstance(_unified_feed, UnifiedGameReadBatch)
            and _unified_feed.odds_resolved
            and _unified_feed.odds_complete
        ):
            _preloaded_card_snaps = {
                eid: [
                    s
                    for s in read.latest_raw_snapshots
                    if getattr(s, "event_id", None) == eid
                ]
                for eid, read in _unified_feed.by_id.items()
            }
        await _attach_card_projected_pairs(
            db,
            scored_items,
            events,
            remaining_s=projection_budget_s() if projection_budget_s else None,
            preloaded_snapshots_by_event=_preloaded_card_snaps,
        )
        # #11296 — a finished card's pregame projection, by the same served status,
        # so no card carries both pairs, under its own bound inside what is left
        # AFTER the pair read (see `_attach_pregame_projections`).
        await _attach_pregame_projections(
            db,
            scored_items,
            events,
            remaining_s=projection_budget_s() if projection_budget_s else None,
        )
        _expunge_feed_orm_rows(db, events)
        _mark_event_stage("projections")

    if _defer_pers:
        return scored_items

    from app.utils.feed_scoring import apply_completed_freshness_decay

    _personalized_events: list[dict] = []
    for item in scored_items:
        try:
            p_in = item.pop("_event_pers_inputs", None)
            if p_in is None:
                _personalized_events.append(item)
                continue
            item["_home_team_id"] = p_in.get("home_team_id")
            item["_away_team_id"] = p_in.get("away_team_id")

            event_id = p_in["event_id"]
            event_status = p_in["event_status"]
            if not my_teams_only and price_refresh_events is None and not sports_mode:
                if event_id in ctx.recent_dismissed_event_ids:
                    continue
                if event_id in ctx.recent_seen_event_ids and event_status != "live":
                    continue

            base_score = p_in["base_score"]
            sport_key = p_in["sport_key"]
            p_result = compute_event_multiplier(
                ctx=ctx,
                home_team_id=p_in["home_team_id"],
                away_team_id=p_in["away_team_id"],
                sport_key=sport_key,
                event_id=event_id,
                home_score=p_in["home_score"],
                away_score=p_in["away_score"],
                feature_tokens=p_in["feature_tokens"],
            )
            personalized_score = min(98, int(base_score * p_result.multiplier))
            if (
                p_result.sport_nah
                and not my_teams_only
                and not p_result.has_standing_team_relationship
                and p_in["importance"] in ("championship", "playoff")
            ):
                personalized_score = max(personalized_score, 35)

            is_low_affinity = any("sport_suppress" in r for r in p_result.reasons)
            if is_low_affinity and not my_teams_only:
                min_score = 55
            elif my_teams_only:
                min_score = 0
            elif p_result.is_personalized and p_result.multiplier >= 1.0:
                min_score = 10
            else:
                min_score = 30

            admission_score = _discover_admission_score(base_score, p_result)
            if price_refresh_events is None and admission_score < min_score:
                continue

            _rank_score = max(
                float(personalized_score), base_score * p_result.multiplier
            )
            _display_score, _rank_score, _ = apply_completed_freshness_decay(
                display_score=personalized_score,
                rank_score=_rank_score,
                event_status=event_status,
                hours_since_finish=p_in["hours_since_finish"],
            )

            item["score"] = _display_score
            item["_rank_score"] = _rank_score
            item["_admission_score"] = admission_score

            personalization_trace = _build_personalization_trace(
                ctx=ctx,
                item_type="event",
                category=_personalization_category_from_sport_key(sport_key),
                base_score=base_score,
                final_score=personalized_score,
                p_result=p_result,
            )
            if personalization_trace:
                item["personalization_trace"] = personalization_trace
            else:
                item.pop("personalization_trace", None)

            if p_result.is_personalized:
                item["personalized"] = True
                item["base_score"] = base_score
                item["multiplier"] = round(p_result.multiplier, 2)
                item["personalization_reasons"] = p_result.reasons
            else:
                item.pop("personalized", None)
                item.pop("base_score", None)
                item.pop("multiplier", None)
                item.pop("personalization_reasons", None)

            _personalized_events.append(item)
        except Exception as _pers_err:
            logger.warning(
                "Feed: skipping event %s — personalization error: %s",
                (item.get("data") or {}).get("id", "?"),
                _pers_err,
            )
            continue

    scored_items = _personalized_events
    return scored_items


def _expunge_feed_orm_rows(db: Any, rows: Any) -> None:
    """Release loaded ORM rows from an ``AsyncSession`` identity map (#14137)."""
    if not isinstance(db, AsyncSession):
        return
    for row in rows:
        # Rows that are already detached or non-ORM test doubles raise on expunge; skip cleanly.
        with suppress(Exception):
            db.expunge(row)


async def _attach_card_projected_pairs(
    db: AsyncSession,
    items: list[dict],
    events: list,
    *,
    remaining_s: float | None = None,
    preloaded_snapshots_by_event: dict[int, list] | None = None,
) -> None:
    """Add the detail page's projected pair to each scheduled/live game card.

    One statement for the whole build, inside a SAVEPOINT: the pair is an
    addition to a card, so a failed read costs the cards their pair and nothing
    else (gotcha #42). Without the savepoint, a failed statement would abort the
    transaction and every later stage on this session with it.

    The read carries its own server-side bound, strictly inside ``remaining_s``
    (the request budget left; None = the cap alone). The cards are already
    scored when this runs, so running out must cost the pair and never the
    events stage: an expired events deadline serves last-good or nothing
    (#10534, #11259). A statement that times out is an ordinary failure and is
    caught below; it never touches the events deadline. A cancellation from
    outside is not caught and propagates as itself.
    """
    from app.utils.card_projected_pair import (
        attach_card_projected_pair,
        card_projection_card,
        card_projection_read_timeout_ms,
        read_card_projected_pairs_bounded,
    )

    by_id = {e.id: e for e in events}
    cards: list[dict] = []
    for item in items:
        data = item.get("data") if item.get("type") == "event" else None
        if not isinstance(data, dict) or not isinstance(data.get("current_odds"), dict):
            continue
        event = by_id.get(data.get("id"))
        if event is None:
            continue
        cards.append(
            card_projection_card(
                event, served_status=data.get("status"), sport_key=data.get("sport")
            )
        )
    if not cards:
        return
    try:
        timeout_ms = card_projection_read_timeout_ms(remaining_s)
        if preloaded_snapshots_by_event is not None:
            pairs = await read_card_projected_pairs_bounded(
                db,
                cards,
                timeout_ms=timeout_ms,
                preloaded_snapshots_by_event=preloaded_snapshots_by_event,
            )
        else:
            pairs = await read_card_projected_pairs_bounded(
                db, cards, timeout_ms=timeout_ms
            )
    except Exception:  # noqa: BLE001 — see the docstring
        logger.exception("Feed: projected-pair read failed; cards keep no pair")
        return
    for item in items:
        data = item.get("data") if item.get("type") == "event" else None
        if isinstance(data, dict):
            attach_card_projected_pair(data.get("current_odds"), pairs.get(data.get("id")))


async def _attach_pregame_projections(
    db: AsyncSession,
    items: list[dict],
    events: list,
    *,
    remaining_s: float | None = None,
) -> None:
    """Add the pregame projection to each finished game card (#11296).

    The same object `/api/events/{id}` and search serve, chosen by the status
    the card PRINTS, the key `_attach_card_projected_pairs` uses for the current
    pair, so a card carries at most one of the two. One statement for the
    build; the helper runs it in a SAVEPOINT and answers ``read_failed`` rather
    than raising, so a failed read costs the cards this key and nothing else
    (gotcha #42). A cancellation propagates as itself.

    The SAME server-side bound as the pair read (lane1b's C1 on #11295): the
    cards are already scored, so running out must cost this key and never the
    events stage, whose expiry serves last-good or nothing (#10534, #11259).
    ``remaining_s`` is read after the pair read, so the two never overspend.
    """
    from app.utils.card_projected_pair import card_projection_read_timeout_ms
    from app.utils.pregame_projection import (
        attach_pregame_projection,
        read_pregame_projections,
    )

    by_id = {e.id: e for e in events}
    served: dict[int, dict] = {}
    for item in items:
        data = item.get("data") if item.get("type") == "event" else None
        if isinstance(data, dict) and data.get("id") in by_id:
            served[data["id"]] = data
    if not served:
        return
    answers = await read_pregame_projections(
        db,
        [by_id[event_id] for event_id in served],
        lambda e: served[e.id].get("sport"),
        status_of=lambda e: served[e.id].get("status"),
        timeout_ms=card_projection_read_timeout_ms(remaining_s),
    )
    for event_id, data in served.items():
        attach_pregame_projection(data, answers.get(event_id))


def _futures_feed_load_options() -> list:
    """The ONE loader projection for both futures feed queries.

    `_score_futures` (Discover) and `_score_sports_mode_futures` (Sports) each
    held a byte-identical copy of this list, and CERT-622 caught what that
    costs: Q480 added a read of `FuturesOutcome.external_id` at both call
    sites and neither copy grew the column. Under async SQLAlchemy the
    unprojected read lazy-loads and raises MissingGreenlet INSIDE the per-item
    serializer — so Discover skips the whole futures pool and Sports serves a
    degraded partial feed (gotcha #42, and the third time this file has paid
    for it: see the #1698 note on `market_type`).

    Two copies is the defect. One factory is the fix: a column added for a new
    read cannot land on one surface and miss the other.

    LAT-P174 (#2143 residual) moved the columns THEMSELVES one level down, into
    `app/utils/futures_market_snapshot.py`, and this function now builds from
    them. That is the same rule applied once more rather than a second home for
    it: those tuples are simultaneously this query's load surface AND the wire
    format of the shared hydration artifact `_score_futures` reads, so a column
    added for a new read cannot land on the query and miss the snapshot either.
    Still ONE list, and both scorers still take their options from here — the
    guards in `tests/test_feed_market_type_load_only_1698.py` and
    `tests/test_feed_outcome_projection_cert622.py` pin both halves of that.

    The per-column notes (#1698 on `market_type`, L2-172 / UX-P011 on the
    outcome price fields, Q480 / CERT-622 on `external_id`, LAT-P195 on the
    image dimensions) travelled with the columns; the rules they state are
    unchanged and are why the list is a contract.
    """
    return _futures_snapshot.market_load_options()


async def _score_sports_mode_futures(
    db: AsyncSession,
    now: datetime,
    sport_filter: Optional[str],
    ctx: PersonalizationContext,
    my_teams_only: bool = False,
    my_team_names: Optional[list] = None,
    my_team_sport_categories: Optional[dict[str, set[str]]] = None,
    *,
    share_inputs: bool = False,
    defer_personalization: bool = False,
    timing_records: Optional[list[dict[str, float | str]]] = None,
    timing_started_at: Optional[float] = None,
) -> list[dict]:
    """Fast sports-mode futures: single query, no editorial pools.

    Returns the same data shape as ``_score_futures`` but skips the 10+
    candidate-pool queries, external-curator recall, interestingness Redis
    cache, and quality/editorial pipelines that make Discover scoring take
    ~5 seconds cold.  Instead runs ONE query for sports futures ordered by
    tier then volume, scores them with the standard highlight/quality
    pipeline, and returns.  Typically finishes in <200 ms.
    """
    _sf_timing_started = (
        timing_started_at if timing_started_at is not None else time.perf_counter()
    )
    _sf_timing_prev = time.perf_counter()

    def _mark_sf_stage(stage: str) -> None:
        nonlocal _sf_timing_prev
        if timing_records is not None:
            _sf_timing_prev = _record_feed_timing(
                timing_records,
                _sf_timing_started,
                _sf_timing_prev,
                f"sports_futures.{stage}",
            )

    _defer_pers = defer_personalization and not my_teams_only
    _from_shared_cache = False
    if (
        share_inputs
        and not my_teams_only
        and not defer_personalization
        and _pic.shared_build_ttl_s("sports_futures_scored") > 0
    ):
        _sports_fut_key = (
            "v1",
            sport_filter or "all",
            _pic.time_bucket(now, _pic.clock_bucket_s()),
        )

        async def _build_sports_futures_base() -> list[dict]:
            # Fresh inner inputs so this artifact's stored_wall is the true age
            # of every price and count inside it (#11931).
            with _pic.max_shared_age_scope(0.0):
                return await _score_sports_mode_futures(
                    db,
                    now,
                    sport_filter,
                    PersonalizationContext(),
                    my_teams_only=False,
                    share_inputs=False,
                    defer_personalization=True,
                    timing_records=timing_records,
                    timing_started_at=_sf_timing_started,
                )

        scored_items = await _pic.get_or_build(
            "sports_futures_scored",
            _sports_fut_key,
            _build_sports_futures_base,
        )
        markets = []
        _from_shared_cache = True

    if not _from_shared_cache:
        base_filters = [
            FuturesMarket.status == "open",
            FuturesMarket.event_id.is_(None),
            or_(
                FuturesMarket.resolution_date.is_(None),
                FuturesMarket.resolution_date >= now,
            ),
            ~FuturesMarket.name.like("% vs %"),
            ~FuturesMarket.name.like("% vs. %"),
        ]

        # #958: /sports excludes esports (kept in Discover/Browse via DISCOVER_SPORTS_CATEGORIES).
        sports_filter = FuturesMarket.llm_sport_category.in_(SPORTS_PAGE_CATEGORIES)

        if sport_filter:
            sf_lower = sport_filter.lower()
            if sf_lower in SPORTS_PAGE_CATEGORIES:
                # Exact canonical sport pill (e.g. football, basketball, baseball):
                # use equality so Postgres hits `ix_fm_feed_open_sports` directly
                # instead of scanning all ~31k sports rows with an unindexed OR ILIKE.
                sports_filter = FuturesMarket.llm_sport_category == sf_lower
            else:
                matched_categories = tuple(
                    cat for cat in SPORTS_PAGE_CATEGORIES if sf_lower in cat.lower()
                )
                if matched_categories:
                    sports_filter = and_(
                        sports_filter,
                        or_(
                            FuturesMarket.llm_sport_category.in_(matched_categories),
                            FuturesMarket.external_id.ilike(f"%{sport_filter}%"),
                        ),
                    )
                else:
                    sports_filter = and_(
                        sports_filter,
                        FuturesMarket.external_id.ilike(f"%{sport_filter}%"),
                    )

        # #11931: two-pass tier-bounded ID query for Sports futures.
        # Because results are ordered by `market_tier ASC NULLS LAST, volume_24h
        # DESC NULLS LAST, id ASC`, querying `market_tier IN (1, 2)` first lets
        # Postgres stay on the small Tier 1-2 slice of `ix_fm_feed_open_sports`
        # instead of scanning all ~31k Tier 3-5 rows. Whenever Pass 1 returns
        # 120 rows, no Tier >= 3 or NULL row can outrank any of them (exact
        # byte-identical ID list and order). Pass 2 runs only when Pass 1 yields
        # fewer than 120 rows (e.g. a narrow sport pill).
        _SPORTS_FUTURES_LIMIT = 120
        _tier_pass_on = (
            isinstance(db, AsyncSession)
            and os.environ.get("SPORTS_FUTURES_TIER_PASS_ENABLED", "1").strip().lower()
            not in {"0", "false", "no", "off"}
        )
        _order_cols = (
            FuturesMarket.market_tier.asc().nulls_last(),
            FuturesMarket.volume_24h.desc().nulls_last(),
            FuturesMarket.id.asc(),
        )
        if _tier_pass_on:
            _p1_result = await db.execute(
                select(FuturesMarket.id)
                .where(
                    *base_filters,
                    sports_filter,
                    FuturesMarket.market_tier.in_((1, 2)),
                )
                .order_by(*_order_cols)
                .limit(_SPORTS_FUTURES_LIMIT)
            )
            market_ids = list(_p1_result.scalars().all())
            _remaining = _SPORTS_FUTURES_LIMIT - len(market_ids)
            if _remaining > 0:
                _p2_result = await db.execute(
                    select(FuturesMarket.id)
                    .where(
                        *base_filters,
                        sports_filter,
                        or_(
                            FuturesMarket.market_tier >= 3,
                            FuturesMarket.market_tier.is_(None),
                        ),
                    )
                    .order_by(*_order_cols)
                    .limit(_remaining)
                )
                _seen_ids = set(market_ids)
                for _mid in _p2_result.scalars().all():
                    if _mid not in _seen_ids:
                        _seen_ids.add(_mid)
                        market_ids.append(_mid)
        else:
            id_result = await db.execute(
                select(FuturesMarket.id)
                .where(*base_filters, sports_filter)
                .order_by(*_order_cols)
                .limit(_SPORTS_FUTURES_LIMIT)
            )
            market_ids = list(id_result.scalars().all())
        _mark_sf_stage("id_query")
        if not market_ids:
            return []

        # #10090: only unchanged metadata is shared. The ID selection above and
        # current outcomes/Sport/truth reads remain request-side; no finished
        # anonymous cards or reader state enter this artifact. Default off.
        from app.utils.sports_market_metadata_reuse import load_sports_markets

        markets = await load_sports_markets(db, market_ids)
        if markets is None:
            # Q480 / CERT-622: keep the original one-projection loader on the off
            # arm and every failed/unsupported cache path.
            base_options = _futures_feed_load_options()
            markets_result = await db.execute(
                select(FuturesMarket)
                .options(*base_options)
                .where(FuturesMarket.id.in_(market_ids))
            )
            markets_by_id = {
                market.id: market for market in markets_result.scalars().unique().all()
            }
            markets = [markets_by_id[mid] for mid in market_ids if mid in markets_by_id]
        _mark_sf_stage("market_load")

        if not markets:
            return []

        user_team_ids = set(ctx.team_relations.keys()) if ctx.team_relations else set()

        # #11931: drop markets guaranteed to be skipped in the loop below by
        # withheld-independent checks BEFORE running `withheld_price_outcome_ids_for_markets`
        # (which queries the 51 GB `futures_odds_snapshots` table), canonical
        # counts, and team-name lookups. Every predicate here is strictly a
        # superset of the identical check below (never touches probabilities):
        # 1. `resolution_date < now`
        # 2. `_prices_have_stopped(_price_poll_stamp(market), now)`
        # 3. `days_stale > 2` when NO outcome on the market moved > 0.001
        # 4. golf markets with `commence_time < now - 6 days`
        # 5. `my_teams_only` markets outside allowed sports/categories
        _live_markets = []
        for _m in markets:
            _res_dt = _utc(getattr(_m, "resolution_date", None))
            if _res_dt and _res_dt < now:
                continue
            if _prices_have_stopped(_price_poll_stamp(_m), now):
                continue
            _upd = getattr(_m, "updated_at", None)
            if _upd is not None:
                _upd_utc = _upd.replace(
                    tzinfo=timezone.utc if _upd.tzinfo is None else _upd.tzinfo
                )
                if (now - _upd_utc).total_seconds() / 86400 > 2:
                    _has_any_move = any(
                        getattr(_o, "probability_change_24h", None) is not None
                        and abs(float(_o.probability_change_24h)) > 0.001
                        for _o in (getattr(_m, "outcomes", None) or ())
                    )
                    if not _has_any_move:
                        continue
            if (getattr(_m, "llm_sport_category", None) or "").lower() == "golf":
                _comm = _utc(getattr(_m, "commence_time", None))
                if _comm and _comm < now - timedelta(days=6):
                    continue
            if my_teams_only:
                _m_sport_key = _m.sport.key if getattr(_m, "sport", None) else None
                if _m_sport_key and _m_sport_key not in MY_STUFF_ALLOWED_SPORT_KEYS:
                    continue
                if not _m_sport_key and getattr(_m, "llm_sport_category", None):
                    if _m.llm_sport_category not in MY_STUFF_ALLOWED_CATEGORIES:
                        continue
            _live_markets.append(_m)
        markets = _live_markets
        if not markets:
            return []

        # Build canonical source counts for the candidate set
        candidate_canonical_keys = {
            m.canonical_market_key for m in markets if m.canonical_market_key
        }
        canonical_source_counts = await _get_canonical_source_counts(
            db, keys=candidate_canonical_keys
        )
        _mark_sf_stage("canonical_counts")

        # #6550: one PK SELECT for the whole pool, beside the canonical counts and
        # for the same reason — the two serializers print the same card, so the verb
        # has to be answerable in both or the fix lands on one surface only.
        team_names = await _team_names_by_id(db, [o for m in markets for o in m.outcomes])
        _mark_sf_stage("team_names")

        # #7632 / CERT-3330: THE DETAIL PAGE'S WITHHELD SET FOR THIS POOL TOO.
        # Discover gets this on the carrier out of the snapshot builder; sports mode
        # loads ORM rows directly and so has to ask for it, or `_drop_withheld_price_legs`
        # below reads `None` and the whole #7632 contract is inert on /sports — which
        # is what it was, on the surface the three filed specimens were seen on
        # (WTA Singapore's card led with Kasatkina 31%, a leg the page refuses).
        #
        # Batched for the same reason and by the same helper as the Discover call
        # site: FOUR QUERIES AT MOST whatever the pool size, never two per board.
        # Measured on the live sports pool 2026-09-23 (120 boards / 4,238 legs, of
        # which the pure screens admit 603 candidate legs across 13 Kalshi boards):
        # the Kalshi arm is a fully index-supported ~150-260 ms, and the midpoint
        # arm is the same shape over a subset. That is real against this function's
        # "<200 ms" docstring claim and is stated here rather than hidden — but the
        # gate this pass actually runs under is `_futures_budget_s()`, the remainder
        # of `FEED_TOTAL_BUDGET_MS` (25 s), and the whole build sits behind the feed
        # singleflight cache, so the cost lands per BUILD on a miss, never per card
        # and never per request. A card that names a leader the page refuses is not
        # worth keeping to protect a docstring's round number.
        #
        # The load projection is `_futures_feed_load_options()`, which is
        # `market_load_options()` — the same list the snapshot builder uses — so the
        # four columns this helper warns it needs (`resolution_source`,
        # `volume_24h`, `volume_24h_at`, `is_winner`, all in `OUTCOME_LOAD_ONLY_EXTRA`)
        # are loaded here. That is not luck: it is the ONE-list contract in
        # `_futures_feed_load_options`'s own docstring paying out.
        withheld_by_market = await withheld_price_outcome_ids_for_markets(db, markets)
        _mark_sf_stage("withheld")
        # #11493: and the grid's out divisions, for #4610's reason — see the twin
        # read in `_score_futures`.
        grid_out_legs = await out_legs_by_market(markets)
        # #11493: and the open-field legs the venue has graded out — the twin read.
        graded_out_legs = await graded_out_leg_ids_by_market(db, markets)
        _mark_sf_stage("out_legs")

        scored_items: list[dict] = []
    for market in markets:
        # --- Staleness/settlement filters (same as _score_futures) ---
        if market.resolution_date:
            res_dt = _utc(market.resolution_date)
            if res_dt and res_dt < now:
                continue

        # Q480: one condition, one outcome. This is the card that read "New
        # favorite: No: Who will Taylor Swift's bridesmai... (64%)" over ten people
        # all rendering 0% — the "No" is the `_yes`/`_no` leg of ONE of those
        # people's own sub-markets, duplicating a bare rung this market already
        # holds. Dropped before the sort, so it can never win the leader pick.
        # #4679: this one stays truthy on purpose. It is a SORT KEY, and `0.0`
        # and `0` sort identically, so the `is not None` sweep that fixed the ten
        # `else None` reads below would change nothing here. Its twin in
        # `_score_futures` is the same call for the same reason.
        sorted_outcomes = sorted(
            drop_duplicate_legs(market.outcomes, lambda o: o.external_id),
            key=lambda o: float(o.current_probability) if o.current_probability else 0,
            reverse=True,
        )
        # #11493: the twin of `_score_futures`' out-division drop.
        sorted_outcomes = drop_out_division_legs(
            sorted_outcomes, grid_out_legs.get(market.id)
        )
        # #11493: and of its graded-out leg drop.
        sorted_outcomes = drop_graded_out_legs(
            sorted_outcomes, graded_out_legs.get(market.id)
        )
        # #7537: the same membership rule as `_score_futures`, and it has to be
        # here too for #4610's reason — both serializers print the same card
        # type, so a divisor rule that lands in one of them just moves the
        # disagreement from card-vs-page to card-vs-card. Sports mode has no
        # expired-rung drop of its own, so this sits directly after the dedup
        # sort, which is the same relative position: before the leader pick.
        # #8237: computed HERE, before the drop that consumes it, and handed to
        # both consumers. Derived after the drop it would be empty on exactly the
        # boards whose stale legs were priced — see `_resolve_stale_ids`.
        _stale_ids = _resolve_stale_ids(market, sorted_outcomes)
        sorted_outcomes = _drop_stale_observation_legs(
            market, sorted_outcomes, _stale_ids
        )
        # #7632: and the other half of the same contract — a leg whose price the
        # DETAIL PAGE refuses leaves this list too. Immediately after its
        # sibling, in both serializers, for #4610's reason: these two print the
        # same card type, so a membership rule landing in one of them only moves
        # the disagreement from card-vs-page to card-vs-card.
        #
        # CERT-3330: the set is PASSED here, not read off the row. `.get` yields
        # `None` for a board the builder omitted because evaluating it raised,
        # which the helper reads as "the arms never ran" and serves at its
        # pre-#7632 numbers — one bad board never empties a card, and never
        # wipes the pass (gotcha #42).
        #
        # #8237: asked BEFORE the drop, because the drop is what removes the
        # evidence. The page nulls these legs and counts them; this card deletes
        # them, so after this line the field looks complete and the divisor has
        # no way to know it is dividing by a partial mass.
        _field_incomplete = _field_has_withheld_legs(
            market,
            sorted_outcomes,
            withheld_by_market.get(market.id),
            stale_ids=_stale_ids,
        )
        _had_legs = bool(sorted_outcomes)
        sorted_outcomes = _drop_withheld_price_legs(
            market, sorted_outcomes, withheld_by_market.get(market.id)
        )
        # #7586: the page refuses every leg ("No current prices for this
        # market"), so there is no card to serve — see the drop's docstring.
        if _had_legs and not sorted_outcomes:
            continue
        # UX-P126/F5: nothing UNRANKABLE may hold a leader or top-N slot. Runs BEFORE
        # the top-10 slice and leader pick, same reason the phantom-book filter in
        # `_score_futures` does: a placeholder that outranks the real prices doesn't
        # just clutter the card, it NAMES THE WRONG LEADER.
        sorted_outcomes = display_rank_order(
            sorted_outcomes,
            lambda o: o.name,
            lambda o: float(o.current_probability) if o.current_probability is not None else None,
        )
        # #4610: and neither may a rung whose price contradicts its own ladder.
        # Same insertion point and the same reason as the two filters above —
        # everything downstream (the top-10 scoring slice, the leader pick, the
        # display-scale divisor, the card's outcome list and its threshold rungs)
        # reads this list, and on production 2026-09-09 the one impossible rung
        # on "Netflix App Downloads in September" (`P(Above 67) = 94%` over
        # `P(Above 58) = 88%`) was the card's leader, its top mover, its top
        # surprise and its rank shakeup all at once.
        # CERT-2451: ask BEFORE the drop whether the drop leaves a ladder at
        # all. Afterwards nobody can tell — the survivors are coherent by
        # construction — and the classifier would re-emit `threshold_heatmap`
        # for one rung, which the frontend cannot draw and answers by hiding the
        # whole field.
        ladder_refused = ladder_treatment_collapsed(
            sorted_outcomes,
            lambda o: o.name,
            lambda o: float(o.current_probability) if o.current_probability is not None else None,
            market.name,
        )
        sorted_outcomes = drop_incoherent_ladder_outcomes(
            sorted_outcomes,
            lambda o: o.name,
            lambda o: float(o.current_probability) if o.current_probability is not None else None,
            market.name,
        )
        # #8826: and no card whose leading rungs are one copied, untraded quote
        # ("Above 0.00% 80% / Above 0.25% 80% / …"). Asked of the survivors, so it
        # judges the legs the card would print — see `is_templated_flat_ladder`.
        if is_templated_flat_ladder(
            [
                (o.name, o.current_probability, o.current_yes_bid, o.current_yes_ask)
                for o in sorted_outcomes
            ],
            market.name,
        ):
            continue
        # #8867: and no field whose one price is a wide-book midpoint ("South Africa
        # leads at 80%" over 23 unpriced teams) — see `is_lone_midpoint_field`.
        if is_lone_midpoint_field(
            [
                (o.current_probability, o.current_yes_bid, o.current_yes_ask)
                for o in sorted_outcomes
            ],
            _market_exclusivity(market),
        ):
            continue
        if is_placeholder_flat_field(
            [
                (o.current_probability, o.current_yes_bid, o.current_yes_ask)
                for o in sorted_outcomes
            ],
            _market_exclusivity(market),
        ):
            continue
        outcomes_data = []
        leader_name = None
        leader_prob = None
        # #6552 — completion happens at the print step, never in place.
        display_names = _card_display_names(sorted_outcomes[:10])

        for o in sorted_outcomes[:10]:
            prob = float(o.current_probability) if o.current_probability is not None else None
            change = (
                float(o.probability_change_24h) if o.probability_change_24h else None
            )
            outcomes_data.append(
                {
                    # #4079 — see the twin in `_top_outcomes_for_trace`,
                    # including why the read is tolerant.
                    "id": getattr(o, "id", None),
                    "name": o.name,
                    # #4700 — see `_leader_outcome_is_team`.
                    "team_id": getattr(o, "team_id", None),
                    # #6550 — see `_leader_outcome_team_name`.
                    "team_name": team_names.get(getattr(o, "team_id", None)),
                    "probability": prob,
                    "probability_change_24h": change,
                    "rank": o.rank,
                    "rank_change_24h": o.rank_change_24h,
                    # #8784 — see `rank_claim_is_evidence`. `change` above
                    # folds a stored 0.0 into None, so it cannot say this.
                    "prior_priced": o.probability_change_24h is not None,
                    "opening_probability": (
                        float(o.opening_probability) if o.opening_probability else None
                    ),
                }
            )

        if sorted_outcomes:
            leader = sorted_outcomes[0]
            # RAW: `leader_name` is a lookup key here, not only a label — see
            # `_card_display_names`. The reader's spelling is applied at the
            # print step (`_h_leader`), which is #6479's fourth reader path.
            leader_name = leader.name
            leader_prob = (
                float(leader.current_probability)
                if leader.current_probability
                else None
            )

        probs_available = [
            o["probability"] for o in outcomes_data if o["probability"] is not None
        ]

        # Filter settled/dead markets BEFORE computing display scales / field
        # comparisons (#11931) so dropped markets never pay that CPU cost.
        all_settled = len(probs_available) >= 2 and all(
            p < 0.05 or p > 0.95 for p in probs_available
        )
        if all_settled:
            continue
        if leader_prob is not None and leader_prob >= 0.97:
            continue
        if (
            leader_prob is not None
            and leader_prob <= 0.03
            and len(probs_available) <= 2
        ):
            continue
        if probs_available and all(p < 0.001 for p in probs_available):
            continue
        if not probs_available and market.outcomes:
            continue

        has_any_movement = any(
            o["probability_change_24h"] is not None
            and abs(o["probability_change_24h"]) > 0.001
            for o in outcomes_data
        )
        # UX-P251: the Sports tab has its OWN copy of the parent-row staleness
        # rule, so it needs its own copy of the prices-stopped one too —
        # otherwise a fix to `/api/feed` is a half-swept fix.
        if _prices_have_stopped(_price_poll_stamp(market), now):
            continue
        if market.updated_at:
            days_stale = (
                now
                - market.updated_at.replace(
                    tzinfo=(
                        timezone.utc
                        if market.updated_at.tzinfo is None
                        else market.updated_at.tzinfo
                    )
                )
            ).total_seconds() / 86400
            if days_stale > 2 and not has_any_movement:
                continue

        max_recent_movement = max(
            (
                abs(o["probability_change_24h"])
                for o in outcomes_data
                if o["probability_change_24h"] is not None
            ),
            default=0.0,
        )
        resolved_threshold, opening_threshold = _effective_resolution_thresholds(
            market.llm_sport_category
        )
        is_effectively_resolved = (
            leader_prob is not None and leader_prob >= resolved_threshold
        )
        if is_effectively_resolved:
            leader_opening = _leader_opening(outcomes_data, leader_name, market)
            sports_effectively_settled = (
                leader_opening is not None
                and leader_opening < opening_threshold
                and any(o["probability_change_24h"] is not None for o in outcomes_data)
                and max_recent_movement < 0.01
            )
            if sports_effectively_settled or (
                leader_opening is None or leader_opening >= opening_threshold
            ):
                continue

        # Soft-settled binary
        if (
            leader_prob is not None
            and leader_prob >= 0.60
            and len(probs_available) == 2
        ):
            if max_recent_movement < 0.02:
                leader_opening_prob = _leader_opening(
                    outcomes_data, leader_name, market
                )
                if leader_opening_prob is None or leader_opening_prob >= 0.50:
                    continue

        if (market.llm_sport_category or "").lower() == "golf" and market.commence_time:
            commence_time = _utc(market.commence_time)
            if commence_time and commence_time < now - timedelta(days=6):
                continue

        # --- my_teams_only filtering ---
        if my_teams_only:
            market_sport_key = market.sport.key if market.sport else None
            if market_sport_key and market_sport_key not in MY_STUFF_ALLOWED_SPORT_KEYS:
                continue
            if not market_sport_key and market.llm_sport_category:
                if market.llm_sport_category not in MY_STUFF_ALLOWED_CATEGORIES:
                    continue

            outcome_team_ids = [
                o.team_id for o in market.outcomes if o.team_id is not None
            ]
            matched_by_id = bool(set(outcome_team_ids) & user_team_ids)
            matched_by_name = False
            if not matched_by_id and my_team_names:
                market_cat = market.llm_sport_category
                if not market_cat and market_sport_key:
                    market_cat = _personalization_category_from_sport_key(
                        market_sport_key
                    )
                for o in market.outcomes:
                    if o.name:
                        for team_name in my_team_names or []:
                            if _team_name_matches(team_name, o.name):
                                if my_team_sport_categories and market_cat:
                                    team_cats = my_team_sport_categories.get(team_name)
                                    if team_cats and market_cat not in team_cats:
                                        continue
                                matched_by_name = True
                                break
                    if matched_by_name:
                        break
            if not matched_by_id and not matched_by_name:
                continue

        # UX-P163: same removal as `_score_futures`, and it has to be here too —
        # the two serializers print the same card type and a fix in one of them
        # would just move the disagreement between surfaces instead of ending it.
        # Sports mode has no mixed-binary strip, so this IS its card list. Scoring
        # (`sorted_outcomes[:10]`), the leader pick and `outcomes_data`'s settled
        # filter deliberately keep reading the full list: this narrows what the card
        # SAYS, never what surfaces or ranks.
        card_outcomes = drop_dominant_field_outcomes(
            sorted_outcomes,
            lambda o: o.name,
            lambda o: float(o.current_probability) if o.current_probability is not None else None,
        )
        # Queue 283 (#1487): ONE display-probability basis, shared by the
        # mini-list, distribution, and headline/context leader copy. Sports mode
        # draws every outcome surface from card_outcomes (no mixed-binary
        # strip). leader_prob stays RAW for hook staleness/eligibility below.
        _display_scale = _feed_display_scale(
            card_outcomes,
            market.name,
            mutually_exclusive=_market_exclusivity(market),
            field_complete=not _field_incomplete,
            market=market,
        )
        display_leader_prob = _scale_display_probability(leader_prob, _display_scale)
        _display_comparisons = normalized_field_comparisons(
            market,
            [
                {
                    "id": o.id,
                    "name": o.name,
                    "probability": o.current_probability,
                    "opening_probability": getattr(o, "opening_probability", None),
                    "probability_change_24h": getattr(
                        o, "probability_change_24h", None
                    ),
                    "is_winner": getattr(o, "is_winner", None),
                    "resolution_source": getattr(o, "resolution_source", None),
                }
                for o in card_outcomes
            ],
            field_complete=not _field_incomplete,
            now=now,
        )

        # --- Scoring (lightweight — no editorial/quality caps) ---
        source_count = 1
        if market.canonical_market_key:
            source_count = canonical_source_counts.get(market.canonical_market_key, 1)

        # #3513: the question a reader is SHOWN. `market.name` can be
        # Polymarket's group template with the blank still in it ("Netanyahu out
        # by...?"), so every string a person reads is composed from this and
        # every decision we make is still made from `market.name` — printed vs
        # interpreted, see `clean_market_display_name`.
        display_name = fill_market_display_name_blank(
            futures_reader_name(market),
            leader_name,
            outcome_count=len(outcomes_data),
        )
        # #6470 — read off the RAW name: `display_name` is that string with
        # this very word removed, so deriving it from the cleaned title would
        # ask the question after deleting the answer.
        deadline_preposition = elided_trailing_preposition(market.name)

        highlight_result = compute_futures_highlight(
            market_tier=market.market_tier,
            sport_category=market.llm_sport_category,
            resolution_date=market.resolution_date,
            outcomes=outcomes_data,
            source_count=source_count,
            now=now,
            market_name=market.name,
            volume_24h=market.volume_24h,
            curation_score_adj=market.__dict__.get("curation_score_adj", 0) or 0,
            refused_opening_ids=unpriced_opening_ids(market),
        )

        top_mover_name = highlight_result.top_mover_name
        # #4079 — the DATED move. See `_dated_movement_change`: the per-write
        # delta this loop used to read is still the SELECTION input above and is
        # still what `max_movement_24h` ranks on; it is simply not the number a
        # card may print beside the word "today".
        top_mover_change = _dated_movement_change(
            market,
            outcomes_data,
            top_mover_name,
            now=now,
            comparisons=_display_comparisons,
        )

        (
            top_surprise_name,
            top_surprise_change,
            top_surprise_opened_at,
        ) = _biggest_move_from_opening(outcomes_data, market, _display_comparisons)

        # #6219 — decided on the RAW names, before the humanization below; the
        # card's rows carry raw outcome names.
        top_surprise_is_printed = _outcome_is_drawn_on_card(
            top_surprise_name, outcomes_data
        )
        top_mover_is_printed = _outcome_is_drawn_on_card(top_mover_name, outcomes_data)

        # #4146 — THE PRINTED PERCENTS ARE COMPUTED BEFORE THE SENTENCES, because
        # the sentences have to state them. This block used to sit below the three
        # composers, so the only percent they could put in a sentence was one they
        # derived themselves, and eleven of forty-five live cards stated a number
        # their own card did not print. Nothing here reads anything the composers
        # produce; the move is an ordering change only.
        # Build compact feed data (same shape as _score_futures)
        # UX-P005 class (a): display rank = display position in the probability-
        # sorted list, never the stored `rank` column (which disagrees on ~23% of
        # feed-surfaced markets).
        #
        # #5809: bound ONCE and reused, rather than sliced again wherever the
        # printed legs are needed. `price_observed_at` below has to be the age of
        # exactly THESE rows, and two slices that happen to agree today are how a
        # later edit to one of them dates a card by a leg it stopped printing.
        preview_limit = (
            SUPER_BOWL_2027_PREVIEW_OUTCOME_LIMIT
            if market.id == SUPER_BOWL_2027_BOARD_ID
            else CARD_PRICE_AGE_LEG_COUNT
        )
        printed_outcomes = card_outcomes[:preview_limit]
        top_outcomes_data = [
            {
                "id": o.id,
                "name": _card_outcome_name(o),
                # #6256: `outcome_prints_a_price` is the SAME predicate
                # `displayed_price_stamp` uses to decide which legs may date the
                # age mark. Wire-identical to the truthiness test it replaces —
                # the point is that the card's numbers and the card's stamp can
                # no longer disagree about which rows are prices. They did: a
                # row rendering `—` dated one card `2d ago` over two prices 41
                # minutes old.
                "probability": (
                    float(o.current_probability) if _outcome_prints_a_price(o) else None
                ),
                "rank": position,
                # #4079 NUMERIC HALF — the badge is DATED or it is absent.
                #
                # This is the number `MovementBadge` draws on the phone
                # (`leader.movement`) and the arrow the web card prints. Until
                # now it was `probability_change_24h`: `new - previous` at write
                # time, for a previous write of unknown age, rendered as "today".
                # #7176 dated the SENTENCE and could not reach this, because the
                # clients redraw the raw field whether or not the caption was
                # suppressed — which is #7226, reported from the other side.
                #
                # `dated_movement_points` returns the move against an observation
                # the sweep actually banked, or None for every case it cannot
                # date. None is the path every client already takes: the badge is
                # not drawn. It is never 0.0, which would be the one reading that
                # claims a measured flat day.
                #
                # The RAW price, not a display-scaled one — `_normalize_feed_
                # probabilities` runs below and the banked basis is on the
                # stored scale, so the subtraction has to happen here.
                #
                # AND `_display_scale` IS AN INPUT, because on a normalized card
                # the printed percent is on a basis the bank cannot be read on.
                # `_dated_movement_on_card_scale` carries that reasoning and the
                # production measurement behind it.
                "movement": _dated_movement_on_card_scale(
                    market, o, _display_scale, now, _display_comparisons
                ),
            }
            for position, o in enumerate(printed_outcomes, start=1)
        ]
        # The confidence glyph asks "is this market being traded", which the
        # per-write delta answers honestly — it is evidence of a write, not a
        # claim about a day. Banked here, off the same legs, so dating the badge
        # above cannot silently drop a bar. See the `confidence_signal` call.
        _legs_moved_since_last_write = any(
            o.probability_change_24h for o in printed_outcomes
        )
        # The pre-humanization names, for `_printed_affirmative_percent`: after
        # the rewrite below a "Yes" row is a restatement of the question.
        _raw_card_names = [o["name"] for o in top_outcomes_data]
        top_outcomes_data = humanize_outcome_names_for_feed(
            top_outcomes_data, market.name
        )
        top_outcomes_data = _normalize_feed_probabilities(
            top_outcomes_data,
            card_outcomes,
            market.name,
            mutually_exclusive=_market_exclusivity(market),
            field_complete=not _field_incomplete,
            market=market,
        )
        mark_futures_card_rows(market, top_outcomes_data)
        _full_field_rendered = bool(top_outcomes_data) and all(
            o.get("rendered_percent") is not None for o in top_outcomes_data
        )
        # #2088 criterion 3: the printed percents and the reason they may not total
        # 100. AFTER the scale, so the rule is applied to the displayed basis.
        _card_sum_reason = _apply_card_percents(top_outcomes_data)

        # D1 clause b (#4066) — read the RAW names, before humanization.
        affirmative_probability = binary_affirmative_probability(outcomes_data)
        _printed_leader = _printed_leader_percent(top_outcomes_data)
        _printed_runner_up = _printed_runner_up_percent(top_outcomes_data)
        # #7844 — off the same printed rows, so the copy's two refusals are taken
        # on one basis. See `_card_field_is_a_race`.
        _field_is_a_race = _card_field_is_a_race(market, top_outcomes_data)
        _printed_affirmative = _printed_affirmative_percent(
            top_outcomes_data, _raw_card_names
        )

        # THE PRINT STEP (#6552). These three are the only completed copies;
        # every predicate above keeps the raw `*_name` it matched on.
        _even_two_way = _is_even_two_way_board(
            outcomes_data, _printed_leader, _printed_runner_up, _field_is_a_race
        )
        _h_leader = _printed_outcome_name(leader_name, display_names, market.name, top_outcomes_data)
        _h_mover = _printed_outcome_name(top_mover_name, display_names, market.name)
        _h_surprise = _printed_outcome_name(
            top_surprise_name, display_names, market.name
        )

        headline = (
            generate_futures_headline(
                highlight_reasons=highlight_result.reasons,
                top_mover_name=_h_mover,
                top_mover_change=top_mover_change,
                top_surprise_name=_h_surprise,
                top_surprise_change=top_surprise_change,
                top_surprise_is_printed=top_surprise_is_printed,
                top_mover_is_printed=top_mover_is_printed,
                leader_name=_h_leader,
                leader_is_team=_leader_outcome_is_team(outcomes_data),
                leader_team_name=_leader_outcome_team_name(outcomes_data),
                leader_is_ladder_rung=_leader_is_ladder_rung(outcomes_data, market.name),
                leader_deadline_preposition=deadline_preposition,
                leader_probability=display_leader_prob,
                rendered_leader_percent=_printed_leader,
                rendered_runner_up_percent=_printed_runner_up,
                card_field_is_a_race=_field_is_a_race,
                source_count=source_count,
                market_name=display_name,
                affirmative_probability=affirmative_probability,
                rendered_affirmative_percent=_printed_affirmative,
                top_surprise_opened_at=top_surprise_opened_at,
                now=now,
                even_two_way_tie=_even_two_way,
            )
            or highlight_result.primary_reason
        )
        context_summary = generate_futures_context_summary(
            headline=headline,
            highlight_reasons=highlight_result.reasons,
            market_name=display_name,
            leader_name=_h_leader,
            leader_is_team=_leader_outcome_is_team(outcomes_data),
            leader_team_name=_leader_outcome_team_name(outcomes_data),
            leader_is_ladder_rung=_leader_is_ladder_rung(outcomes_data, market.name),
            leader_deadline_preposition=deadline_preposition,
            leader_probability=display_leader_prob,
            rendered_leader_percent=_printed_leader,
            rendered_runner_up_percent=_printed_runner_up,
            card_field_is_a_race=_field_is_a_race,
            source_count=source_count,
            affirmative_probability=affirmative_probability,
            rendered_affirmative_percent=_printed_affirmative,
            top_mover_change=top_mover_change,
            top_surprise_change=top_surprise_change,
            top_surprise_opened_at=top_surprise_opened_at,
            now=now,
            even_two_way_tie=_even_two_way,
        )

        quality = classify_market_quality(
            market_name=market.name,
            sport_category=market.llm_sport_category,
            outcome_names=[o.name for o in market.outcomes if o.name],
            external_id=market.external_id,
            status=market.status,  # R6: resolved sports never surface
        )
        if quality.quality_class == "suppress":
            continue

        effective_hook = market.hook_description
        if effective_hook and is_hook_stale(
            hook_description=effective_hook,
            hook_generated_at=market.hook_generated_at,
            hook_leader_at_generation=market.hook_leader_at_generation,
            current_leader_name=leader_name,
            current_leader_probability=leader_prob,
            market_metadata=market.market_metadata,
            now=now,
        ):
            effective_hook = None

        base_score = apply_quality_score(highlight_result.score, quality)
        base_score = apply_explanation_quality_score(
            base_score,
            hook_description=effective_hook,
            headline=headline,
            quality=quality,
        )
        # Uncapped ORDERING score (de-saturated), same scale as the Discover
        # path so the merged sort is consistent. This path has no blend/curator/
        # llm stages. #141/Item 1.
        rank_score = quality_score_rank(highlight_result.raw_score, quality)
        rank_score = explanation_score_rank(
            rank_score,
            hook_description=effective_hook,
            headline=headline,
            quality=quality,
        )

        # Personalization inputs — always applied through `_personalize_sports_mode_futures`
        # so the inline and cached-base paths share one gate and one dedupe chain.
        outcome_team_ids_for_p = [
            o.team_id for o in market.outcomes if o.team_id is not None
        ]
        outcome_names = [o.name for o in market.outcomes if o.name]
        base_rank_score = rank_score
        personalized_score = min(98, int(base_score))
        rank_score = max(0.0, float(base_rank_score))

        reason = generate_futures_reason(
            market_name=display_name,
            highlight_reasons=highlight_result.reasons,
            top_mover_name=_h_mover,
            top_mover_change=top_mover_change,
            top_surprise_name=_h_surprise,
            top_surprise_change=top_surprise_change,
            top_surprise_is_printed=top_surprise_is_printed,
            top_mover_is_printed=top_mover_is_printed,
            leader_name=_h_leader,
            leader_is_team=_leader_outcome_is_team(outcomes_data),
            leader_team_name=_leader_outcome_team_name(outcomes_data),
            leader_is_ladder_rung=_leader_is_ladder_rung(outcomes_data, market.name),
            leader_deadline_preposition=deadline_preposition,
            leader_probability=display_leader_prob,
            rendered_leader_percent=_printed_leader,
            rendered_runner_up_percent=_printed_runner_up,
            card_field_is_a_race=_field_is_a_race,
            source_count=source_count,
            affirmative_probability=affirmative_probability,
            rendered_affirmative_percent=_printed_affirmative,
            top_surprise_opened_at=top_surprise_opened_at,
            now=now,
            even_two_way_tie=_even_two_way,
        )

        source_names = (
            (_canonical_source_names_cache or {}).get(
                market.canonical_market_key, [market.source]
            )
            if market.canonical_market_key
            else [market.source]
        )
        # Queue 283 (#1487): scale the distribution to the SAME display basis as
        # top_outcomes so the leader never reads two probabilities. Archetype
        # classification keys on count/name/movement (not probability magnitude),
        # so scaling here does not change the chosen card format.
        all_outcomes_for_card = [
            {
                # Printed as `discover_card.distribution_outcomes[].label`.
                "name": _card_outcome_name(o),
                "probability": _scale_display_probability(
                    (
                        float(o.current_probability)
                        if o.current_probability is not None
                        else None
                    ),
                    _display_scale,
                ),
                # #4079 numeric half — `distribution_outcomes[].movement` is a
                # SERVED number on the same card as the badge above, so it is
                # dated by the same subtraction, on the same scale test, or it
                # is absent. The probability one line up is scaled by exactly
                # this `_display_scale`, which is why the movement beside it
                # cannot be raw when that divisor is not 1.0.
                "movement": _dated_movement_on_card_scale(
                    market, o, _display_scale, now, _display_comparisons
                ),
                # NOT served — `_distribution_outcomes` copies three named keys.
                # The archetype's format choice (`probability_timeline`) is a
                # liveness question, so it keeps reading the stored column and
                # the card's SHAPE does not move when a badge goes quiet.
                "movement_stored": (
                    float(o.probability_change_24h)
                    if o.probability_change_24h is not None
                    else None
                ),
            }
            for o in card_outcomes
        ]
        # Carry provenance with the row before labels are humanized and rungs
        # are sorted. Canonical membership does not make this source a blend.
        for outcome, row in zip(card_outcomes, all_outcomes_for_card, strict=True):
            row["source_mark"] = futures_card_source_mark(market, outcome, row)
        discover_card = classify_discover_card_archetype(
            name=market.name,
            category=market.llm_sport_category,
            outcomes=all_outcomes_for_card,
            outcome_count=len(market.outcomes),
            source_count=source_count,
            sources=source_names,
            group_id=market.group_id,
            group_type=market.group_type,
            canonical_market_key=market.canonical_market_key,
            status=market.status,
            ladder_treatment_refused=ladder_refused,
            # #7844 half two — the SAME resolution the copy was decided on above,
            # so the caption and the board it describes cannot disagree.
            field_is_a_race=_field_is_a_race,
            # #10374 — the anchor that places a year-less `October 27` rung.
            resolution_date=market.resolution_date,
        )

        _annotate_distribution_allocations(
            discover_card, card_outcomes, market.name,
            mutually_exclusive=_market_exclusivity(market),
            field_complete=not _field_incomplete,
            market=market,
        )

        futures_data = {
            "id": market.id,
            "name": display_name,
            "sport": market.sport.key if market.sport else None,
            "sport_name": market.sport.name if market.sport else None,
            "llm_sport_category": market.llm_sport_category,
            "source": market.source,
            "source_count": source_count,
            "sources": source_names,
            "market_tier": market.market_tier,
            # Queue 310 — canonical market shape, so Discover engagement can be
            # sliced by shape. Previously exposed only on the debug trace.
            # getattr-with-default, NOT a bare attribute read: this serializer
            # runs inside a per-item try/except that downgrades any exception to
            # "skip this market". A hard read therefore does not fail loudly, it
            # silently empties the entire futures pool for every duck-typed
            # market object in the pipeline (gotcha #42 — caught by
            # test_feed_broaden_pass_reuse before it shipped).
            "market_type": getattr(market, "market_type", None),
            "status": market.status,
            "resolution_date": (
                market.resolution_date.isoformat() if market.resolution_date else None
            ),
            # #5752 — when these prices were last seen. NOT `resolution_date`,
            # which is when the question is answered; the two were confused on
            # the US Open final page, where a card an hour stale sat under a
            # hero stamped 20s and nothing on it said so.
            "price_observed_at": _card_price_observed_at(printed_outcomes),
            "top_outcomes": top_outcomes_data,
            **(
                {"preview_outcome_limit": preview_limit}
                if market.id == SUPER_BOWL_2027_BOARD_ID
                else {}
            ),
            **({"full_field_rendered": True} if _full_field_rendered else {}),
            # #2088: served even when null — null is "checked, and they do total
            # 100", which is a different fact from the key being absent (a payload
            # from before this shipped). The client keys its fallback on absence.
            "card_sum_reason": _card_sum_reason,
            "outcome_count": len(market.outcomes),
            "canonical_market_key": market.canonical_market_key,
            "group_id": market.group_id,
            "group_type": market.group_type,
            "discover_card": discover_card,
            "image_url": market.image_url,
            # LAT-P195 (#2614): true raster size, so the client can build a
            # `srcset` from the pixels the photo HAS instead of the conservative
            # lower bound the URL can prove. Null means "not measured yet" and
            # the client falls back to that bound — the same ladder it builds
            # today. Defensive read for the same reason as `market_type` above.
            "image_width": getattr(market, "image_width", None),
            "image_height": getattr(market, "image_height", None),
            "hook_description": effective_hook,
            "temporal_badge": _compute_temporal_badge(
                status=market.status,
                resolution_date=market.resolution_date,
                created_at=market.created_at,
                now=now,
            ),
        }
        _deadline_member = build_deadline_member_contract(
            market_id=market.id,
            name=market.name,
            source=market.source,
            external_id=getattr(market, "external_id", None),
            group_id=market.group_id,
            group_type=market.group_type,
            market_type=getattr(market, "market_type", None),
            status=market.status,
            resolution_date=market.resolution_date,
            description=market.__dict__.get("description"),
            market_metadata=getattr(market, "market_metadata", None),
            outcomes=market.outcomes,
            top_outcomes_data=top_outcomes_data,
            withheld_outcome_ids=_resolve_withheld_ids(
                market, withheld_by_market.get(market.id)
            ),
            stale_outcome_ids=_stale_ids,
            now=now,
        )
        if _deadline_member is not None:
            futures_data["external_id"] = _deadline_member["external_id"]
            futures_data["deadline_member"] = _deadline_member

        # #490: confidence signal (1-3 bars) — mirror of the Discover path.
        # L2-172: record has_closing_line (calibration-ready, not scored) when any
        # outcome carries a captured closing/settled price.
        _conf_signal = confidence_signal(
            source_count=source_count,
            # #4079 numeric half: the STORED column, not the dated badge. This
            # bar means "recently written", and a write is what the per-write
            # delta is actually evidence of.
            has_recent_movement=_legs_moved_since_last_write,
            has_volume=bool(market.volume_24h and float(market.volume_24h) > 0),
            has_closing_line=_outcomes_have_closing_line(sorted_outcomes),
        )
        if _conf_signal:
            futures_data["confidence_tier"] = _conf_signal["tier"]
            futures_data["confidence_score"] = _conf_signal["score"]
            if _conf_signal.get("signals"):
                futures_data["confidence_signals"] = _conf_signal["signals"]

        inline_market_tags = compute_market_tags(
            llm_sport_category=market.llm_sport_category,
            llm_league=getattr(market, "llm_league", None),
            llm_gender=getattr(market, "llm_gender", None),
            llm_level=getattr(market, "llm_level", None),
            market_tier=market.market_tier,
            category=market.category,
            status=market.status,
            source=market.source,
        )
        futures_data["market_tags"] = inline_market_tags

        sort_time = now.timestamp()
        if market.resolution_date:
            days_until = (market.resolution_date - now).total_seconds()
            sort_time = now.timestamp() + max(0, 86400 * 30 - days_until)

        item: dict = {
            "type": "futures",
            "score": personalized_score,
            "_rank_score": rank_score,
            "_raw_market_name": market.name,
            "reason": reason,
            "headline": headline,
            "context_summary": context_summary,
            "data": futures_data,
            "_sort_time": sort_time,
            "_quality_class": quality.quality_class,
            "_quality_family_key": quality.family_key,
            "_quality_story_key": quality.story_key,
            # #1958: the first-page quality floor needs the ladder verdict, and
            # the classifier is the only thing that has it. Re-deriving it later
            # from the SERVED card would lose `external_id` and the full outcome
            # list, so it would be a weaker oracle than the one the server used.
            "_quality_ladder_or_bucket": quality.is_ladder_or_bucket,
        }
        item["_sports_pers_inputs"] = {
            "base_score": (
                base_score
                if type(base_score) in (int, float)
                else float(base_score)
            ),
            "base_rank_score": float(base_rank_score),
            "sport_category": (
                str(market.llm_sport_category)
                if market.llm_sport_category is not None
                else None
            ),
            "outcome_team_ids": [int(tid) for tid in outcome_team_ids_for_p],
            "futures_market_id": int(market.id),
            "sport_key": (
                str(market.sport.key)
                if market.sport and market.sport.key is not None
                else None
            ),
            "outcome_names": [str(n) for n in outcome_names],
        }
        _withhold_unsupported_field_leader(
            item, market, card_outcomes, field_incomplete=_field_incomplete,
            stale_outcome_ids=_stale_ids,
        )
        scored_items.append(item)

    if not _from_shared_cache:
        _mark_sf_stage("scoring_loop")

    if _defer_pers:
        return scored_items

    _personalized_sports_futures: list[dict] = []
    for item in scored_items:
        p_in = item.pop("_sports_pers_inputs", None)
        if p_in is None:
            _personalized_sports_futures.append(item)
            continue

        base_score = p_in["base_score"]
        base_rank_score = p_in["base_rank_score"]
        p_result = compute_futures_multiplier(
            ctx=ctx,
            sport_category=p_in["sport_category"],
            outcome_team_ids=p_in["outcome_team_ids"],
            futures_market_id=p_in["futures_market_id"],
            sport_key=p_in["sport_key"],
            outcome_names=p_in["outcome_names"],
        )
        # CERT-2676, third gate — /sports mode reads the SAME personalization
        # context as Discover (`_load_personalization_context`, one call for
        # both modes), so a reader's Discover swipes reach this floor too. The
        # rule is the same wherever the number is compared to a bar: the
        # swipe-derived downrank sets the ORDER, never the eligibility. No
        # recycle here — this path serves fresh futures only.
        if not my_teams_only and _discover_admission_score(base_score, p_result) < 15:
            continue

        item["score"] = min(98, int(base_score * p_result.multiplier))
        item["_rank_score"] = max(0.0, base_rank_score * p_result.multiplier)
        if p_result.is_personalized:
            item["personalized"] = True
            item["base_score"] = base_score
            item["multiplier"] = round(p_result.multiplier, 2)
            item["personalization_reasons"] = p_result.reasons
        else:
            item.pop("personalized", None)
            item.pop("base_score", None)
            item.pop("multiplier", None)
            item.pop("personalization_reasons", None)
        _personalized_sports_futures.append(item)

    scored_items = _personalized_sports_futures
    # Apply same dedup + caps as full pipeline
    scored_items = _dedupe_futures_by_group_id(scored_items)
    scored_items = cap_low_quality_families(scored_items, cap=1)
    scored_items = diversify_quality_families(
        scored_items,
        exact_family_cap=1,
        story_family_cap=5,
    )
    # #6400 — LAST, after the name-keyed caps: those collapse the same wording,
    # this collapses the same QUESTION across two venues, which no name key can
    # see. Running it on the capped list also keeps its pairwise loop short.
    scored_items = fold_same_question_cards(scored_items)
    return scored_items


async def _discover_fun_admission_market_ids(
    db: AsyncSession,
    now: datetime,
) -> list[int]:
    """Return fun-tagged candidate IDs when ``DISCOVER_FUN_ADMISSION_ENABLED`` is on."""
    from app.utils.discover_fun_tags import discover_fun_admission_market_ids

    return await discover_fun_admission_market_ids(db, now)


async def _compute_ordered_candidate_ids(
    db: AsyncSession,
    now: datetime,
    sport_filter: Optional[str],
    static_tag_filter: Optional[list[str]] = None,
    *,
    category_filter: Optional[str] = None,
    mark_timing=None,
    fun_admission_ids_out: Optional[list[int]] = None,
) -> tuple[list[int], dict[str, int], list[int]]:
    """Run the Discover futures candidate pools and return the ordered ID union.

    This is the user-independent candidate discovery extracted from
    ``_score_futures`` (Queue 285). It depends ONLY on ``now``, ``sport_filter``,
    ``static_tag_filter`` and ``category_filter`` — never on the user, session,
    limit, offset, or personalization — so its output is exactly the ordered, order-preserving
    deduped ``market_ids`` list the feed consumes before loading any ORM rows.

    Both the request-path direct-query fallback (``_score_futures``) and the
    background precompute (``_precompute_discover_candidate_base``) call this, so
    the base a cold page reuses is byte-for-byte the list it would have computed
    inline. Returns ``(market_ids, pool_counts)``; ``pool_counts`` is
    provenance-only (per-lane raw row counts) and never affects ordering.

    ``mark_timing`` (optional) is the ``_score_futures`` timing closure; when
    provided each pool's ``futures.pool_*`` stage is recorded exactly as before.

    Returns ``(market_ids, pool_counts, external_curator_recall_ids)``.
    ``pool_counts`` is provenance-only (per-lane raw row counts).
    ``external_curator_recall_ids`` is the raw external-curator recall lane output
    (a subset of ``market_ids``); the feed applies a recall score/rank bonus to
    these, so it (and the base envelope) must carry it to score identically on a
    base-served build.
    """

    def _mark(stage: str) -> None:
        if mark_timing is not None:
            mark_timing(stage)

    id_filters, pool_specs = _discover_candidate_pool_specs(
        now, sport_filter, static_tag_filter, category_filter
    )

    external_curator_recall_ids = await _external_curator_recall_market_ids(
        db,
        id_filters,
        row_limit=_EXTERNAL_CURATOR_RECALL_POOL_LIMIT,
        market_limit=_EXTERNAL_CURATOR_RECALL_POOL_LIMIT,
        now=now,
    )
    _mark("pool_external_curator_recall")

    external_curator_recall_list = list(external_curator_recall_ids)
    pool_ids: dict[str, list[int]] = {}
    candidate_market_ids: list[int] = list(external_curator_recall_list)
    active_pool_specs: list[tuple[str, Any, int]] = []
    for name, query, limit in pool_specs:
        if _pool_disjoint_from_category(name, category_filter):
            pool_ids[name] = []
            continue
        active_pool_specs.append((name, query, limit))

    union_query = None
    if category_filter and isinstance(db, AsyncSession) and len(active_pool_specs) > 1:
        from app.utils.category_candidate_union import (
            build_category_candidate_union_query,
        )

        union_query = build_category_candidate_union_query(
            id_filters, active_pool_specs
        )

    if union_query is not None:
        result = await db.execute(union_query)
        _mark("pool_category_union")
        buckets: list[list[int]] = [[] for _ in active_pool_specs]
        for pool_idx, market_id in result.all():
            buckets[int(pool_idx)].append(int(market_id))
        for (name, _query, _limit), ids in zip(active_pool_specs, buckets):
            pool_ids[name] = ids
            candidate_market_ids.extend(ids)
    else:
        for name, query, _limit in active_pool_specs:
            result = await db.execute(query)
            _mark(f"pool_{name}")
            ids = list(result.scalars().all())
            pool_ids[name] = ids
            candidate_market_ids.extend(ids)

    from app.utils.discover_fun_tags import is_discover_fun_admission_enabled

    fun_admission_ids: list[int] = []
    if (
        category_filter is None
        and sport_filter is None
        and not static_tag_filter
        and is_discover_fun_admission_enabled()
    ):
        fun_admission_ids = await _discover_fun_admission_market_ids(db, now)
        _mark("pool_fun_admission")
        candidate_market_ids.extend(fun_admission_ids)
    if fun_admission_ids_out is not None:
        fun_admission_ids_out[:] = fun_admission_ids

    seen_market_ids: set[int] = set()
    market_ids: list[int] = []
    for market_id in candidate_market_ids:
        if market_id in seen_market_ids:
            continue
        seen_market_ids.add(market_id)
        market_ids.append(market_id)

    pool_counts = {
        "external_curator_recall": len(external_curator_recall_list),
        **{name: len(ids) for name, ids in pool_ids.items()},
        **(
            {"fun_admission": len(fun_admission_ids)}
            if fun_admission_ids or is_discover_fun_admission_enabled()
            else {}
        ),
        "deduped": len(market_ids),
    }
    return market_ids, pool_counts, external_curator_recall_list


# Both the production candidate builder and the admin pool trace pull the
# external-curator recall lane at this depth.
_EXTERNAL_CURATOR_RECALL_POOL_LIMIT = 80


def _discover_candidate_pool_specs(
    now: datetime,
    sport_filter: Optional[str] = None,
    static_tag_filter: Optional[list[str]] = None,
    category_filter: Optional[str] = None,
) -> tuple[list, list[tuple[str, Any, int]]]:
    """Single source of truth for the Discover futures candidate pools.

    Returns ``(id_filters, pool_specs)`` where ``pool_specs`` is the ORDERED list
    of ``(name, select_query, limit)`` — the exact queries, in the exact
    concatenation order, that build the candidate-ID union. The external-curator
    recall lane is not a plain ``select()`` (it aggregates ground-truth rows) so
    both callers run it separately, first, at
    ``_EXTERNAL_CURATOR_RECALL_POOL_LIMIT``.

    Consumers:
    * ``_compute_ordered_candidate_ids`` — the production builder (request-path
      fallback + the Queue 285 precompute beat).
    * ``_discover_candidate_pool_trace`` — the admin "why is this market not a
      candidate?" trace, which used to keep a private copy of these specs and had
      drifted (Queue 286).

    Depends ONLY on ``now``, ``sport_filter``, ``static_tag_filter`` and
    ``category_filter`` — never on the user, session, limit, offset, or
    personalization. That user-independence is what makes the candidate base
    (``app.utils.candidate_base``) shareable across response-cache keys;
    ``tests/test_feed_candidate_pool_specs.py`` guards it, and ``pool_specs``
    names double as the ``futures.pool_*`` timing stages and the ``pool_counts``
    provenance keys.

    ``category_filter`` is the ``/categories/<slug>`` BROWSE filter and is not a
    looser ``sport_filter``. Two differences, both load-bearing:

    * It matches ``llm_sport_category`` EXACTLY. ``sport_filter`` is a substring
      ``ILIKE``, so ``sport=tennis`` also selects ``table_tennis`` — harmless
      while the matchup exclusion below hid every table-tennis row, and a
      wrong-category page the moment it does not.
    * It drops the head-to-head exclusion. ``% vs %`` keeps game lines out of
      *Discover*, which is a curated feed. A category page is a browse surface
      whose tile promises a count, and for the matchup sports the matchups ARE
      the content: 13,431 of 13,431 open table-tennis markets are ``% vs %``
      named, as are 757 of 758 cricket. Excluding them is what made the largest
      category on the site render an empty page.

    Discover passes no ``category_filter``, so its pools are unchanged.
    """
    base_filters = [
        FuturesMarket.status == "open",
        FuturesMarket.event_id.is_(None),
        or_(
            FuturesMarket.resolution_date.is_(None),
            FuturesMarket.resolution_date >= now,
        ),
    ]
    if not category_filter:
        from app.utils.futures_liveness import BOOK_REFUSED_KEY, VENUE_SETTLED_KEY

        base_filters.extend(
            [
                ~FuturesMarket.name.like("% vs %"),
                ~FuturesMarket.name.like("% vs. %"),
                # Decision 170 / 188 (Nov 13): a market its venue reports closed
                # leaves Discover on the next build. The price writer stamps the
                # report (and clears it if a price comes back); the 48-hour wait
                # in `market_reads_settled` is for grading a market settled, not
                # for featuring it. Category pages keep that rule.
                FuturesMarket.market_metadata[VENUE_SETTLED_KEY].astext.is_(None),
                # Ruling 198-B (Nov 15): a market whose current book the price
                # writer refused on two reads in a row is not featured. It keeps
                # its number, with "As of", on its own page and on category
                # pages (this branch is Discover only). The writer clears the
                # stamp on the first accepted price.
                FuturesMarket.market_metadata[BOOK_REFUSED_KEY].astext.is_(None),
            ]
        )

    id_filters = list(base_filters)
    if category_filter:
        id_filters.append(FuturesMarket.llm_sport_category == category_filter)
    if sport_filter:
        id_filters.append(
            or_(
                FuturesMarket.llm_sport_category.ilike(f"%{sport_filter}%"),
                FuturesMarket.external_id.ilike(f"%{sport_filter}%"),
            )
        )

    if static_tag_filter:
        from app.utils.jsonb_containment import jsonb_contains

        id_filters.append(
            jsonb_contains(FuturesMarket.market_tags, static_tag_filter)
        )

    # Pool 1: sports futures (capped — tier-ordered so best surface first).
    sports_query = (
        select(FuturesMarket.id)
        .where(
            *id_filters,
            FuturesMarket.llm_sport_category.in_(DISCOVER_SPORTS_CATEGORIES),
        )
        .order_by(
            FuturesMarket.market_tier.asc().nulls_last(),
            FuturesMarket.resolution_date.asc().nulls_last(),
            FuturesMarket.id.asc(),
        )
        .limit(80)
    )

    sports_postseason_query = (
        select(FuturesMarket.id)
        .where(
            *id_filters,
            _SPORTS_POSTSEASON_SQL_FILTER,
        )
        .order_by(
            FuturesMarket.resolution_date.asc().nulls_last(),
            FuturesMarket.updated_at.desc().nulls_last(),
            FuturesMarket.id.asc(),
        )
        .limit(80)
    )

    # Pool 1c: broad sports futures with mainstream Discover value.
    sports_editorial_recall_query = (
        select(FuturesMarket.id)
        .where(
            *id_filters,
            FuturesMarket.llm_sport_category.in_(DISCOVER_SPORTS_CATEGORIES),
            _discover_sports_editorial_recall_filter(),
        )
        .order_by(
            FuturesMarket.market_tier.asc().nulls_last(),
            FuturesMarket.volume_24h.desc().nulls_last(),
            FuturesMarket.updated_at.desc().nulls_last(),
            FuturesMarket.id.asc(),
        )
        .limit(80)
    )

    non_sports_filter = or_(
        ~FuturesMarket.llm_sport_category.in_(DISCOVER_SPORTS_CATEGORIES),
        FuturesMarket.llm_sport_category.is_(None),
    )

    # Pool 2a: non-sports futures by liquidity.
    nonsports_query = (
        select(FuturesMarket.id)
        .where(
            *id_filters,
            non_sports_filter,
        )
        .order_by(
            FuturesMarket.volume_24h.desc().nulls_last(),
            FuturesMarket.market_tier.asc().nulls_last(),
            FuturesMarket.id.asc(),
        )
        .limit(120)
    )

    # Pool 2b: non-sports by actual movement (denormalized column).
    nonsports_movement_query = (
        select(FuturesMarket.id)
        .where(
            *id_filters,
            non_sports_filter,
            FuturesMarket.max_movement_24h.isnot(None),
            FuturesMarket.max_movement_24h > 0,
        )
        .order_by(
            FuturesMarket.max_movement_24h.desc().nulls_last(),
            FuturesMarket.volume_24h.desc().nulls_last(),
            FuturesMarket.id.asc(),
        )
        .limit(100)
    )

    # Pool 2c: enriched markets (hook/image present).
    nonsports_enriched_query = (
        select(FuturesMarket.id)
        .where(
            *id_filters,
            non_sports_filter,
            or_(
                FuturesMarket.hook_description.isnot(None),
                FuturesMarket.image_url.isnot(None),
            ),
        )
        .order_by(
            FuturesMarket.hook_generated_at.desc().nulls_last(),
            FuturesMarket.updated_at.desc().nulls_last(),
            FuturesMarket.id.asc(),
        )
        .limit(100)
    )

    # Pool 2d: high-texture editorial recall (folded is_editorial_recall flag).
    nonsports_editorial_recall_query = (
        select(FuturesMarket.id)
        .where(
            *id_filters,
            non_sports_filter,
            _discover_editorial_recall_filter(),
        )
        .order_by(
            FuturesMarket.market_tier.asc().nulls_last(),
            FuturesMarket.volume_24h.desc().nulls_last(),
            FuturesMarket.updated_at.desc().nulls_last(),
            FuturesMarket.id.asc(),
        )
        .limit(80)
    )

    # Pool 2e: soon-resolving markets.
    nonsports_timely_query = (
        select(FuturesMarket.id)
        .where(
            *id_filters,
            non_sports_filter,
            FuturesMarket.resolution_date.isnot(None),
        )
        .order_by(
            FuturesMarket.resolution_date.asc().nulls_last(),
            FuturesMarket.volume_24h.desc().nulls_last(),
            FuturesMarket.id.asc(),
        )
        .limit(80)
    )

    # ORDER IS THE CONTRACT: the concatenation order below is the candidate
    # ordering, and each name doubles as the ``futures.pool_*`` timing stage and
    # the ``pool_counts`` provenance key.
    return id_filters, [
        ("sports", sports_query, 80),
        ("sports_postseason", sports_postseason_query, 80),
        ("sports_editorial_recall", sports_editorial_recall_query, 80),
        ("nonsports_volume", nonsports_query, 120),
        ("nonsports_movement", nonsports_movement_query, 100),
        ("nonsports_enriched", nonsports_enriched_query, 100),
        ("nonsports_editorial_recall", nonsports_editorial_recall_query, 80),
        ("nonsports_timely", nonsports_timely_query, 80),
    ]


async def _score_futures(
    db: AsyncSession,
    now: datetime,
    sport_filter: Optional[str],
    ctx: PersonalizationContext,
    my_teams_only: bool = False,
    my_team_names: Optional[list] = None,
    my_team_sport_categories: Optional[dict[str, set[str]]] = None,
    tag_filter: Optional[list[str]] = None,
    static_tag_filter: Optional[list[str]] = None,
    timing_records: Optional[list[dict[str, float | str]]] = None,
    timing_started_at: float | None = None,
    config: dict[str, float | bool] | None = None,
    capture_base: dict | None = None,
    preloaded_base: dict | None = None,
    broaden_config: dict[str, float | bool] | None = None,
    capture_broadened: dict | None = None,
    category_filter: Optional[str] = None,
    price_refresh: bool = False,
) -> list[dict]:
    """Score and format futures markets for the feed.

    Uses per-category queries to guarantee diversity. A single big query
    sorted by resolution_date is dominated by crypto's 8,955 five-minute
    markets, so we query each category separately.

    LAT-P105 (#1459): ``broaden_config`` + ``capture_broadened`` fuse #1090's
    thin-pool broaden pass into this one. When both are given, the loop gates on
    the RELAXED staleness thresholds and records, per market, whether the strict
    thresholds would also have admitted it. The return value is unchanged — the
    strict pool, exactly what a strict-config call returns — and the relaxed pool
    is written to ``capture_broadened["items"]`` for the caller to merge from.
    Every market is then scored once instead of twice; the measured cost of the
    second scoring was ~383 ms of every cold Discover build.
    """
    if price_refresh and (preloaded_base is None or preloaded_base.get("markets") is None):
        raise ValueError("price refresh requires freshly loaded exact markets")
    timing_previous_at = time.perf_counter()
    config = config or _discover_runtime_config_defaults()
    stale_no_movement_days = float(config.get("stale_no_movement_days", 2))
    no_resolution_stale_days = float(config.get("no_resolution_stale_days", 5))
    # The fused path is live only when the caller supplies BOTH halves: a relaxed
    # config to gate on and somewhere to put the relaxed pool. One without the
    # other would silently widen or silently discard, so it is neither.
    _fused = broaden_config is not None and capture_broadened is not None
    if _fused:
        # The gate runs at the RELAXED thresholds; the strict pair rides along so
        # the same call can answer both questions.
        _gate_no_movement_days = float(
            (broaden_config or {}).get("stale_no_movement_days", stale_no_movement_days)
        )
        _gate_no_resolution_days = float(
            (broaden_config or {}).get(
                "no_resolution_stale_days", no_resolution_stale_days
            )
        )
        _strict_no_movement_days: float | None = stale_no_movement_days
        _strict_no_resolution_days: float | None = no_resolution_stale_days
    else:
        _gate_no_movement_days = stale_no_movement_days
        _gate_no_resolution_days = no_resolution_stale_days
        _strict_no_movement_days = None
        _strict_no_resolution_days = None
    # The relaxed pool, in candidate order. Stays empty on the unfused path.
    broadened_items: list[dict] = []

    # --- Precomputed interestingness cache ---
    # Load all interestingness scores from Redis in one batch after candidate
    # IDs are known (deferred below). The blend weight is controllable via a
    # Redis key so it can be tuned or killed without redeployment.
    _interestingness_cache: dict[int, dict] | None = None
    _interestingness_blend_weight: float = 0.0

    def mark_timing(
        stage: str,
        *,
        since_at: float | None = None,
        update_previous: bool = True,
    ) -> None:
        nonlocal timing_previous_at
        if timing_records is None or timing_started_at is None:
            return
        recorded_at = _record_feed_timing(
            timing_records,
            timing_started_at,
            since_at if since_at is not None else timing_previous_at,
            f"futures.{stage}",
        )
        if update_previous:
            timing_previous_at = recorded_at

    # Base filters + the ordered candidate-ID pools now live in
    # ``_compute_ordered_candidate_ids`` (Queue 285) so both the request-path
    # direct-query fallback and the precompute beat build the identical base.
    # Q480 / CERT-622: ONE shared projection — see `_futures_feed_load_options`.
    # Inlining a second copy here is what let `external_id` be read at this call
    # site and loaded at neither.
    #
    # LAT-P174 (#2143 residual): that factory now builds from
    # ``app/utils/futures_market_snapshot.py``, whose column tuples are ALSO the
    # wire format of the shared hydration artifact read below. So the query and
    # the snapshot cannot disagree about what is loaded, for the same reason the
    # two scorers cannot: there is one list, in one place.
    base_options = _futures_feed_load_options()

    # For my_teams_only: use full Team.name (not alternate_names) to avoid false positives.
    user_team_ids = set(ctx.team_relations.keys()) if ctx.team_relations else set()

    # ux/1070 item 5 — THE SPORTS YOU FOLLOW THAT HAVE NO TEAMS.
    #
    # The futures half below admits a market only when it touches one of the
    # viewer's TEAMS, so a sport played by individuals can never reach it: golf
    # and tennis are not even in `MY_STUFF_ALLOWED_CATEGORIES`. Alex follows PGA
    # golf at 1.0 and this week the site holds a whole tournament grid — Winner,
    # Top 5, Top 10, Top 20, Make the Cut — and his My Stuff could not show one
    # of them, because there is no team in golf to match on (2026-09-04).
    #
    # Subtracting `MY_STUFF_ALLOWED_CATEGORIES` is what keeps this from being a
    # loosening: baseball and football stay on the team-match rule exactly as
    # before, and only a sport with no team dimension is admitted on the follow
    # alone. The rest of the bound lives in `my_stuff_admits_followed_sport`.
    _my_stuff_follow_categories: set[str] = set()
    if my_teams_only:
        _my_stuff_follow_categories = (
            followed_sport_categories(ctx.sport_affinities)
            - MY_STUFF_ALLOWED_CATEGORIES
        )

    # === CANDIDATE-ID BASE (Queue 285) ===
    # The Discover futures candidate pools depend ONLY on (now, sport_filter,
    # static_tag_filter) — never on the user, session, limit, offset, or
    # personalization — so the ordered candidate-ID union is identical across the
    # cold response-cache keys of the SAME anonymous scroll (page one, page two,
    # native 50/200). Read a precomputed, user-independent base so cold pages skip
    # the ~3–6s nine-query candidate discovery; the beat and earlier requests keep
    # it warm. On a missing / stale / invalid base — or the Redis kill switch — run
    # the current inline direct-query path under the existing absolute request
    # deadline (no new blind parallelism, no gather() on this AsyncSession) and
    # publish the freshly-computed base so the next page reuses it. Downstream
    # market/outcome rows are loaded fresh and every runtime filter, scoring,
    # personalization, diversity, and page op run unchanged below.
    from app.utils import candidate_base as _candidate_base
    from app.utils.discover_fun_tags import (
        check_fun_still_ahead,
        check_fun_taste_guard,
        fun_entry_allows_extreme_odds,
        get_fun_market_entry,
        is_discover_fun_admission_enabled as _is_fun_admission_on,
        resolve_fun_effective_category,
    )
    from app.utils.event_awards import grammy_nominee_fields, prefer_grammy_nominee_fields

    # Queue 305 (#1475): the #1090 thin-pool broaden pass re-scores the SAME
    # config-independent candidate base with relaxed staleness windows. When the
    # primary pass hands its already-ordered, already-hydrated markets down via
    # ``preloaded_base``, reuse them instead of re-reading the base and re-issuing
    # the ~494ms three-round-trip ``market_load`` SELECT for rows we already hold.
    # The external-curator recall IDs travel with the markets so the recall scoring
    # bonus is identical. Only the redundant serial DB load is removed — the
    # relaxed scoring loop below still runs (that IS the point of #1090), and
    # membership/order are unchanged (the base is config-independent, so a fresh
    # reload would return the identical rows in the identical order).

    _fun_admission_on = bool(
        not category_filter
        and not sport_filter
        and not static_tag_filter
        and not my_teams_only
        and _is_fun_admission_on()
    )
    fun_admission_ids: set[int] = set()
    if preloaded_base is not None and preloaded_base.get("markets") is not None:
        markets = list(preloaded_base["markets"])
        market_ids = [m.id for m in markets]
        external_curator_recall_ids = set(preloaded_base.get("curator_ids") or ())
        fun_admission_ids = set(preloaded_base.get("fun_admission_ids") or ())
        # Provenance-only stage: records that ZERO candidate-pool AND market-load
        # SQL ran on this reused build.
        mark_timing("market_load_reused")
    else:
        _cb_fun_ids: list[int] = []
        if category_filter:
            # The shared base identity is (sport_filter, static_tag_filter) — it
            # has NO category segment, so a category browse must never read or
            # publish it. Reusing the key would serve Discover's own candidates
            # to a category page, and publishing under it would serve a single
            # category's candidates to Discover. Category browse therefore always
            # takes the direct-query path and publishes nothing; the route-level
            # response cache (which DOES key on category) absorbs the repeats.
            _cb_base_ids, _cb_provenance, _cb_curator_ids = (
                None,
                _candidate_base.PROV_DISABLED,
                None,
            )
        elif _fun_admission_on:
            _cb_base_ids, _cb_provenance, _cb_curator_ids = (
                await _candidate_base.get_candidate_base(
                    now,
                    sport_filter,
                    static_tag_filter,
                    stages=None,
                    fun_admission_ids_out=_cb_fun_ids,
                )
            )
        else:
            _cb_base_ids, _cb_provenance, _cb_curator_ids = (
                await _candidate_base.get_candidate_base(
                    now, sport_filter, static_tag_filter, stages=None
                )
            )
        if _cb_base_ids is not None:
            market_ids = list(_cb_base_ids)
            external_curator_recall_ids = set(_cb_curator_ids or [])
            fun_admission_ids = set(_cb_fun_ids)
            # Provenance-only timing stage — records fresh|last_good and that ZERO
            # candidate-pool SQL ran on this build (no IDs / content recorded).
            mark_timing(f"candidate_base_{_cb_provenance}")
        else:
            candidate_queries_started_at = timing_previous_at
            _compute_kwargs: dict[str, Any] = {
                "category_filter": category_filter,
                "mark_timing": mark_timing,
            }
            if _fun_admission_on:
                _compute_kwargs["fun_admission_ids_out"] = _cb_fun_ids
            (
                market_ids,
                _cb_pool_counts,
                _cb_curator_ids,
            ) = await _compute_ordered_candidate_ids(
                db,
                now,
                sport_filter,
                static_tag_filter,
                **_compute_kwargs,
            )
            external_curator_recall_ids = set(_cb_curator_ids)
            fun_admission_ids = set(_cb_fun_ids)
            mark_timing(
                "candidate_queries",
                since_at=candidate_queries_started_at,
                update_previous=False,
            )
            mark_timing("candidate_dedupe")
            # Publish the freshly-computed base (best-effort, non-blocking) so the
            # next cold page / native shape reuses it — unless the kill switch is set.
            if _cb_provenance != _candidate_base.PROV_DISABLED and market_ids:
                from app.utils.request_cache import schedule_background as _cb_schedule

                # A rejected identity means this filter is not shareable — serve the
                # direct-query result (already computed above) and publish nothing.
                try:
                    _cb_identity = _candidate_base.base_identity(
                        sport_filter, static_tag_filter
                    )
                except _candidate_base.CandidateBaseTagError:
                    _cb_identity = None
                if _cb_identity is not None:
                    _cb_schedule(
                        _candidate_base.publish_candidate_base(
                            _candidate_base.build_envelope(
                                now,
                                _cb_identity,
                                market_ids,
                                pool_counts=_cb_pool_counts,
                                external_curator_recall_ids=_cb_curator_ids,
                                fun_admission_ids=(
                                    _cb_fun_ids if _cb_fun_ids else None
                                ),
                            )
                        )
                    )

        if not market_ids:
            return []

        # LAT-P174 (#2143 residual) — SHARE THE HYDRATION.
        #
        # Measured on production 2026-08-31 for a returning reader (117 recorded
        # impressions), server-side stage header, `x-feed-cache: miss`:
        #
        #     x-feed-elapsed-ms 1533.04
        #     futures.market_load 588.48   futures.scoring_loop 433.64
        #     events 219.28  personalization 113.08  golf 88.19  ranking 41.78
        #
        # 38% of the request, and principal-INDEPENDENT by construction: the
        # only input is the ordered candidate-ID list, which `candidate_base`
        # already shares because the pools depend on `(now, sport_filter,
        # static_tag_filter)` alone. Two principals a second apart issue this
        # identical SELECT and get identical rows — and LAT-P173 measured who
        # pays for that: a returning reader misses BY CONSTRUCTION (any recorded
        # interaction makes `ctx != PersonalizationContext()`, forfeiting both
        # the LAT-P089 shared entry and the LAT-P141 page base), so the reader
        # who uses the product waits 892-1,533ms where a stranger waits 6-28ms.
        #
        # `principal_independent_cache` refused this artifact for a stated
        # reason — "a hydrated ORM row therefore CANNOT enter this cache ...
        # which is why `futures.market_load` is left on the table" — and THAT
        # REFUSAL IS NOT RELAXED HERE. `assert_plain_data` still rejects an ORM
        # instance. What changes is the carrier: the shared value is a plain
        # table of the loaded COLUMN VALUES, and the objects the scoring loop
        # reads are rebuilt per request as inert snapshots holding no session,
        # no identity map and no lazy loaders (#2107, gotcha #6).
        #
        # Staleness is bounded by the shared TTL (60s default). That is strictly
        # tighter than what these same rows already reach a reader through: the
        # anonymous response entry serves 60s fresh plus a 60s stale mirror, and
        # the prices themselves are repolled on a 2-minute cadence. The key
        # carries NO clock component for the same reason `canonical_counts`
        # carries none — LAT-P104 measured a clock-bucketed key throwing away
        # still-fresh entries, and the TTL is the bound here regardless.
        _snapshot_key = (
            "market_load",
            _futures_snapshot.SNAPSHOT_SCHEMA_VERSION,
            _pic.digest_of(str(mid) for mid in market_ids),
        )

        async def _build_market_rows():
            result = await db.execute(
                select(FuturesMarket)
                .options(*base_options)
                .where(FuturesMarket.id.in_(market_ids))
            )
            # `to_plain` folds `price_polled_at` (CERT-949) out of the outcome
            # rows this SELECT just loaded, while they are still hydrated and at
            # no extra query. The obvious alternative — a second
            # `SELECT market_id, MAX(last_updated) … GROUP BY market_id` over the
            # same ids — was written and measured on production at 423 ms warm,
            # ~72% of this whole stage, and thrown away
            # (`OUTCOME_LOAD_ONLY_EXTRA` carries the numbers).
            loaded = result.scalars().unique().all()
            nominee_fields = await grammy_nominee_fields(db, loaded)
            if nominee_fields:
                loaded_ids = {market.id for market in loaded}
                loaded.extend(
                    market for market in nominee_fields.values() if market.id not in loaded_ids
                )
            # #7632. THE DETAIL PAGE'S WITHHELD SET, COMPUTED ONCE FOR THE WHOLE
            # POOL AND CARRIED ON THE ARTIFACT. Here rather than in the
            # serializers because here is the only place with a session, the
            # hydrated rows and a cache in front of it: this builder runs on a
            # shared-cache MISS, so the cost is per BUILD, never per card — the
            # per-card query on `/api/feed` that decision (b) forbids.
            #
            # Four queries at most whatever the pool size, not two per board:
            # both database arms are `IN`-list reads keyed on a bookmaker, so
            # `withheld_price_outcome_ids_for_markets` batches the Kalshi arm to
            # one call and the midpoint arm to one per venue. See its docstring.
            from app.utils.futures_price_screen import load_thin_midpoint_trades

            thin_trades = await load_thin_midpoint_trades(db, loaded)
            withheld = await withheld_price_outcome_ids_for_markets(
                db, loaded, **({"thin_midpoint_trades": thin_trades} if thin_trades else {})
            )
            plain_rows = _futures_snapshot.to_plain(
                loaded, withheld_by_market=withheld, thin_midpoint_trades=thin_trades
            )
            outcome_rows = [
                outcome
                for market in loaded
                for outcome in (market.__dict__.get("outcomes") or ())
            ]
            _expunge_feed_orm_rows(db, loaded)
            _expunge_feed_orm_rows(db, outcome_rows)
            return plain_rows

        # #12529: market_load is in LIVENESS_INERT_NAMESPACES (its TTL is 120s and
        # its age is never charged against the live ceiling / page-base headroom).
        # Opt it out of the 10s ambient warm-rail bound so every 40s live prewarm
        # reuses Redis L2 instead of running a 2.3-4.7s cold Postgres rebuild.
        _snapshot_payload = await _pic.get_or_build(
            "market_load",
            _snapshot_key,
            _build_market_rows,
            max_age_s=_pic.shared_build_ttl_s("market_load"),
        )
        # A payload this build cannot read is a MISS, never an empty feed: an
        # unreadable shape must send us back through the builder, not report
        # that there are no candidate markets (gotcha #53).
        #
        # CERT-615 [P2]: `is_snapshot_payload` now validates every ROW, not just
        # the envelope, so a same-version payload with a malformed row lands
        # here and rebuilds instead of decoding to an empty pool. And it says so
        # — a corrupt shared artifact on the flagship route is an event, not a
        # quietly-absorbed cost ("it returned" is not "it worked").
        if not _futures_snapshot.is_snapshot_payload(_snapshot_payload):
            logger.warning(
                "market_load shared artifact was unreadable — rebuilding "
                "(candidate_ids=%d, payload_type=%s)",
                len(market_ids),
                type(_snapshot_payload).__name__,
            )
            _snapshot_payload = await _build_market_rows()
        markets_by_id = {
            market.id: market
            for market in _futures_snapshot.from_plain(_snapshot_payload)
        }
        markets = [markets_by_id[mid] for mid in market_ids if mid in markets_by_id]
        nominee_fields = await grammy_nominee_fields(
            db, markets, available=markets_by_id.values()
        )
        markets = prefer_grammy_nominee_fields(markets, nominee_fields)
        mark_timing("market_load")

        # Queue 305 (#1475): hand this freshly-loaded, ordered base down to the
        # #1090 broaden re-score so it need not re-issue the market_load SELECT.
        if capture_base is not None:
            capture_base["markets"] = markets
            capture_base["curator_ids"] = set(external_curator_recall_ids)
            capture_base["fun_admission_ids"] = set(fun_admission_ids)

    if not markets:
        return []

    # Build canonical key → source count map for cross-source scoring
    candidate_canonical_keys = {
        market.canonical_market_key for market in markets if market.canonical_market_key
    }
    fresh_source_names = None
    if price_refresh:
        canonical_source_counts, fresh_source_names = await _query_canonical_source_counts(
            db, keys=candidate_canonical_keys
        )
    else:
        canonical_source_counts = await _get_canonical_source_counts(
            db, keys=candidate_canonical_keys
        )
    mark_timing("canonical_counts")

    # #6550: the leader's verb, resolved for the whole pool in one PK SELECT.
    # Placed AFTER the snapshot is rebuilt rather than inside it on purpose —
    # see `_team_names_by_id` for why this is not a column on the wire. Reads
    # `market.outcomes` on rebuilt snapshot rows exactly as the scoring loop
    # below does, so the cached and direct paths answer identically.
    team_names = await _team_names_by_id(db, [o for m in markets for o in m.outcomes])
    mark_timing("team_names")

    # #11493: the division legs the playoff grid has put out of the title, read
    # once per build from the grid's CACHED payload (never built here; a miss
    # keeps every leg). See `grid_out_division_legs`.
    grid_out_legs = await out_legs_by_market(markets)
    mark_timing("grid_out_legs")

    # #11493: the open-field legs the venue has already graded out (Astros 1% on
    # the World Series card), read once per pass — the cached legs carry no
    # grade. See `graded_out_field_legs`.
    graded_out_legs = await graded_out_leg_ids_by_market(db, markets)
    mark_timing("graded_out_legs")

    # --- Load precomputed interestingness scores from Redis ---
    if not price_refresh:
        try:
            # Queue 271: shared client + bounded ops (no per-request pool, no
            # unbounded await on a large MGET). A Redis stall degrades to no-blend.
            from app.utils.request_cache import bounded_redis_call, get_shared_async_redis

            _int_redis = await get_shared_async_redis()
            # A caller may pin the weight for THIS scoring pass only — the
            # ratification diagnostic (LAT-P043) renders one slate at two weights
            # and must not touch the live key to do it. Deliberately an in-process
            # argument rather than a second Redis key: a diagnostic that switches
            # the blend on for real users, even briefly, is the exact accident
            # Alex's dark ruling exists to prevent. Absent from the runtime config
            # defaults, so the served path is byte-identical to before.
            _weight_override = (config or {}).get("interestingness_blend_weight_override")
            # Read the blend weight. ABSENT MEANS DARK — LAT-P043, Alex's ruling of
            # 2026-08-12: the interestingness signal stays off until he has seen a
            # side-by-side and ratified a weight, so the blend requires an explicit
            # key and there is no implicit one.
            #
            # This used to default to 0.2, which made the ruled-OFF state depend on
            # a cache entry surviving. The kill switch lives in a 100 MB Redis under
            # `allkeys-lru` with no TTL (measured 2026-08-12: 36.3 MB used,
            # evicted_keys 0) — so eviction, a flush, or a plan migration would have
            # silently turned the blend back ON, and nothing would have reported it.
            # A switch whose "off" position is the absence of a key fails open.
            # Fail dark instead: to enable the blend, set the key.
            if _weight_override is not None:
                raw_weight = str(_weight_override)
            else:
                _weight_res = await bounded_redis_call(
                    lambda: _int_redis.get("interestingness:blend_weight")
                )
                raw_weight = _weight_res.value if _weight_res.is_ok else None
            if raw_weight is not None:
                try:
                    _interestingness_blend_weight = float(
                        raw_weight.decode()
                        if isinstance(raw_weight, bytes)
                        else str(raw_weight)
                    )
                except (ValueError, TypeError):
                    # An unparsable weight is not a licence to pick one.
                    _interestingness_blend_weight = 0.0
            else:
                _interestingness_blend_weight = 0.0

            if _interestingness_blend_weight > 0:
                _int_keys = [f"interestingness:{mid}" for mid in market_ids]
                if _int_keys:
                    _mget_res = await bounded_redis_call(
                        lambda: _int_redis.mget(_int_keys),
                        treat_none_as_miss=False,
                    )
                    _int_values = _mget_res.value if _mget_res.is_ok else None
                    _interestingness_cache = {}
                    for mid, raw_val in zip(market_ids, _int_values or []):
                        if raw_val is not None:
                            try:
                                parsed = _json_module.loads(
                                    raw_val.decode()
                                    if isinstance(raw_val, bytes)
                                    else raw_val
                                )
                                _interestingness_cache[mid] = parsed
                            except (ValueError, TypeError):
                                pass
        except Exception:
            logger.debug(
                "Interestingness cache load failed — skipping blend", exc_info=True
            )
            _interestingness_cache = None
            _interestingness_blend_weight = 0.0
    mark_timing("interestingness_cache")

    scored_items: list[dict] = []
    # LAT-P105: the strict subset, populated only on the fused path.
    strict_items: list[dict] = []
    for market in markets:
        try:
            is_recycled = False
            # Ruling 188 (#11937): a market nobody is trading never takes a seat.
            # Its number is one the venue's book no longer stands behind.
            if not price_refresh and market_not_trading(market, now):
                continue
            if not my_teams_only and not price_refresh:
                if market.id in ctx.recent_dismissed_futures_ids:
                    continue
                if market.id in ctx.recent_seen_futures_ids:
                    # Exhausted-feed recycling: re-show a stale-but-still-relevant
                    # seen card (penalized below fresh) instead of walling. Otherwise
                    # keep the hard skip that fresh users rely on.
                    if _futures_recycle_eligible(market, ctx, now):
                        is_recycled = True
                    else:
                        continue
                if _should_skip_futures_for_recent_dismissal(
                    market=market,
                    ctx=ctx,
                    my_teams_only=my_teams_only,
                ):
                    continue

            # Skip markets past their resolution date (belt-and-suspenders;
            # base_filters should exclude these at the SQL level, but naive
            # datetime timezone mismatches can let them through — issue #486).
            if market.resolution_date and not price_refresh:
                res_dt = _utc(market.resolution_date)
                if res_dt and res_dt < now:
                    continue

            # UX-P004 class (a): a CONCLUDED tournament whose market carries a
            # NULL resolution_date escapes every gate above — base_filters
            # explicitly admit `resolution_date IS NULL`, and the market keeps
            # being polled so updated_at staleness never fires either. Result:
            # the concluded US Open golf field and the finished World Cup sat on
            # Discover at live-looking probabilities for weeks. The title-implied
            # calendar already existed in market_staleness but was wired only
            # into the debug trace, never into this live path.
            if not price_refresh and _market_title_implied_stale_blocker(
                market.name, market.llm_sport_category, now
            ):
                continue

            # Prepare outcome data for scoring
            outcomes_data = []
            leader_name = None
            leader_prob = None

            # Q480: one condition, one outcome — see the sibling call in the card
            # builder. This is the SCORING half of the same market, so the leg must
            # go here too or the card and its score disagree about what is on it.
            # #4679: sort key — see the sibling in the sports-mode serializer.
            # Truthy is correct here and only here.
            sorted_outcomes = sorted(
                drop_duplicate_legs(market.outcomes, lambda o: o.external_id),
                key=lambda o: float(o.current_probability) if o.current_probability else 0,
                reverse=True,
            )
            # #11493: a division the grid has put out leaves the card the way
            # the venue's graded divisions already do ("AL Central <1%" read as
            # a live chance with all five clubs eliminated).
            sorted_outcomes = drop_out_division_legs(
                sorted_outcomes, grid_out_legs.get(market.id)
            )
            # #11493: and a club the venue graded out of a still-open field
            # ("Houston Astros 1%" on the World Series card, stored is_winner
            # false + api_settlement over a 0.005 residue quote).
            sorted_outcomes = drop_graded_out_legs(
                sorted_outcomes, graded_out_legs.get(market.id)
            )

            # UX-P004 classes (b) + (e): drop ladder rungs whose OWN deadline has
            # passed. A "Before Jul 25, 2026" rung can no longer happen, but it
            # keeps its last traded price and renders as a live 1-3% option. If
            # every rung has expired the whole ladder is dead — leave the surface
            # rather than show a card made entirely of impossible options.
            # UX-P006: pass probabilities too. A past-dated rung priced at or
            # above EXPIRED_RUNG_MAX_PROBABILITY already resolved YES — it is
            # the ladder's answer ("In which month will SpaceX IPO?" -> "June"
            # at 99.95%), not a ghost — and stripping it would hide the leader.
            # #7784: and the observation stamp, because that exemption holds only
            # for a price seen AT OR AFTER the rung's own deadline — a board that
            # stopped repricing months ago has nothing but forecasts on it. Sent
            # from here as well as from the detail page so the two surfaces keep
            # ONE membership rule (#7274); a rung with no stamp is unaffected.
            #
            # 🔴 THROUGH `_outcome_observed_at`, NEVER OFF `o.last_updated`, and
            # that reader's own docstring is the reason: the CACHED path — which
            # is the path nearly every card is served from — rehydrates legs with
            # `price_observed_epoch` and no `last_updated` at all. Read the column
            # directly and every cached leg resolves to "no stamp", the new rule
            # is silently inert exactly where the reader is, and the card goes
            # back to disagreeing with the detail page about membership. A test
            # built on ORM rows cannot see that, because ORM rows carry the
            # column. An outcome with neither carrier answers `None`, which is
            # the honest degradation and leaves such a rung where it is today.
            # CERT-3236: and the GRADE, because a cumulative "Before …" rung
            # settles YES on the day the thing happens — often weeks before its
            # own deadline — and that settlement write is the last time the leg is
            # touched, so the stamp test alone reads the venue's verdict as a
            # stale forecast.
            #
            # 🔴 `getattr` WITH A DEFAULT, AND THE DEFAULT IS LOAD-BEARING: the
            # cached path rebuilds legs from `OUTCOME_ROW_COLUMNS`
            # (`futures_market_snapshot.py`), which carries no `is_winner`, so a
            # rehydrated leg has no such attribute at all — a bare `o.is_winner`
            # would raise `AttributeError` inside the scorer and take the card out
            # (gotcha #42), while the default degrades to "grade unknown", which
            # is exactly today's behaviour. Measured 2026-09-21: none of the 9
            # production boards carrying a newly-hidden winner is in the served
            # feed, so that residue is 0 rows today — it is real all the same and
            # is filed against the snapshot wire rather than patched here.
            expired_rungs = _expired_ladder_rungs(
                [
                    (
                        o.name,
                        float(o.current_probability)
                        if o.current_probability is not None
                        else None,
                        _outcome_observed_at(o),
                        getattr(o, "is_winner", None),
                    )
                    for o in sorted_outcomes
                ],
                now,
            )
            if expired_rungs:
                live_outcomes = [
                    o for o in sorted_outcomes if o.name not in expired_rungs
                ]
                if not live_outcomes:
                    continue
                sorted_outcomes = live_outcomes

            # #7537: and a leg nobody observed when its siblings were observed
            # leaves this list too, so this card's divisor and the detail page's
            # hold the same legs (#7274). Placed against the SAME set the page
            # measures — after the duplicate-leg and expired-rung drops — so the
            # two boards agree on their own newest stamp as well as on the rule.
            # #8237: computed before the drop consumes it, and shared with the
            # divisor gate below — see `_resolve_stale_ids`.
            _stale_ids = _resolve_stale_ids(market, sorted_outcomes)
            sorted_outcomes = _drop_stale_observation_legs(
                market, sorted_outcomes, _stale_ids
            )

            # UX-P011 (#1574): drop outcomes whose price was manufactured by averaging
            # an untradeable book. A 1c-bid / 99c-ask quote midpoints to a confident-
            # looking 50% that nobody would trade at. This runs BEFORE leader selection
            # on purpose: on Oscars Best Casting the phantoms outranked every real
            # price, so the card was not merely overstating confidence — it was naming
            # the wrong leader.
            phantom_keep_mask, phantom_drop_card = classify_fabricated_book(
                [
                    (o.current_probability, o.current_yes_bid, o.current_yes_ask)
                    for o in sorted_outcomes
                ],
                # Polymarket negRisk is the mutually exclusive shape. A
                # polymarket_event bundle is independent CUMULATIVE thresholds
                # ("closes above $200"), which legitimately sum past 100% and must
                # never be judged by the exclusive-sum rule.
                is_exclusive=(market.group_type == "negrisk"),
                # #7808: the venue's OWN exclusivity flag, which is a different
                # question from the negRisk sum gate above — it says "exactly one of
                # these can win", which is what makes "this leg outranks a leg
                # somebody is bidding for" mean anything. A field whose legs can all
                # happen (ten quarterbacks each throwing 40 touchdowns) carries False
                # and is never judged by that clause; measured, it is the only thing
                # sparing six such fields, four of which reach a card.
                field_is_mutually_exclusive=bool(market.mutually_exclusive),
            )
            if phantom_drop_card:
                continue
            if not all(phantom_keep_mask):
                sorted_outcomes = [
                    o
                    for o, keep in zip(sorted_outcomes, phantom_keep_mask)
                    if keep
                ]

            # #7632: the leg the DETAIL PAGE refuses to price leaves too — not
            # just the one nobody observed (`_drop_stale_observation_legs`
            # above). Still before the leader pick, which is the half WTA
            # Singapore needs: the card was NAMING a leader the page withholds.
            #
            # 🔴 AFTER THE PHANTOM FILTER, NOT BESIDE ITS SIBLING, AND THE ORDER
            # IS THE RULE. `classify_fabricated_book` returns a verdict about
            # the WHOLE BOARD — SpaceX's sixteen rungs, every book quoted
            # 1c/99c, is a card that must never ship (Alex, and
            # `test_feed_phantom_midpoint_suppression`). Those same 1c/99c legs
            # are what this function's empty-book arm removes. Run first, it
            # deletes fifteen of the sixteen, the board-level screen then sees
            # one healthy-looking leg, `phantom_drop_card` never fires and the
            # suppressed card REACHES THE FEED. The first cut of #7632 did
            # exactly that and the guard caught it.
            #
            # So a board-level judgement is taken on the whole board, and only
            # then are individual legs removed. This is the same ordering rule
            # `_unlocated_in_broken_field_outcome_ids` obeys inside the arms —
            # it runs last because its gate is a fact about what the other four
            # already took away. A rule that reads the field as a whole cannot
            # be fed a field something else has already thinned.
            #
            # #8237: asked BEFORE the drop, for the reason its own docstring
            # gives — the drop deletes the legs that prove the field is partial,
            # so the divisor computed after it cannot see them.
            _field_incomplete = _field_has_withheld_legs(
                market, sorted_outcomes, stale_ids=_stale_ids
            )
            _had_legs = bool(sorted_outcomes)
            sorted_outcomes = _drop_withheld_price_legs(market, sorted_outcomes)
            # #7586: the page refuses every leg, so there is no card to serve.
            # Before the leader pick, the ranking and the divisor below.
            if _had_legs and not sorted_outcomes:
                continue

            # UX-P126/F5: and neither may an anonymized reserved slot ("Party C",
            # "Coach N") or a ~100% "Other". Same insertion point and the same
            # reasoning as the phantom filter directly above — this is the LAST thing
            # before the top-10 slice and the leader pick, so whatever survives here
            # is what the card is allowed to say.
            sorted_outcomes = display_rank_order(
                sorted_outcomes,
                lambda o: o.name,
                lambda o: (
                    float(o.current_probability) if o.current_probability is not None else None
                ),
            )

            # #4610: nor a rung that contradicts its own ladder. Both serializers
            # print the same card, so this lands in both — a rule that lands in
            # one component is not landed.
            # CERT-2451: the same question, asked before the same drop, for the
            # same reason — see the sports-mode serializer above.
            ladder_refused = ladder_treatment_collapsed(
                sorted_outcomes,
                lambda o: o.name,
                lambda o: (
                    float(o.current_probability) if o.current_probability is not None else None
                ),
                market.name,
            )
            sorted_outcomes = drop_incoherent_ladder_outcomes(
                sorted_outcomes,
                lambda o: o.name,
                lambda o: (
                    float(o.current_probability) if o.current_probability is not None else None
                ),
                market.name,
            )

            # #8826: nor one whose leading rungs are one copied, untraded quote.
            # Both serializers print the same card, so this lands in both (#4610).
            if is_templated_flat_ladder(
                [
                    (o.name, o.current_probability, o.current_yes_bid, o.current_yes_ask)
                    for o in sorted_outcomes
                ],
                market.name,
            ):
                continue
            # #8867: nor a field whose one price is a wide-book midpoint (#4610).
            if is_lone_midpoint_field(
                [
                    (o.current_probability, o.current_yes_bid, o.current_yes_ask)
                    for o in sorted_outcomes
                ],
                _market_exclusivity(market),
            ):
                continue
            if is_placeholder_flat_field(
                [
                    (o.current_probability, o.current_yes_bid, o.current_yes_ask)
                    for o in sorted_outcomes
                ],
                _market_exclusivity(market),
            ):
                continue

            # #6552 — completion happens at the print step, never in place.
            display_names = _card_display_names(sorted_outcomes[:10])

            for o in sorted_outcomes[:10]:  # Score based on top 10 outcomes
                prob = float(o.current_probability) if o.current_probability is not None else None
                change = (
                    float(o.probability_change_24h) if o.probability_change_24h else None
                )
                outcomes_data.append(
                    {
                        # #4079 — see the twin in `_top_outcomes_for_trace`,
                        # including why the read is tolerant.
                        "id": getattr(o, "id", None),
                        "name": o.name,
                        # #4700 — see `_leader_outcome_is_team`.
                        "team_id": getattr(o, "team_id", None),
                        # #6550 — see `_leader_outcome_team_name`.
                        "team_name": team_names.get(getattr(o, "team_id", None)),
                        "probability": prob,
                        "probability_change_24h": change,
                        "dated_movement_24h": _dated_awards_movement_24h(
                            market,
                            getattr(o, "id", None),
                            prob,
                            change,
                            now=now,
                        ),
                        "rank": o.rank,
                        "rank_change_24h": o.rank_change_24h,
                        # #8784 — see `rank_claim_is_evidence`. `change` above
                        # folds a stored 0.0 into None, so it cannot say this.
                        "prior_priced": o.probability_change_24h is not None,
                        "opening_probability": (
                            float(o.opening_probability) if o.opening_probability else None
                        ),
                    }
                )

            if sorted_outcomes:
                leader = sorted_outcomes[0]
                # RAW, the twin of the sports-mode site. Here the equality match
                # lives inside `_market_runtime_filter_trace`, which is handed
                # `outcomes_data` (raw) and this name.
                leader_name = leader.name
                leader_prob = (
                    float(leader.current_probability)
                    if leader.current_probability
                    else None
                )

            # #235 Item 2: segregate a Yes/No parent binary out of a mixed candidate
            # field so the card renders a clean nominee distribution (never a binary
            # merged into a candidate list). Pure binary markets pass through untouched.
            card_outcomes = _strip_mixed_binary_meta(sorted_outcomes)
            # UX-P163: and a ~100% field outcome ("Other") is not merely demoted for
            # this card — it is REMOVED from it. `display_rank_order` above put it at
            # the end, which keeps it out of a top-N slot only while the list is
            # LONGER than N; market 112903 arrived here as exactly three rows, so
            # "the end" was still inside the `[:3]` below.
            #
            # The halving is the reason this is a bug and not a tidy-up. That row's
            # no-bid 1.0 (bid 0.0000 / ask 1.0000) also sat in `_feed_display_scale`'s
            # divisor directly beneath, pushing the surviving sum to exactly 2.0 — the
            # inclusive top of the band — so EVERY number the payload carried was
            # halved: Discover headlined `Democratic Party 43%` on 2026-08-29 while
            # `/api/futures/112903` served 0.855 at the same moment. Dropped BEFORE
            # the scale for that reason. The shared ranker's demote-not-delete
            # contract is deliberate and untouched (`test_other_at_100_leaves_the_top_n`).
            card_outcomes = drop_dominant_field_outcomes(
                card_outcomes,
                lambda o: o.name,
                lambda o: (
                    float(o.current_probability) if o.current_probability is not None else None
                ),
            )
            # Queue 283 (#1487): ONE display-probability basis for this card.
            # _display_scale is the single divisor every VISIBLE surface uses —
            # the mini-list (top_outcomes), the distribution (discover_card), and
            # the headline/context leader copy — so one outcome never renders two
            # numbers. leader_prob stays RAW below for the eligibility filters
            # (is_locked_near_certain / runtime filters); only the COPY leader is
            # scaled, so surfacing/ranking is unchanged.
            _display_scale = _feed_display_scale(
                card_outcomes,
                market.name,
                mutually_exclusive=_market_exclusivity(market),
                field_complete=not _field_incomplete,
                market=market,
            )
            display_leader_prob = _scale_display_probability(leader_prob, _display_scale)
            _display_comparisons = normalized_field_comparisons(
                market,
                [
                    {
                        "id": o.id,
                        "name": o.name,
                        "probability": o.current_probability,
                        "opening_probability": getattr(o, "opening_probability", None),
                        "probability_change_24h": getattr(
                            o, "probability_change_24h", None
                        ),
                        "is_winner": getattr(o, "is_winner", None),
                        "resolution_source": getattr(o, "resolution_source", None),
                    }
                    for o in card_outcomes
                ],
                field_complete=not _field_incomplete,
                now=now,
            )

            # #13097 (Rulings 272: A / 273: B): when fun-market admission is
            # switched on and this market was admitted by the fun pool (real
            # lifetime trading + taste guard + still ahead), derive its Discover
            # subject from the fun tag rather than a misfiled llm_sport_category
            # and keep curated longshots from being dropped purely for extreme
            # odds while still enforcing every liveness/staleness/book gate.
            _admitted_fun_entry = None
            _allow_fun_extreme_odds = False
            effective_sport_category = market.llm_sport_category
            if (
                not price_refresh
                and not category_filter
                and not sport_filter
                and not static_tag_filter
                and not my_teams_only
                and market.id in fun_admission_ids
            ):
                _candidate_fun_entry = get_fun_market_entry(market.id)
                if _candidate_fun_entry is not None:
                    _fun_taste_ok, _ = check_fun_taste_guard(market.name)
                    _fun_ahead_ok, _ = check_fun_still_ahead(
                        title=market.name,
                        status=market.status,
                        resolution_date=market.resolution_date,
                        sport_category=_candidate_fun_entry.discover_category,
                        market_metadata=market.market_metadata,
                        now=now,
                        event_date=_candidate_fun_entry.event_date,
                    )
                    if _fun_taste_ok and _fun_ahead_ok:
                        _admitted_fun_entry = _candidate_fun_entry
                        _allow_fun_extreme_odds = fun_entry_allows_extreme_odds(
                            _admitted_fun_entry
                        )
                        effective_sport_category = resolve_fun_effective_category(
                            market.llm_sport_category, _admitted_fun_entry
                        )

            # --- Staleness filters ---
            # Keep serving-time exclusions on the same helper used by admin trace
            # output so stale/debug decisions cannot drift.
            runtime_filters = _market_runtime_filter_trace(
                market,
                outcomes_data,
                leader_name,
                leader_prob,
                now,
                sport_category=effective_sport_category,
                newest_outcome_at=_price_poll_stamp(market),
                stale_no_movement_days=_gate_no_movement_days,
                no_resolution_stale_days=_gate_no_resolution_days,
                strict_no_movement_days=_strict_no_movement_days,
                strict_no_resolution_stale_days=_strict_no_resolution_days,
                allow_extreme_odds=_allow_fun_extreme_odds,
            )
            if not price_refresh and not runtime_filters["eligible"]:
                continue
            # LAT-P105: on the unfused path the gate WAS the strict gate, so
            # everything that got here is strict-eligible.
            _strict_eligible = runtime_filters.get("eligible_strict", True)

            # #921: drop markets with no REAL price — every outcome null/zero (dead)
            # OR even the top outcome below the 0.5% display floor (rounds to 0% — the
            # "0% on active markets" junk). Genuine even-odds / longshot-leader races
            # are far above the floor and stay eligible.
            if market.outcomes and has_no_real_price(
                [o["probability"] for o in outcomes_data]
            ):
                continue

            # #8363: a range ladder held with its middle missing cannot say what
            # is likely — "<26m 57% / 32m+ 43%" reads the Polymarket-listed
            # 26-29m and 29-32m as 0%, and the one-winner divisor inflates the
            # two held legs to fill their mass. Read off every STORED leg against
            # the venue's own count, before any drop thins the field.
            if market.outcomes and range_ladder_missing_middle(
                (o.name for o in market.outcomes),
                (market.market_metadata or {}).get("market_count"),
            ):
                continue

            # #1004: drop unresolved markets pinned at a dead-extreme price (leader
            # >=99% or <=1%) with no live interest — the lone "100%"/"0%" junk cards
            # Manus flagged. Guarded: a genuine near-certain mover (>=10pt 24h swing)
            # or a high-volume market stays eligible.
            _locked_near_certain = bool(
                not price_refresh
                and not _allow_fun_extreme_odds
                and market.outcomes
                and is_locked_near_certain(
                    leader_prob,
                    max(
                        (
                            abs(o["probability_change_24h"])
                            for o in outcomes_data
                            if o.get("probability_change_24h") is not None
                        ),
                        default=None,
                    ),
                    float(market.volume_24h) if market.volume_24h is not None else None,
                    outcome_probabilities=[
                        float(o.current_probability)
                        for o in sorted_outcomes
                        if o.current_probability is not None
                    ],
                )
            )
            if _locked_near_certain and not runtime_filters["checks"].get(
                "deadline_family_near_certain_mover_exception"
            ):
                continue

            # Get source count from canonical key
            source_count = 1
            if market.canonical_market_key:
                source_count = canonical_source_counts.get(market.canonical_market_key, 1)

            # #3513: printed vs interpreted — see `_score_sports_mode_futures`.
            display_name = fill_market_display_name_blank(
                futures_reader_name(market),
                leader_name,
                outcome_count=len(outcomes_data),
            )
            # #6470 — read off the RAW name: `display_name` is that string with
            # this very word removed, so deriving it from the cleaned title would
            # ask the question after deleting the answer.
            deadline_preposition = elided_trailing_preposition(market.name)

            highlight_result = compute_futures_highlight(
                market_tier=market.market_tier,
                sport_category=effective_sport_category,
                resolution_date=market.resolution_date,
                outcomes=outcomes_data,
                source_count=source_count,
                now=now,
                market_name=market.name,
                volume_24h=market.volume_24h,
                curation_score_adj=market.__dict__.get("curation_score_adj", 0) or 0,
                refused_opening_ids=unpriced_opening_ids(market),
            )

            top_mover_name = highlight_result.top_mover_name
            # #4079 — the DATED move. This is the Discover path: the three
            # movement chips Alex photographed (`The Game Awards`, `Meta`,
            # `US bank failure`) were composed here, off the per-write delta
            # this loop used to read. See `_dated_movement_change`.
            top_mover_change = _dated_movement_change(
                market,
                outcomes_data,
                top_mover_name,
                now=now,
                comparisons=_display_comparisons,
            )

            (
                top_surprise_name,
                top_surprise_change,
                top_surprise_opened_at,
            ) = _biggest_move_from_opening(outcomes_data, market, _display_comparisons)

            # #6219 — decided on the RAW names, before the humanization below;
            # the card's rows carry raw outcome names.
            top_surprise_is_printed = _outcome_is_drawn_on_card(
                top_surprise_name, outcomes_data
            )
            top_mover_is_printed = _outcome_is_drawn_on_card(
                top_mover_name, outcomes_data
            )

            # D1 clause b (#4066) — read the RAW names, before humanization.
            # #4146 — THE PRINTED PERCENTS ARE COMPUTED BEFORE THE SENTENCES,
            # because the sentences have to state them. This block used to sit
            # below the three composers, so the only percent they could put in a
            # sentence was one they derived themselves, and eleven of forty-five
            # live cards stated a number their own card did not print. Nothing
            # here reads anything the composers produce; ordering change only.
            # card_outcomes + _display_scale computed above (Queue 283) so the
            # headline/context leader copy shares the mini-list's basis.
            # Build compact futures data for the feed. #235 Item 2: null the 24h
            # movement badge for near-0% outcomes — a thin placeholder nominee ticking
            # a few tenths of a point is not a "mover" (the "+0.3% on a 0% outcome"
            # display class).
            # UX-P005 class (a): the DISPLAY rank is the outcome's position in
            # this probability-sorted list, not the stored `rank` column. On
            # 2026-08-06, 14 of 61 feed-surfaced markets carried rank=1 on an
            # outcome that was not the probability leader — any consumer that
            # trusts the stored column (native list ordering, "the favorite")
            # names the wrong winner while the probabilities beside it disagree.
            # #5809: bound ONCE — see the sibling serializer. `price_observed_at`
            # below is the age of exactly these rows, so they may not be selected
            # twice.
            printed_outcomes = card_outcomes[:CARD_PRICE_AGE_LEG_COUNT]
            top_outcomes_data = [
                {
                    "id": o.id,
                    "name": _card_outcome_name(o),
                    # #6256 — the twin of the `_score_sports_mode_futures` site.
                    # Same predicate as `displayed_price_stamp`, so the printed
                    # numbers and the age mark cannot drift apart here either.
                    "probability": (
                        float(o.current_probability)
                        if _outcome_prints_a_price(o)
                        else None
                    ),
                    "rank": position,
                    # #4079 NUMERIC HALF — dated, on a readable scale, or
                    # absent. The twin of the `_score_sports_mode_futures`
                    # site, which carries the reasoning; `MOVER_MIN_PROBABILITY`
                    # stays in front of it so a thin nominee ticking a few
                    # tenths is still not a mover (#235 item 2), and the dating
                    # and the scale test each narrow that set further.
                    "movement": (
                        _dated_movement_on_card_scale(
                            market, o, _display_scale, now, _display_comparisons
                        )
                        if float(o.current_probability or 0) >= MOVER_MIN_PROBABILITY
                        else None
                    ),
                }
                # Show top 3 in feed card
                for position, o in enumerate(printed_outcomes, start=1)
            ]
            # See the sibling scorer: the confidence bar asks whether this market
            # is being written, which the stored column answers.
            _legs_moved_since_last_write = any(
                o.probability_change_24h
                and float(o.current_probability or 0) >= MOVER_MIN_PROBABILITY
                for o in printed_outcomes
            )

            # The pre-humanization names, for `_printed_affirmative_percent`:
            # after the rewrite below a "Yes" row restates the question.
            _raw_card_names = [o["name"] for o in top_outcomes_data]
            # Humanize Yes/No outcome names for feed card display (BR49)
            top_outcomes_data = humanize_outcome_names_for_feed(
                top_outcomes_data, market.name
            )

            # Normalize probabilities for independent binary markets (gotcha #58).
            # Use the ALL-outcomes sum to distinguish mutually-exclusive markets
            # (sum ~100-150%) from threshold/cumulative markets (sum >>200%).
            # Threshold markets (e.g. "rank 3+", "rank 4+") have non-exclusive
            # outcomes whose raw probabilities are meaningful — normalizing them
            # flattens an 81% leader to 33% when the top 3 are all high.
            top_outcomes_data = _normalize_feed_probabilities(
                top_outcomes_data,
                card_outcomes,
                market.name,
                mutually_exclusive=_market_exclusivity(market),
                field_complete=not _field_incomplete,
                market=market,
            )
            mark_futures_card_rows(market, top_outcomes_data)
            _full_field_rendered = bool(top_outcomes_data) and all(
                o.get("rendered_percent") is not None for o in top_outcomes_data
            )
            # #2088 criterion 3: the printed percents and the reason they may not
            # total 100. AFTER the scale, so the rule sees the displayed basis.
            _card_sum_reason = _apply_card_percents(top_outcomes_data)

            affirmative_probability = binary_affirmative_probability(outcomes_data)
            _printed_leader = _printed_leader_percent(top_outcomes_data)
            _printed_runner_up = _printed_runner_up_percent(top_outcomes_data)
            # #7844 — see the matching line in the other card builder above.
            _field_is_a_race = _card_field_is_a_race(market, top_outcomes_data)
            _printed_affirmative = _printed_affirmative_percent(
                top_outcomes_data, _raw_card_names
            )

            # Humanize Yes/No outcome names for display (BR49).
            # Scoring/filtering above uses the raw names; display-facing
            # generators below use humanized versions so headlines read
            # "Anthropic leads at 69%" instead of "Yes leads at 69%".
            # …and #6552's completed club label is applied in the same step,
            # so the raw `*_name` above stays the lookup key it has to be.
            _even_two_way = _is_even_two_way_board(
                outcomes_data, _printed_leader, _printed_runner_up, _field_is_a_race
            )
            _h_leader = _printed_outcome_name(leader_name, display_names, market.name, top_outcomes_data)
            _h_mover = _printed_outcome_name(
                top_mover_name, display_names, market.name
            )
            _h_surprise = _printed_outcome_name(
                top_surprise_name, display_names, market.name
            )

            headline = (
                generate_futures_headline(
                    highlight_reasons=highlight_result.reasons,
                    top_mover_name=_h_mover,
                    top_mover_change=top_mover_change,
                    top_surprise_name=_h_surprise,
                    top_surprise_change=top_surprise_change,
                    top_surprise_is_printed=top_surprise_is_printed,
                    top_mover_is_printed=top_mover_is_printed,
                    leader_name=_h_leader,
                    leader_is_team=_leader_outcome_is_team(outcomes_data),
                    leader_team_name=_leader_outcome_team_name(outcomes_data),
                    leader_is_ladder_rung=_leader_is_ladder_rung(outcomes_data, market.name),
                    leader_deadline_preposition=deadline_preposition,
                    leader_probability=display_leader_prob,
                    rendered_leader_percent=_printed_leader,
                    rendered_runner_up_percent=_printed_runner_up,
                    card_field_is_a_race=_field_is_a_race,
                    source_count=source_count,
                    market_name=display_name,
                    affirmative_probability=affirmative_probability,
                    rendered_affirmative_percent=_printed_affirmative,
                    top_surprise_opened_at=top_surprise_opened_at,
                    now=now,
                    even_two_way_tie=_even_two_way,
                )
                or highlight_result.primary_reason
            )
            context_summary = generate_futures_context_summary(
                headline=headline,
                highlight_reasons=highlight_result.reasons,
                market_name=display_name,
                leader_name=_h_leader,
                leader_is_team=_leader_outcome_is_team(outcomes_data),
                leader_team_name=_leader_outcome_team_name(outcomes_data),
                leader_is_ladder_rung=_leader_is_ladder_rung(outcomes_data, market.name),
                leader_deadline_preposition=deadline_preposition,
                leader_probability=display_leader_prob,
                rendered_leader_percent=_printed_leader,
                rendered_runner_up_percent=_printed_runner_up,
                card_field_is_a_race=_field_is_a_race,
                source_count=source_count,
                affirmative_probability=affirmative_probability,
                rendered_affirmative_percent=_printed_affirmative,
                top_mover_change=top_mover_change,
                top_surprise_change=top_surprise_change,
                top_surprise_opened_at=top_surprise_opened_at,
                now=now,
                even_two_way_tie=_even_two_way,
            )

            quality = classify_market_quality(
                market_name=market.name,
                sport_category=effective_sport_category,
                outcome_names=[o.name for o in market.outcomes if o.name],
                external_id=market.external_id,
                status=market.status,  # R6: resolved sports never surface
            )
            if not price_refresh and quality.quality_class == "suppress":
                continue
            if not price_refresh and _should_skip_futures_for_recent_dismissal(
                market=market,
                quality=quality,
                ctx=ctx,
                my_teams_only=my_teams_only,
            ):
                continue

            # Detect stale hooks early so explanation scoring uses the
            # effective (possibly suppressed) hook, not the raw DB value.
            effective_hook = market.hook_description
            if effective_hook and is_hook_stale(
                hook_description=effective_hook,
                hook_generated_at=market.hook_generated_at,
                hook_leader_at_generation=market.hook_leader_at_generation,
                current_leader_name=leader_name,
                current_leader_probability=leader_prob,
                market_metadata=market.market_metadata,
                now=now,
            ):
                effective_hook = None

            base_score = apply_quality_score(highlight_result.score, quality)
            base_score = apply_explanation_quality_score(
                base_score,
                hook_description=effective_hook,
                headline=headline,
                quality=quality,
            )
            _awards_gravity_deferred = (
                "awards_gravity_deferred" in highlight_result.reasons
            )
            _effective_curator_recall = (
                market.id in external_curator_recall_ids
                and not _awards_gravity_deferred
            )
            base_score = _apply_external_curator_recall_score(
                base_score,
                highlight_result.reasons,
                is_external_curator_recall=_effective_curator_recall,
            )
            if _awards_gravity_deferred and market.id in external_curator_recall_ids:
                highlight_result.reasons.append(
                    "external_curator_recall_deferred_awards"
                )
            # One accessor, four consumers below: the score adjustment, the
            # personalization feature tokens, the card-archetype axes, and the
            # public `discover_llm` payload. v1 profiles read natively; v2
            # profiles are adapted to the v1 shape (#1808).
            discover_llm_metadata = _get_discover_llm_view(
                market.market_metadata,
                outcome_names=(outcome.name for outcome in market.outcomes),
            )
            llm_score_adjustment = _discover_llm_score_adjustment(discover_llm_metadata)
            # #13100 (Ruling 277: A): a far-out quiet awards market whose gravity
            # is deferred gets no positive discover_llm_score lift above its
            # futures_highlights score (negative penalties still apply). When the
            # gate opens (<=45 days or moved), the lift returns automatically.
            _effective_llm_score_adjustment = (
                0
                if (_awards_gravity_deferred and llm_score_adjustment > 0)
                else llm_score_adjustment
            )
            if _effective_llm_score_adjustment:
                base_score = max(
                    0, min(98, base_score + _effective_llm_score_adjustment)
                )
                highlight_result.reasons.append(
                    f"discover_llm_score:{_effective_llm_score_adjustment:+d}"
                )
            elif _awards_gravity_deferred and llm_score_adjustment > 0:
                highlight_result.reasons.append("discover_llm_score_deferred_awards")

            # === UNCAPPED ORDERING SCORE (de-saturated) === #141/Item 1
            # Mirror the display pipeline WITHOUT the flat-98 clamps so distinct
            # high-signal cards keep a strict order instead of tying at 98 and
            # falling back to a recency tiebreak. The display `score` and every
            # `personalized_score`-based filter stay capped; only the final feed
            # sort consumes `_rank_score`. Curation is already folded into
            # highlight_result.raw_score (applied before the highlight cap).
            rank_score = quality_score_rank(highlight_result.raw_score, quality)
            rank_score = explanation_score_rank(
                rank_score,
                hook_description=effective_hook,
                headline=headline,
                quality=quality,
            )
            if _effective_curator_recall:
                rank_score += _EXTERNAL_CURATOR_RECALL_SCORE_BONUS
            if _effective_llm_score_adjustment:
                rank_score = max(0.0, rank_score + _effective_llm_score_adjustment)

            # === INTERESTINGNESS BLEND ===
            # Read precomputed interestingness from Redis and blend with base_score.
            # Weight is controllable via Redis key (default 0.2, kill switch at 0).
            if _interestingness_cache is not None:
                cached_entry = _interestingness_cache.get(market.id)
                if cached_entry is not None and _interestingness_blend_weight > 0:
                    i_score = cached_entry.get("score", 0)
                    # DISPLAY chain — de-saturated (#143/RANK-3 Item 1 follow-up,
                    # L2-79). The legacy `* 100` was the #142 double-scale bug: the
                    # cached interestingness score is ALREADY 0-100 (the scorer
                    # normalizes to 0-100; see market_interestingness /
                    # precompute_interestingness), so `i_score * 100` inflated the
                    # blend target to ~6000-8000 and the +15 cap ALWAYS bound — every
                    # cache-hit card gained a constant +15 display bump (bounded
                    # 0-98), which SATURATED the top of the feed at 98 and defeated
                    # the personalized_score<15 / <55 serving filters (the +15 lifted
                    # every card over the floor). Blend two 0-100 quantities directly,
                    # matching the ranking chain below. The +15 cap stays as a genuine
                    # (now rarely-binding) bound on how much interestingness can lift
                    # a card's DISPLAY score over its base.
                    #
                    # Serving-filter thresholds (<15 / <55) are UNCHANGED. The fix
                    # restores those filters to their intended behavior: a boring-base
                    # card only clears the floor if interestingness genuinely lifts it,
                    # instead of every card being rescued by the constant +15. The
                    # served page is not floor-starved (audit_feed_quality BEFORE:
                    # 48 items, tail score 78, 0 boring, 20/20 explanation coverage),
                    # so top-N composition is backfilled from the deep high-score
                    # bench while only low-signal cards the bug wrongly rescued drop.
                    pre_blend = base_score
                    blended = (
                        base_score * (1 - _interestingness_blend_weight)
                        + i_score * _interestingness_blend_weight
                    )
                    # Cap: interestingness can add at most 15 points over base
                    base_score = min(blended, pre_blend + 15)
                    base_score = max(0, min(98, base_score))
                    # RANKING chain — de-saturated (#143/RANK-3 Item 1). Two fixes
                    # vs #141:
                    #   1. The cached interestingness score is ALREADY 0-100 (the
                    #      scorer normalizes to 0-100; see market_interestingness and
                    #      precompute_interestingness which caches result.score). The
                    #      prior `* 100` treated it as 0-1, inflating the blend target
                    #      to ~6000-8000 so the +15 cap ALWAYS bound → every card got
                    #      a constant +15 and weight changes could not re-order the
                    #      feed (the RANK-2 saturation finding, #142). Blend two 0-100
                    #      quantities directly.
                    #   2. NO +15 uplift cap on the ranking chain: the blend weight w
                    #      is now the ONLY bound on interestingness' ordering
                    #      influence, so weight changes genuinely re-order the top-K.
                    # Kill switch preserved by the `_interestingness_blend_weight > 0`
                    # guard above (w=0 → this block is skipped → identical ordering).
                    # The DISPLAY chain above intentionally keeps its bounded (+15
                    # cap, 0-98 clamp) behavior so display-score filters are
                    # unperturbed.
                    rank_blended = (
                        rank_score * (1 - _interestingness_blend_weight)
                        + i_score * _interestingness_blend_weight
                    )
                    rank_score = max(0.0, rank_blended)
                    i_reasons = cached_entry.get("reasons") or []
                    if abs(base_score - pre_blend) >= 0.5:
                        delta = base_score - pre_blend
                        delta_label: int | float = (
                            int(delta) if float(delta).is_integer() else round(delta, 1)
                        )
                        highlight_result.reasons.append(f"interestingness:{delta_label:+g}")

            if quality.reasons:
                highlight_result.reasons.extend(f"quality:{r}" for r in quality.reasons)

            # Apply personalization multiplier
            outcome_team_ids = [o.team_id for o in market.outcomes if o.team_id is not None]

            # my_teams_only: skip futures that don't involve the user's teams
            if my_teams_only:
                market_sport_key = market.sport.key if market.sport else None
                _market_category = market.llm_sport_category or (
                    _personalization_category_from_sport_key(market_sport_key)
                )
                # ux/1070 item 5: a FOLLOWED sport with no team dimension is
                # admitted on its own account, inside the tournament window and
                # never as an award. See `_my_stuff_follow_categories` above.
                # `_utc` because a market rehydrated from the shared snapshot can
                # arrive naive, and a naive/aware compare raises inside the loop
                # rather than answering the question.
                _followed_sport_market = my_stuff_admits_followed_sport(
                    category=_market_category,
                    market_tier=market.market_tier,
                    resolution_date=_utc(market.resolution_date),
                    followed_categories=_my_stuff_follow_categories,
                    now=now,
                    name=market.name,
                    # Already loaded — `outcome_team_ids` above walks the same
                    # list, so the field and freshness tests cost no read.
                    outcome_count=len(market.outcomes or []),
                    # WHEN THE PRICES WERE POLLED — `MAX(outcome.last_updated)`,
                    # folded per market by `to_plain` and carried on the row as
                    # `price_polled_at` (`DERIVED_MARKET_COLUMNS`).
                    # NOT `market.updated_at`: that column is `onupdate` on ANY
                    # write and the six-hourly hook enricher bumps it without
                    # touching a price, which is CERT-949 and is why this reads
                    # a derived value instead of a free one.
                    # `__dict__.get` because a market rehydrated from a snapshot
                    # written by an older build has no such key and must read as
                    # UNKNOWN (⇒ not admitted), never as fresh. `_utc` for the
                    # same naive/aware reason as `resolution_date`.
                    priced_at=_utc(market.__dict__.get("price_polled_at")),
                )
                if not _followed_sport_market:
                    # Skip Tier 3 sports — same filter as events to avoid false
                    # positives from name collisions. BR42/BR43.
                    if (
                        market_sport_key
                        and market_sport_key not in MY_STUFF_ALLOWED_SPORT_KEYS
                    ):
                        continue
                    # Also filter by llm_sport_category for markets without a sport FK
                    if not market_sport_key and market.llm_sport_category:
                        if market.llm_sport_category not in MY_STUFF_ALLOWED_CATEGORIES:
                            continue

                matched_by_id = bool(set(outcome_team_ids) & user_team_ids)

                # Fall back to outcome name matching when team_ids aren't linked.
                # BR53: require sport-category match to prevent cross-sport false
                # positives (e.g., "Aliya Boston" matching "Boston Bruins" via
                # token overlap, or "Believers: Boston Red Sox" Sports Emmy
                # matching a baseball team).
                matched_by_name = False
                if not matched_by_id and my_team_names:
                    market_cat = market.llm_sport_category
                    if not market_cat and market_sport_key:
                        market_cat = _personalization_category_from_sport_key(
                            market_sport_key
                        )
                    for o in market.outcomes:
                        if o.name:
                            for team_name in my_team_names or []:
                                if _team_name_matches(team_name, o.name):
                                    # Verify sport compatibility (BR53)
                                    if my_team_sport_categories and market_cat:
                                        team_cats = my_team_sport_categories.get(team_name)
                                        if team_cats and market_cat not in team_cats:
                                            continue  # sport mismatch — skip
                                    matched_by_name = True
                                    break
                        if matched_by_name:
                            break

                if (
                    not matched_by_id
                    and not matched_by_name
                    and not _followed_sport_market
                ):
                    continue

            # Collect matched outcome details for "why is this here?" context
            matched_outcomes_list = []
            if my_teams_only and user_team_ids:
                market_cat_for_match = market.llm_sport_category
                if not market_cat_for_match and (market.sport and market.sport.key):
                    market_cat_for_match = _personalization_category_from_sport_key(
                        market.sport.key
                    )
                for o in market.outcomes:
                    is_match = False
                    if o.team_id and o.team_id in user_team_ids:
                        is_match = True
                    elif my_team_names and o.name:
                        for team_name in my_team_names or []:
                            if _team_name_matches(team_name, o.name):
                                # BR53: sport-category check for name-matched outcomes
                                if my_team_sport_categories and market_cat_for_match:
                                    team_cats = my_team_sport_categories.get(team_name)
                                    if team_cats and market_cat_for_match not in team_cats:
                                        continue
                                is_match = True
                                break
                    if is_match:
                        matched_outcomes_list.append(
                            {
                                # Served as `matched_outcomes` — a reader's own
                                # team, so it may not be printed half-named.
                                "name": _card_outcome_name(o),
                                "probability": (
                                    float(o.current_probability)
                                    if o.current_probability
                                    else None
                                ),
                                "rank": o.rank,
                                # #4079 numeric half — `matched_outcomes` is a
                                # reader's own team, which is the last row that
                                # should carry an undatable "today" number.
                                #
                                # 🔴 NOT `_dated_movement_on_card_scale`, AND
                                # THAT IS THE RULE RATHER THAN AN OMISSION. The
                                # scale test exists because a raw move may not be
                                # printed beside a normalized percent; the
                                # `probability` three lines up is the RAW
                                # `current_probability`, unscaled, on every card
                                # including a normalized one. Raw beside raw is
                                # like-with-like, so this row keeps its number on
                                # exactly the cards the four scaled sites give up.
                                # A sweep that "finishes the job" here deletes a
                                # supported claim.
                                "movement": dated_movement_points(
                                    market,
                                    o.id,
                                    o.current_probability,
                                    o.probability_change_24h,
                                    now=now,
                                ),
                            }
                        )

            outcome_names = [o.name for o in market.outcomes if o.name]
            # Derive the feature tokens once and hand them to the semantic
            # derivation, which is a filter over them (LAT-P224).
            _pers_feature_tokens = _discover_feature_tokens(
                item_name=market.name,
                category=market.llm_sport_category,
                item_type="futures",
            )
            p_result = compute_futures_multiplier(
                ctx=ctx,
                sport_category=market.llm_sport_category,
                outcome_team_ids=outcome_team_ids,
                futures_market_id=market.id,
                sport_key=market.sport.key if market.sport else None,
                outcome_names=outcome_names,
                feature_tokens=list(_pers_feature_tokens)
                + list(
                    _discover_semantic_tokens(
                        item_name=market.name,
                        category=market.llm_sport_category,
                        item_type="futures",
                        feature_tokens=_pers_feature_tokens,
                    )
                )
                + _discover_llm_feature_tokens(discover_llm_metadata),
            )
            personalized_score = min(98, int(base_score * p_result.multiplier))
            # Personalization multiplies the ORDERING score last (uncapped). #141/Item 1.
            rank_score = max(0.0, rank_score * p_result.multiplier)

            # Recycled (previously-seen) cards rank below fresh ones, so they only
            # surface when the fresh pool can't fill the page (implicit serving floor).
            if is_recycled:
                personalized_score = max(1, int(personalized_score - FEED_RECYCLE_PENALTY))
                rank_score = max(1.0, rank_score - FEED_RECYCLE_PENALTY)

            # #1927, wide half — the "Nah" category hard filter for futures
            # stood here (`continue` on the `sport_nah` reason, no override).
            # Retired on Alex's 2026-09-17 ruling: the Nah is a rank signal.
            # `personalized_score` / `rank_score` above already carry its
            # penalty; the admission number below holds it out, so neither the
            # 55 bar nor the 15 bar can re-create the deletion.
            #
            # CERT-2676, futures side — same rule as the event gate above: a
            # rank-only downrank may set the ORDER and may not decide
            # eligibility. Both bars below read the admission score, which still
            # carries the onboarding "if it's wild" penalty that the 55 bar is
            # there to enforce; the category dismissal and the Nah term are
            # added back. The recycle penalty stays applied to both, since a
            # recycled card ranking below fresh ones IS an implicit serving
            # floor by design.
            admission_score = _discover_admission_score(
                base_score, p_result, recycled=is_recycled
            )

            # "If it's wild" — higher bar for low-affinity futures too
            is_low_affinity = any("sport_suppress" in r for r in p_result.reasons)
            if not price_refresh and is_low_affinity and not my_teams_only and admission_score < 55:
                continue

            # Filter low-signal futures (my_teams_only shows everything)
            if not price_refresh and not my_teams_only and admission_score < 15:
                continue

            reason = generate_futures_reason(
                market_name=display_name,
                highlight_reasons=highlight_result.reasons,
                top_mover_name=_h_mover,
                top_mover_change=top_mover_change,
                top_surprise_name=_h_surprise,
                top_surprise_change=top_surprise_change,
                top_surprise_is_printed=top_surprise_is_printed,
                top_mover_is_printed=top_mover_is_printed,
                leader_name=_h_leader,
                leader_is_team=_leader_outcome_is_team(outcomes_data),
                leader_team_name=_leader_outcome_team_name(outcomes_data),
                leader_is_ladder_rung=_leader_is_ladder_rung(outcomes_data, market.name),
                leader_deadline_preposition=deadline_preposition,
                leader_probability=display_leader_prob,
                rendered_leader_percent=_printed_leader,
                rendered_runner_up_percent=_printed_runner_up,
                card_field_is_a_race=_field_is_a_race,
                source_count=source_count,
                affirmative_probability=affirmative_probability,
                rendered_affirmative_percent=_printed_affirmative,
                top_surprise_opened_at=top_surprise_opened_at,
                now=now,
                even_two_way_tie=_even_two_way,
            )

            source_names = (
                (fresh_source_names if fresh_source_names is not None else (_canonical_source_names_cache or {})).get(
                    market.canonical_market_key, [market.source]
                )
                if market.canonical_market_key
                else [market.source]
            )
            # #235 Item 2: card_outcomes has the mixed Yes/No meta stripped; movement
            # nulled for near-0% placeholder nominees.
            # Queue 283 (#1487): scale the distribution to the SAME display basis
            # as top_outcomes (via _display_scale) so a leader never renders two
            # probabilities across the mini-list and the distribution. Archetype
            # classification keys on count/name/movement, not probability
            # magnitude, so scaling does not change the chosen card format.
            all_outcomes_for_card = [
                {
                    # Printed as `discover_card.distribution_outcomes[].label`.
                    "name": _card_outcome_name(o),
                    "probability": _scale_display_probability(
                        (
                            float(o.current_probability)
                            if o.current_probability is not None
                            else None
                        ),
                        _display_scale,
                    ),
                    # #4079 numeric half — the served distribution number is
                    # dated by the same subtraction as the badge, on the same
                    # `_display_scale` that scaled the probability one line up,
                    # or it is absent.
                    "movement": (
                        _dated_movement_on_card_scale(
                            market, o, _display_scale, now, _display_comparisons
                        )
                        if float(o.current_probability or 0) >= MOVER_MIN_PROBABILITY
                        else None
                    ),
                    # NOT served (see the sibling scorer): the archetype's
                    # format choice stays on the stored column.
                    "movement_stored": (
                        float(o.probability_change_24h)
                        if o.probability_change_24h is not None
                        and float(o.current_probability or 0) >= MOVER_MIN_PROBABILITY
                        else None
                    ),
                }
                for o in card_outcomes
            ]
            for outcome, row in zip(card_outcomes, all_outcomes_for_card, strict=True):
                row["source_mark"] = futures_card_source_mark(market, outcome, row)
            is_effectively_resolved = market.status == "resolved"
            discover_card = classify_discover_card_archetype(
                name=market.name,
                category=market.llm_sport_category,
                outcomes=all_outcomes_for_card,
                outcome_count=len(card_outcomes),
                source_count=source_count,
                sources=source_names,
                group_id=market.group_id,
                group_type=market.group_type,
                canonical_market_key=market.canonical_market_key,
                discover_llm=discover_llm_metadata,
                resolved=is_effectively_resolved,
                status=market.status,
                ladder_treatment_refused=ladder_refused,
                # #7844 half two — see the matching line in the sibling scorer.
                field_is_a_race=_field_is_a_race,
                # #10374 — see the matching line in the sibling scorer.
                resolution_date=market.resolution_date,
            )

            _annotate_distribution_allocations(
                discover_card, card_outcomes, market.name,
                mutually_exclusive=_market_exclusivity(market),
                field_complete=not _field_incomplete,
                market=market,
            )

            futures_data = {
                "id": market.id,
                "name": display_name,
                "sport": market.sport.key if market.sport else None,
                "sport_name": market.sport.name if market.sport else None,
                "llm_sport_category": market.llm_sport_category,
                "source": market.source,
                "source_count": source_count,
                "sources": source_names,
                "market_tier": market.market_tier,
                # Queue 310 — canonical market shape (see the sibling serializer,
                # including why this is a defensive read).
                "market_type": getattr(market, "market_type", None),
                "status": market.status,
                "resolution_date": (
                    market.resolution_date.isoformat() if market.resolution_date else None
                ),
                # #5752 — see the sibling serializer. Both futures cards carry
                # the age or neither does; a rail that discloses on one route and
                # not the other is the defect, not half a fix.
                "price_observed_at": _card_price_observed_at(printed_outcomes),
                "top_outcomes": top_outcomes_data,
                **({"full_field_rendered": True} if _full_field_rendered else {}),
                # #10090 market previews: the divisor `top_outcomes` was printed
                # on (`_feed_display_scale`). A venue preview is a RAW price, so
                # a Discover card overlays one only when this is exactly 1.0;
                # absent (an older payload) overlays nothing.
                "display_scale": _display_scale,
                # #2088: served even when null — see the note on the other
                # serializer. Null means "checked"; absent means "pre-#2088 build".
                "card_sum_reason": _card_sum_reason,
                "outcome_count": len(market.outcomes),
                "canonical_market_key": market.canonical_market_key,
                "group_id": market.group_id,
                "group_type": market.group_type,
                "discover_card": discover_card,
                "image_url": market.image_url,
                # LAT-P195 (#2614): see the sibling serializer. Both surfaces
                # carry it or the Sports hero silently keeps the old ladder.
                "image_width": getattr(market, "image_width", None),
                "image_height": getattr(market, "image_height", None),
                "hook_description": effective_hook,
                "temporal_badge": _compute_temporal_badge(
                    status=market.status,
                    resolution_date=market.resolution_date,
                    created_at=market.created_at,
                    now=now,
                ),
            }
            _deadline_member = build_deadline_member_contract(
                market_id=market.id,
                name=market.name,
                source=market.source,
                external_id=getattr(market, "external_id", None),
                group_id=market.group_id,
                group_type=market.group_type,
                market_type=getattr(market, "market_type", None),
                status=market.status,
                resolution_date=market.resolution_date,
                description=market.__dict__.get("description"),
                market_metadata=getattr(market, "market_metadata", None),
                outcomes=market.outcomes,
                top_outcomes_data=top_outcomes_data,
                withheld_outcome_ids=_resolve_withheld_ids(market),
                stale_outcome_ids=_stale_ids,
                now=now,
            )
            if _deadline_member is not None:
                futures_data["external_id"] = _deadline_member["external_id"]
                futures_data["deadline_member"] = _deadline_member

            # #490: data-driven confidence signal (1-3 bars) from signals already on
            # the card — source count, recent movement, real volume. None -> no glyph.
            # L2-172: record has_closing_line (calibration-ready, not scored) when any
            # outcome carries a captured closing/settled price.
            _conf_signal = confidence_signal(
                source_count=source_count,
                # #4079 numeric half: the STORED column — see the sibling
                # scorer. A dated badge going quiet may not dim a liveness bar.
                has_recent_movement=_legs_moved_since_last_write,
                has_volume=bool(market.volume_24h and float(market.volume_24h) > 0),
                has_closing_line=_outcomes_have_closing_line(sorted_outcomes),
            )
            if _conf_signal:
                futures_data["confidence_tier"] = _conf_signal["tier"]
                futures_data["confidence_score"] = _conf_signal["score"]
                if _conf_signal.get("signals"):
                    futures_data["confidence_signals"] = _conf_signal["signals"]
            if discover_llm_metadata:
                futures_data["discover_llm"] = {
                    "topic": discover_llm_metadata.get("topic"),
                    "subtopic": discover_llm_metadata.get("subtopic"),
                    "archetype": discover_llm_metadata.get("archetype"),
                    "audience_scope": discover_llm_metadata.get("audience_scope"),
                    "salience_score": discover_llm_metadata.get("salience_score"),
                    "junk_flags": discover_llm_metadata.get("junk_flags") or [],
                    "comparison_axes": discover_llm_metadata.get("comparison_axes") or [],
                }
            # Attach interestingness metadata to feed item data
            if _interestingness_cache is not None:
                cached_entry = _interestingness_cache.get(market.id)
                if cached_entry is not None:
                    futures_data["interestingness_score"] = cached_entry.get("score")
                    futures_data["interestingness_reasons"] = cached_entry.get("reasons")

            # Compute market_tags on-the-fly
            inline_market_tags = compute_market_tags(
                llm_sport_category=market.llm_sport_category,
                llm_league=getattr(market, "llm_league", None),
                llm_gender=getattr(market, "llm_gender", None),
                llm_level=getattr(market, "llm_level", None),
                market_tier=market.market_tier,
                category=market.category,
                status=market.status,
                source=market.source,
            )
            futures_data["market_tags"] = inline_market_tags

            # Tag filter: skip futures that don't match requested tags
            if tag_filter:
                if not all(t in inline_market_tags for t in tag_filter):
                    continue

            if matched_outcomes_list:
                futures_data["matched_outcomes"] = matched_outcomes_list

            # Add resolved metadata for markets that have effectively settled
            if is_effectively_resolved:
                futures_data["resolved"] = True
                # Printed as the winner's name on the card (#6552).
                futures_data["winner"] = display_names.get(leader_name, leader_name)
                futures_data["winner_opening_probability"] = leader_opening

            # Sort time: higher-tier markets and markets resolving soon get priority.
            # Reuse the tz-normalized res_dt — subtracting the RAW resolution_date
            # (which can be naive) from tz-aware `now` raises TypeError and, without
            # the per-item guard below, would wipe the entire futures pass (#1091).
            sort_time = now.timestamp()
            if market.resolution_date:
                res_dt = _utc(market.resolution_date)
                if res_dt:
                    # Closer resolution = more timely
                    days_until = (res_dt - now).total_seconds()
                    sort_time = now.timestamp() + max(0, 86400 * 30 - days_until)

            item = {
                "type": "futures",
                "score": personalized_score,
                "_rank_score": rank_score,
                "_raw_market_name": market.name,
                "reason": reason,
                "headline": headline,
                "context_summary": context_summary,
                "data": futures_data,
                "_sort_time": sort_time,
                "_quality_class": quality.quality_class,
                "_quality_family_key": quality.family_key,
                "_quality_story_key": quality.story_key,
                # #1958: the first-page quality floor needs the ladder verdict, and
                # the classifier is the only thing that has it. Re-deriving it later
                # from the SERVED card would lose `external_id` and the full outcome
                # list, so it would be a weaker oracle than the one the server used.
                "_quality_ladder_or_bucket": quality.is_ladder_or_bucket,
            }
            if _admitted_fun_entry is not None:
                item["_fun_tags"] = list(_admitted_fun_entry.sub_tags)
                item["_fun_bucket"] = _admitted_fun_entry.fun_bucket
            if ladder_refused:
                item["_refused_ladder_leg_ages"] = {
                    _card_outcome_name(o): (
                        ts.isoformat() if (ts := _outcome_observed_at(o)) else None
                    )
                    for o in card_outcomes
                }
            if runtime_filters["checks"].get("deadline_family_q8_saved") or (
                _locked_near_certain
                and runtime_filters["checks"].get(
                    "deadline_family_near_certain_mover_exception"
                )
            ):
                item["_q8_family_only_admission"] = True
                item["_q8_scored_now"] = now.isoformat()
            personalization_trace = _build_personalization_trace(
                ctx=ctx,
                item_type="futures",
                category=market.llm_sport_category,
                base_score=base_score,
                final_score=personalized_score,
                p_result=p_result,
            )
            if personalization_trace:
                item["personalization_trace"] = personalization_trace

            if p_result.is_personalized:
                item["personalized"] = True
                item["base_score"] = base_score
                item["multiplier"] = round(p_result.multiplier, 2)
                item["personalization_reasons"] = p_result.reasons

            if is_recycled:
                item["recycled"] = True

            _withhold_unsupported_field_leader(
                item, market, card_outcomes, field_incomplete=_field_incomplete,
                stale_outcome_ids=_stale_ids,
            )
            scored_items.append(item)
            # LAT-P105: on the fused path `scored_items` is the RELAXED pool, so
            # the strict pool is collected alongside it in the same candidate
            # order. The two lists share item objects; nothing between here and
            # the caller's merge mutates one, and the merge keeps them disjoint
            # (the broadened pool contributes only IDs the strict pool lacks).
            if _fused and _strict_eligible:
                strict_items.append(item)
        except Exception as _score_err:
            # One malformed market (bad datetime, missing field, etc.) must
            # never wipe the entire futures pass — skip it and keep the rest
            # (#1091 pattern, mirrors _score_events).
            logger.warning(
                "Feed: skipping futures market %s — scoring error: %s",
                getattr(market, "id", "?"),
                _score_err,
            )
            continue
    mark_timing("scoring_loop")

    if price_refresh:
        # Hydrate every requested leaf independently. Existing parent/group
        # membership belongs to the held page, not this price response.
        return scored_items

    def _dedupe_and_cap(items: list[dict]) -> list[dict]:
        # Dedup by group_id: keep only the highest-scoring market per group.
        # Polymarket sub-markets sharing a group_id represent the same real-world
        # question (e.g., "Who wins Best Picture?" x 10 nominee markets).
        items = _dedupe_futures_by_group_id(items, now=now)
        items = cap_low_quality_families(items, cap=1)
        items = diversify_quality_families(
            items,
            exact_family_cap=1,
            story_family_cap=5,
        )
        # #6400 — LAST, after the name-keyed caps: those collapse the same
        # wording, this collapses the same QUESTION across two venues, which no
        # name key can see. Running it on the capped list also keeps its
        # pairwise loop short.
        return fold_same_question_cards(items)

    if _fused:
        # Both pools go through the IDENTICAL dedupe + caps the single pool used
        # to. Running them separately is what makes the fused output equal to the
        # two-pass output: the caps are a function of the pool they see, and the
        # two passes always saw different pools.
        relaxed_pool = scored_items
        scored_items = _dedupe_and_cap(strict_items)
        mark_timing("caps")
        broadened_items = _dedupe_and_cap(relaxed_pool)
        if capture_broadened is not None:
            capture_broadened["items"] = broadened_items
        # The whole broaden pass, now, under its own name. The pass this replaced
        # was ~383ms and carried NO stage mark at all, which is why it survived
        # four latency cycles that were reading the same header. A key that exists
        # only on the fused path also means production can be asked directly
        # whether the fused path is live, instead of inferring it from a
        # subtraction.
        mark_timing("broaden_finalize")
    else:
        scored_items = _dedupe_and_cap(scored_items)
        mark_timing("caps")

    return scored_items


_canonical_source_counts_cache: Optional[dict[str, int]] = None
_canonical_source_names_cache: Optional[dict[str, list[str]]] = None
_canonical_source_counts_ts: float = 0.0
_CANONICAL_CACHE_TTL = 300  # 5 minutes

# Championship probability cache (for stakes weighting)
_champ_prob_cache: Optional[dict[int, float]] = None
_champ_prob_cache_ts: float = 0.0
_CHAMP_PROB_CACHE_TTL = champ_cache.TTL_SECONDS  # 5 minutes, one number for L1 and L2


#: #10772 — one lock per event loop, so concurrent cold builds in one process
#: run the query once. Keyed by loop because an `asyncio.Lock` that has waited
#: is bound to that loop, and tests run many.
_champ_prob_locks: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock]" = (
    weakref.WeakKeyDictionary()
)


def _champ_prob_l1() -> Optional[dict[int, float]]:
    if _champ_prob_cache is not None and champ_cache.is_fresh(_champ_prob_cache_ts):
        return _champ_prob_cache
    return None


async def _get_championship_probabilities(db: AsyncSession) -> dict[int, float]:
    """Return {team_id: max_championship_probability} for all teams with championship futures.

    Queries market_tier=1 (championship) futures outcomes with a linked team_id.
    Cached for 5 minutes since championship odds change slowly.

    #10772: the map is global, so the per-process dict (L1) now falls through
    to a SHARED slot (L2, `utils/championship_probs_cache.py`) before querying.
    The query was 1.1 s mean, 25 s max, and ran once per process per 5 minutes.
    L1 inherits the slot's `computed_at`, so the age bound stays 300 s whichever
    level answers.
    """
    global _champ_prob_cache, _champ_prob_cache_ts
    cached = _champ_prob_l1()
    if cached is not None:
        return cached

    loop = asyncio.get_running_loop()
    lock = _champ_prob_locks.get(loop)
    if lock is None:
        lock = _champ_prob_locks[loop] = asyncio.Lock()
    async with lock:
        # A build that waited on the lock finds the holder's answer here.
        cached = _champ_prob_l1()
        if cached is not None:
            return cached

        shared = champ_cache.read()
        if shared is not None:
            _champ_prob_cache, _champ_prob_cache_ts = shared
            return _champ_prob_cache

        computed_at = time.time()
        cache = await _query_championship_probabilities(db)
        _champ_prob_cache = cache
        _champ_prob_cache_ts = computed_at
        champ_cache.write(cache, computed_at)
        return cache


async def _query_championship_probabilities(db: AsyncSession) -> dict[int, float]:
    from sqlalchemy import text

    result = await db.execute(text("""
            SELECT fo.team_id, MAX(fo.current_probability) AS max_prob
            FROM futures_outcomes fo
            JOIN futures_markets fm ON fo.market_id = fm.id
            WHERE fm.market_tier = 1
              AND fm.status = 'open'
              AND fo.team_id IS NOT NULL
              AND fo.current_probability IS NOT NULL
              AND fo.current_probability > 0
            GROUP BY fo.team_id
        """))
    return {row.team_id: float(row.max_prob) for row in result.all()}


def _canonical_source_universe_cte():
    """Every DISTINCT ``futures_markets.source``, as a loose index scan.

    LAT-P093. The obvious spelling — ``SELECT DISTINCT source FROM
    futures_markets`` — reads all 871,381 rows to return four, which would cost
    more than the aggregate this module is removing. Postgres has no native
    index skip scan before 18, so this is the standard recursive emulation over
    ``ix_futures_markets_source``: take the smallest source, then repeatedly ask
    for the smallest source strictly greater than the last. One ``LIMIT 1``
    index probe per distinct value, plus one to terminate.

    Measured on production 2026-08-26: **4 rows, 24.7ms, 135 buffers.**

    Why this exists at all rather than a literal ``("kalshi", "polymarket",
    "datagolf", "odds_api")``: four sources is a fact about today, not a
    contract. A written-down list under-counts silently the day a fifth source
    ships — the market simply stops earning its cross-source scoring bonus, and
    a wrong count has exactly the same type as a right one (gotcha #53). The
    table is the only honest authority for what sources exist.
    """
    seed = (
        select(FuturesMarket.source.label("source"))
        .where(FuturesMarket.source.isnot(None))
        .order_by(FuturesMarket.source)
        .limit(1)
        .cte("canonical_source_universe", recursive=True)
    )
    _next = aliased(FuturesMarket)
    step = select(
        select(_next.source)
        .where(_next.source > seed.c.source)
        .order_by(_next.source)
        .limit(1)
        .scalar_subquery()
        .label("source")
    ).where(seed.c.source.isnot(None))
    return seed.union_all(step)


def _canonical_source_pairs_stmt(keys: set[str]):
    """The (key, source) pairs behind a candidate key set — as index probes.

    LAT-P093 replaces the grouped ``count(DISTINCT source)`` here because the
    aggregate's cost tracks the number of DUPLICATE rows, which is the one
    quantity that grows without bound. Production 2026-08-26: 345,334 rows
    carrying a canonical key, behind 747 distinct keys and 4 distinct sources —
    ~462 rows per key to produce at most four short strings.

    ``EXPLAIN (ANALYZE, BUFFERS)`` over a real 150-key candidate set:

        before  Aggregate (Sorted)  rows=150  1522.3ms  shared hit=70,779
                  -> Index Only Scan ix_fm_canonical_source_count  rows=302,027
        after   Aggregate           rows=150    27.7ms  shared hit= 2,118
                  -> Index Only Scan ix_fm_canonical_source_count  loops=600

    Both were run against production and returned **byte-identical results over
    all 150 keys** — same counts, same sorted source names, zero diffs.

    The shape is a semi-join over the (keys x sources) grid: each ``EXISTS`` is
    one ``LIMIT 1`` probe of the covering partial index
    ``ix_fm_canonical_source_count (canonical_market_key, source)``, so the work
    is O(keys x sources) and no longer O(rows behind those keys).

    The keys are enumerated as a ``VALUES`` list rather than bound as an array:
    a bind followed by a cast is the asyncpg hazard this repo has already been
    bitten by, and ``VALUES`` needs neither.

    ⚠️ **The LATERAL is load-bearing — do not flatten it.** Written as a plain
    cross join with the ``EXISTS`` in the outer ``WHERE``, the planner pulls the
    semi-join up and hashes it, which puts an Aggregate over the FULL index back
    underneath: cost 89,601, 872,813 planned rows, and **2.3-3.2s measured on
    production** — slower than the aggregate this replaces. Measured, not
    feared: that flattened form was written first and its plan is in the
    LAT-P093 report. Correlating inside a LATERAL is what keeps it a nested loop
    of ``LIMIT 1`` probes.
    """
    universe = _canonical_source_universe_cte()
    candidates = values(
        column("canonical_market_key", String), name="candidate_keys"
    ).data([(key,) for key in sorted(keys)])

    # `.correlate()` is not decoration. Without it SQLAlchemy cannot tell that
    # `candidates` is supplied by the enclosing LATERAL, so it renders the whole
    # VALUES list a SECOND time inside the EXISTS as an independent FROM entry —
    # a cross join whose EXISTS is true whenever ANY candidate key carries the
    # source. That answer is wrong for every key, and it is wrong in the
    # direction that looks healthy (every key gets every source). The guard is
    # mechanical: `test_candidate_keys_appear_exactly_once` counts the VALUES
    # list in the compiled SQL.
    probe = (
        select(literal(1))
        .where(
            FuturesMarket.canonical_market_key == candidates.c.canonical_market_key,
            FuturesMarket.source == universe.c.source,
        )
        .correlate(candidates, universe)
        .exists()
    )

    per_key_sources = (
        select(universe.c.source.label("source"))
        .where(universe.c.source.isnot(None), probe)
        .lateral("candidate_sources")
    )

    return select(
        candidates.c.canonical_market_key,
        per_key_sources.c.source,
    ).select_from(candidates.join(per_key_sources, true()))


def _canonical_source_counts_unkeyed_stmt():
    """The whole-table map, for the admin trace/debug callers only.

    Deliberately still the group-by. It is off the request path — feed scoring
    always passes candidate keys — so it inherits no rewrite that nothing
    measured it needing, and the ``keys=None`` contract (EVERY key, not just the
    ones someone asked about) stays trivially readable.
    """
    return (
        select(
            FuturesMarket.canonical_market_key,
            func.count(func.distinct(FuturesMarket.source)).label("source_count"),
            func.array_agg(func.distinct(FuturesMarket.source)).label("sources"),
        )
        .where(FuturesMarket.canonical_market_key.isnot(None))
        .group_by(FuturesMarket.canonical_market_key)
    )


async def _query_canonical_source_counts(
    db: AsyncSession,
    keys: Optional[set[str]],
) -> tuple[dict[str, int], dict[str, list[str]]]:
    """Return ``(counts, source-names)`` for canonical market keys — no caching,
    no globals. Extracted (#2143) so the keyed and unkeyed branches share the
    entry point while caching on entirely different terms.

    LAT-P093 splits the two branches' QUERIES apart as well, because they are
    answering different questions at different scales. The keyed branch is the
    cold-build hot path and probes; the unkeyed branch is the admin trace and
    still groups. See ``_canonical_source_pairs_stmt``.
    """
    if keys is not None:
        # #6517: a key that does not denote one question cannot say how many
        # venues carry that question. Dropped BEFORE the query, so the coarse
        # buckets — which are also the expensive ones, 1,419 rows behind
        # `politics::championship:2027` alone — are not scanned to discover it.
        # Every caller already falls back to `1` / `[market.source]` on a
        # missing key, which is the honest answer.
        keys = {key for key in keys if _canonical_key_identifies_one_question(key)}

        # An empty candidate set means "nothing to ask", never "ask about
        # everything". Falling through would emit the unkeyed group-by over all
        # 345,334 keyed rows on behalf of a caller that wanted zero of them.
        if not keys:
            return {}, {}

        result = await db.execute(_canonical_source_pairs_stmt(keys))
        names: dict[str, list[str]] = {}
        for row in result.all():
            names.setdefault(row.canonical_market_key, []).append(row.source)
        # The pairs arrive grouped-and-ordered by construction (the CTE walks
        # sources ascending), but the sort is kept explicit: `names` is a
        # contract other callers read, and it must not depend on a plan detail.
        names = {key: sorted(sources) for key, sources in names.items()}
        counts = {key: len(sources) for key, sources in names.items()}
        return counts, names

    result = await db.execute(_canonical_source_counts_unkeyed_stmt())
    # #6517: the same refusal as the keyed branch above. This branch feeds the
    # admin trace (`/api/admin/discover-quality/trace`), which must report the
    # source count the feed actually scored on, not a second opinion about it.
    rows = [
        row
        for row in result.all()
        if _canonical_key_identifies_one_question(row.canonical_market_key)
    ]
    counts = {row.canonical_market_key: row.source_count for row in rows}
    names = {
        row.canonical_market_key: sorted(row.sources) if row.sources else []
        for row in rows
    }
    return counts, names


async def _get_canonical_source_counts(
    db: AsyncSession,
    keys: Optional[set[str]] = None,
) -> dict[str, int]:
    """Get source counts for canonical market keys.

    The full map is cached for trace/debug callers. Feed scoring passes the
    candidate keys so it does not group the entire futures market table on a
    cold worker.
    """
    import time

    global _canonical_source_counts_cache, _canonical_source_names_cache, _canonical_source_counts_ts
    now = time.time()
    if (
        _canonical_source_counts_cache is not None
        and (now - _canonical_source_counts_ts) < _CANONICAL_CACHE_TTL
    ):
        if keys is None:
            return _canonical_source_counts_cache
        return {
            key: count
            for key, count in _canonical_source_counts_cache.items()
            if key in keys
        }

    if keys is not None and not keys:
        return {}

    if keys is not None:
        # #2143: the keyed branch is the HOT one — feed scoring reaches it on
        # every cold build and it cost 683-702ms per request in the 2026-08-24
        # two-principal decomposition. Note what the branch below does NOT do:
        # it never populates `_canonical_source_counts_cache`, because a keyed
        # result is a PARTIAL map and storing it as the full one would silently
        # answer "no sources" for every key outside that candidate set. So the
        # cache this function already has is, on the path that matters,
        # unreachable by construction — not misconfigured, unreachable.
        #
        # The correct shared unit is therefore the (key set → counts) pair, not
        # the whole table. The candidate key set comes from candidate-base v2,
        # which is itself principal-independent, so two principals in the same
        # window present the SAME set and share the answer; a different set
        # simply misses and rebuilds, which can never be wrong.
        from app.utils.principal_independent_cache import (
            digest_of as _shared_digest_of,
            get_or_build as _shared_get_or_build,
        )

        async def _build_keyed() -> list:
            counts, names = await _query_canonical_source_counts(db, keys)
            # A list-of-two-dicts, not a tuple: the shared store round-trips
            # through deepcopy and a plain-data walk, and a list keeps the
            # returned shape identical on the stored and freshly-built paths.
            return [counts, names]

        pair = await _shared_get_or_build(
            "canonical_counts",
            ("keys", _shared_digest_of(keys)),
            _build_keyed,
        )
        cache, names_cache = pair[0], pair[1]
        _canonical_source_names_cache = {
            **((_canonical_source_names_cache or {})),
            **names_cache,
        }
        return cache

    cache, names_cache = await _query_canonical_source_counts(db, keys)

    _canonical_source_counts_cache = cache
    _canonical_source_names_cache = names_cache
    _canonical_source_counts_ts = now
    return cache


def _ensure_feed_diversity(
    items: list[dict],
    target_size: int,
    event_pct: float = 0.4,
) -> list[dict]:
    """
    Ensure the feed has a healthy mix of events and futures.

    The feed should lead with real games when available. Without this,
    futures can dominate because they get "resolving soon" + "multi source"
    bonuses that events don't have.

    Strategy:
    - Reserve at least event_pct of slots for events (if available).
    - Among the top N items, interleave so events aren't all pushed down.
    - Preserves score ordering within each type.
    """
    if not items:
        return items

    events = [i for i in items if i["type"] == "event"]
    futures = [i for i in items if i["type"] == "futures"]
    other = [i for i in items if i["type"] not in ("event", "futures")]

    # If one type is empty, nothing to balance
    if not events or not futures:
        return items

    # Determine minimum event slots (event_pct of target, at least 3)
    min_event_slots = max(3, int(target_size * event_pct))
    min_event_slots = min(min_event_slots, len(events))

    # Check if the natural ordering already has enough events in the top N
    top_n = items[:target_size]
    events_in_top = sum(1 for i in top_n if i["type"] == "event")

    if events_in_top >= min_event_slots:
        # Natural ordering is fine
        return items

    # Need to promote events. Take top events that aren't already in top N,
    # and interleave them with the existing top items.
    # Merge futures + other (tournaments, etc.) into one pool sorted by score.
    non_events = sorted(
        futures + other,
        key=_rank_key,
        reverse=True,
    )
    result = []
    event_idx = 0
    non_event_idx = 0
    events_placed = 0

    for slot in range(min(target_size, len(items))):
        need_event = events_placed < min_event_slots and event_idx < len(events)

        # Every 2-3 items, prefer an event if we need more
        if need_event and (slot % 3 != 2 or non_event_idx >= len(non_events)):
            result.append(events[event_idx])
            event_idx += 1
            events_placed += 1
        elif non_event_idx < len(non_events):
            result.append(non_events[non_event_idx])
            non_event_idx += 1
        elif event_idx < len(events):
            result.append(events[event_idx])
            event_idx += 1
            events_placed += 1

    # Append remaining items (beyond target_size) in original order
    placed_ids = set()
    for item in result:
        data = item.get("data", {})
        key = (item["type"], data.get("id") or data.get("key"))
        placed_ids.add(key)

    for item in items:
        data = item.get("data", {})
        key = (item["type"], data.get("id") or data.get("key"))
        if key not in placed_ids:
            result.append(item)

    return result


def _outcomes_overlap(item_a: dict, item_b: dict) -> bool:
    """Check if two feed futures items have overlapping top outcome names.

    Used as a safety check before deduplicating by canonical_market_key.
    Returns True if at least 1 outcome name appears in both items' top
    outcomes (case-insensitive).  Returns True if either item has no
    outcomes (benefit of the doubt — can't disprove overlap).
    """
    outcomes_a = item_a.get("data", {}).get("top_outcomes", [])
    outcomes_b = item_b.get("data", {}).get("top_outcomes", [])
    if not outcomes_a or not outcomes_b:
        return True  # Can't check — assume overlap
    names_a = {o.get("name", "").lower().strip() for o in outcomes_a if o.get("name")}
    names_b = {o.get("name", "").lower().strip() for o in outcomes_b if o.get("name")}
    if not names_a or not names_b:
        return True
    binary_names = {"yes", "no"}
    if names_a <= binary_names and names_b <= binary_names:
        return _binary_names_compatible_for_dedupe(item_a, item_b)
    return bool(names_a & names_b)


# ============================================================================
# Golf Tournament Feed Items
# ============================================================================

# Golf tournament data is now consumed from the shared, freshness-tagged golf
# base in Redis via ``app.utils.golf_base.get_golf_base`` (Queue 278). The 300s
# feed-golf freshness boundary lives there as ``GOLF_BASE_FRESH_SECONDS`` — the
# old process-local ``_golf_cache`` + inline ``get_golf`` rebuild is retired so a
# dyno restart no longer pays the ~8.9s cold rebuild on the request path.

# Map tournament tour values to user affinity keys.
#
# #1927, wide half: this table used to feed `_compute_user_feed_tours`, a
# per-tour DELETE — a reader whose affinities held `golf_lpga: 0.0` never saw
# an LPGA tournament, and a reader whose affinities held no golf key at all
# never saw any tournament. Alex's 2026-09-17 ruling ("a ranking signal, not a
# death certificate") retires that filter; the table now resolves a
# tournament's tour to the affinity key the shared sport dial reads
# (`_keyed_item_sport_identity` → `_rank_keyed_items_by_sport_affinity`,
# applied at the call site), so a Nah'd tour ranks down and a loved tour ranks
# up, and neither is removed. A tournament whose tour is unevidenced (`None`,
# UX-P185) has no row here and is treated as neutral — it is not guessed to be
# the tour the reader picked (that half of UX-P185's rule stands), and it is
# not guessed to be one they refused either.
_TOUR_AFFINITY_KEYS: dict[str, str] = {
    "pga": "golf_pga",
    "major": "golf_pga",  # Majors bundled with PGA Tour
    "dp_world": "golf_dp_world",
    "lpga": "golf_lpga",
    "liv": "golf_liv",
}


#: #8334 — least share of the win probability a tournament's held golfers must carry
#: before the card may name the top one as the leader.
TOURNAMENT_LEADER_MIN_FIELD_MASS = 0.5


async def _score_golf_tournaments(
    db: AsyncSession,
    now: datetime,
    sport_filter: Optional[str],
    ctx=None,
    stages=None,
    provenance_sink: Optional[dict] = None,
) -> list[dict]:
    """Score golf tournaments for the unified feed.

    Consumes the user-independent golf listing base (Queue 278) and scores each
    tournament for feed ranking. Returns feed items with type="tournament".

    The heavy DB + DataGolf rebuild (``get_golf``) no longer runs on the ordinary
    request path: ``get_golf_base`` reads a bounded, freshness-tagged base from
    Redis (fresh <=300s, else truthfully-labeled last-good) so a dyno restart
    never pays the ~8.9s inline rebuild (#1475/#1459). Scoring, headline/reason,
    and marquee pinning stay request-side below; the reader's golf affinities
    rank the result at the call site (#1927).

    Queue 281 (#1475): when ``provenance_sink`` is passed, the golf-base tier that
    served this request (``fresh``/``last_good``/``inline``/``unavailable``) is
    recorded under ``provenance_sink["golf"]`` so the caller can surface ONE
    identity-free provenance value on the feed observability rail — Ops positively
    verifies the shared publisher without exposing keys/IDs/user/session data.
    """
    # If sport filter is set and doesn't match golf, skip
    if sport_filter and sport_filter not in GOLF_TIER_SPORTS:
        return []

    from app.utils.golf_base import get_golf_base
    from app.utils.golf_source_mark import golfer_result_mark
    from app.utils.source_mark import no_source_mark

    try:
        tournaments, _golf_provenance = await get_golf_base(db, now, stages=stages)
    except asyncio.CancelledError:
        raise
    except Exception as e:
        logger.warning("Feed: failed to load golf base: %s", e)
        # The base could not be consulted at all — a truthful, allowlisted signal.
        if provenance_sink is not None:
            provenance_sink["golf"] = "unavailable"
        return []

    # Record the base tier BEFORE any per-user filtering — provenance describes the
    # shared publisher, not whether this user happens to see golf cards.
    if provenance_sink is not None:
        provenance_sink["golf"] = _golf_provenance

    if not tournaments:
        return []

    # Queue #223 Item 2 / #235 Item 4: calendar-flagged marquee entries (best-effort).
    try:
        from app.utils.majors_calendar import (
            calendar_entry_by_concept_key,
            marquee_concept_keys,
            marquee_pin_state,
        )

        _marquee_keys = marquee_concept_keys()
        _marquee_entries = calendar_entry_by_concept_key()
    except Exception:
        _marquee_keys = set()
        _marquee_entries = {}

        def marquee_pin_state(*_a, **_k):  # type: ignore[misc]
            return None

    feed_items: list[dict] = []

    # #1927, wide half — no per-user tour filtering here any more. This loop
    # used to `return []` for a reader whose affinities held no golf key and
    # `continue` past any tour the reader had at <= 0.05, which was the sport
    # "Nah" deleting a whole card family. The reader's golf affinities now
    # RANK the tournaments, per principal, at the call site
    # (`_rank_keyed_items_by_sport_affinity`); this builder is principal-
    # independent, like the concept builder beside it. `ctx` stays in the
    # signature for the callers that pass it.

    for t in tournaments:
        # Only include tournaments with golfer data
        golfers = t.get("golfers", [])
        if not golfers:
            continue

        # Only include winner/outright markets (skip top-20, make-cut, etc.)
        is_winner_market = t.get("is_tour_event", False) or t.get("is_major", False)
        # For non-tour events, check market names for winner pattern
        if not is_winner_market:
            market_names = t.get("market_names", [])
            is_winner_market = any(
                "winner" in n.lower() or "outright" in n.lower() for n in market_names
            )
        if not is_winner_market:
            continue

        # #8334 — a card that says "X leads" needs the field X leads. Polymarket
        # ingested four golfers of the NW Arkansas Championship's winner market
        # (3.2 + 2.5 + 1.9 + 1.9 = 9.3% of the field), so the card served "Ina
        # Yoon leads at 3.2%" beside the same tournament's 144-golfer Kalshi card
        # saying Miyu Yamashita, 14%. The golfers we hold must carry at least half
        # the win probability before the top one may be called the leader; every
        # full field measured (DataGolf, Kalshi, a two-team cup) carries 0.93-1.03.
        # `_all_golfers` is the whole field (`golfers` is its top slice, so its mass
        # is not the field's); a base without it cannot be asked, and keeps its card.
        field = t.get("_all_golfers")
        if field is not None:
            field_mass = sum((g.get("probability") or 0) for g in field)
            if field_mass < TOURNAMENT_LEADER_MIN_FIELD_MASS:
                continue
        if is_placeholder_flat_field(
            [(g.get("probability"), None, None) for g in golfers if isinstance(g, dict)],
            True,
        ):
            continue

        # Score the tournament
        score = _score_tournament(t, now)
        if score <= 0:
            continue

        # Build the reason text
        leader = golfers[0]
        leader_pct = leader.get("rendered_percent")
        if leader_pct is None:
            leader_pct = round(leader["probability"] * 100, 1)
        champion = t.get("champion")
        # `or`, not a .get() default: UX-P185 lets `tour_label` be present-and-None
        # for a tournament whose tour we cannot evidence, and a .get() default only
        # fires on an ABSENT key — this line would otherwise read "None: X leads…".
        if champion:
            matched_champion = next(
                (g["name"] for g in (field or golfers) if g.get("name") == champion),
                None,
            )
            # #9212: a decided tournament has a winner, not a leader at a price.
            reason = f"{t.get('tour_label') or 'Golf'}: {champion} won"
        else:
            reason = (
                f"{t.get('tour_label') or 'Golf'}: {leader['name']} leads at {leader_pct}%"
            )
        # #7179 — the DATED move, or no movement clause. This is the fourth
        # claim-producing path #4079's A8 did not reach: the other three share
        # `_dated_movement_change`, which keys a banked basis on `outcome_id`,
        # and a `golfers[]` entry has no outcome id to key on (it is an AVERAGE
        # across several markets' outcomes, assembled in `routes/golf.py`).
        #
        # It needs no bank. The golf aggregation ALREADY subtracts a 23-25h
        # `FuturesOddsSnapshot` — a tighter dated window than A8's own 12-24h —
        # and only falls back to the per-write `probability_change_24h` when no
        # snapshot is in range. Both answers landed in one field, so this line
        # could not tell them apart and spent either on the word "today".
        # `movement_is_dated` reports which arm produced the number, so the
        # clause is now gated on the measurement rather than on the field name.
        #
        # ABSENT, not just False, is a refusal: a golf base published by the
        # previous release carries no such key, and an old payload cannot be
        # asked what it measured. It is served for up to `last_good` (2h) after
        # deploy, so expect the two live golf chips to go quiet until the hourly
        # precompute republishes, then return. That gap is the fix failing
        # closed on an unanswerable question, and it is the same property that
        # makes a STOPPED snapshot sweep silence these captions by itself
        # instead of letting them drift into fiction.
        #
        # SELECTION AND RANKING ARE UNTOUCHED, deliberately: `_score_tournament`
        # and `_tournament_is_live` still read `movement_24h` exactly as before,
        # so the same tournaments appear in the same order. This narrows what a
        # card may SAY, never what a reader is SHOWN — the rule A8 shipped under.
        if (
            not champion
            and leader.get("movement_is_dated")
            and leader.get("movement_24h")
            and abs(leader["movement_24h"]) >= 0.01
        ):
            mv = leader["movement_24h"]
            direction = "up" if mv > 0 else "down"
            # POINTS, not "%". `movement_24h` is a probability DELTA in 0-1
            # units, so `mv * 100` is percentage POINTS. Printing it with a "%"
            # told the reader a different, wrong
            # number: Shane Lowry 37.8% -> 47.8% rendered as "up 10.0% today",
            # which reads as a tenth more than he had rather than ten points.
            # Same transform, same unit, same sentence family as the futures
            # cards that say "Down 22.5 points since Feb 3" — so it uses their
            # formatter rather than repeating the arithmetic, which is how the
            # two drifted apart in the first place. #2757-adjacent, filed as a
            # D1 clause (a) defect on a first-ten card.
            reason += f" ({direction} {format_movement_points(mv)} today)"

        # Build headline
        headline = None
        is_live = _tournament_is_live(t, now)
        if champion:
            headline = "Final"
        elif is_live:
            headline = "Live"
        elif t.get("start_date"):
            start = datetime.fromisoformat(t["start_date"])
            days_until = (start.date() - now.date()).days
            if days_until <= 0:
                headline = "Today"
            elif days_until == 1:
                headline = "Tomorrow"
            elif days_until <= 7:
                headline = "This week"

        # Build tournament feed item data
        raw_commence = t.get("commence_time")
        normalized_commence = raw_commence
        if isinstance(raw_commence, str) and raw_commence:
            try:
                dt = datetime.fromisoformat(raw_commence.replace("Z", "+00:00"))
                normalized_commence = dt.replace(second=0, microsecond=0).isoformat()
            except Exception:
                normalized_commence = raw_commence

        data = {
            "key": t.get("key"),
            "name": t.get("name"),
            "slug": t.get("slug"),
            "tour": t.get("tour"),
            "tour_label": t.get("tour_label"),
            "is_major": t.get("is_major", False),
            "venue": t.get("venue"),
            "location": t.get("location"),
            "start_date": t.get("start_date"),
            "end_date": t.get("end_date"),
            "schedule_status": t.get("schedule_status"),
            "commence_time": normalized_commence,
            "resolution_date": t.get("resolution_date"),
            # #9212: who won, once ESPN calls the tournament final; None until
            # then. Spelled as this card's own field row spells the golfer, so a
            # client can find the row by name (a team side may stay ESPN's word).
            "champion": champion,
            "golfers": [
                {
                    "name": g["name"],
                    "probability": g["probability"],
                    "source_mark": (
                        g["source_mark"] if t.get("winner_market_id")
                        else golfer_result_mark(g["name"], matched_champion) if champion
                        else g.get("source_mark") or no_source_mark("source_evidence_incomplete")
                    ),
                    **({"rendered_percent": g["rendered_percent"]}
                       if g.get("rendered_percent") is not None else {}),
                    "rank": g["rank"],
                    "movement_24h": g.get("movement_24h"),
                    # #7226 — the flag the `reason` gate 50 lines above already
                    # reads, now carried to the client. Without it the card's
                    # two movement surfaces disagreed by construction: the
                    # server sentence asked whether the move was dated and
                    # refused when it was not, while `MovementBadge` had no way
                    # to ask and announced every move as "in the last 24h".
                    #
                    # `bool(...)` collapses ABSENT to False deliberately. Absent
                    # and False are the same refusal here (see the A8 paragraph
                    # above) — an old golf base published before #7179 cannot be
                    # asked what it measured — and sending a real boolean rather
                    # than a missing key means the client's gate reads the same
                    # way whichever base it got.
                    "movement_is_dated": bool(g.get("movement_is_dated")),
                }
                for g in golfers[:10]  # Top 10 for feed
            ],
            "market_ids": t.get("market_ids", []),
            "source_count": len(set(t.get("market_sources", []))),
        }

        # Item 2 / #235 Item 4: marquee pin. A calendar-flagged marquee tournament
        # pins while live AND through the T+36h WHAT-HIT window (calendar-date driven,
        # superseding the 12h grace in _tournament_is_live for marquee tournaments).
        # A non-marquee tournament keeps its live-only pin behavior unchanged.
        _is_marquee = t.get("key") in _marquee_keys
        data["is_marquee"] = _is_marquee
        _pin_state = (
            marquee_pin_state(t["key"], now, entries=_marquee_entries)
            if _is_marquee
            else None
        )
        data["marquee_whathit"] = _pin_state == "whathit"
        _marquee_pinned = (
            _pin_state in ("live", "whathit")
            if _is_marquee
            else bool(_is_marquee and _tournament_is_live(t, now))
        )

        feed_items.append(
            {
                "type": "tournament",
                "score": score,
                "reason": reason,
                "headline": headline,
                "data": data,
                "_marquee_pin": _marquee_pinned,
                "_sort_time": (
                    datetime.fromisoformat(t["commence_time"]).timestamp()
                    if t.get("commence_time")
                    else 0
                ),
                # #4818 — read by `_drop_futures_blended_into_tournaments`.
                "_blended_market_ids": _tournament_blended_market_ids(t),
            }
        )

    return dedup_discover_tournament_items(feed_items)


def _tournament_blended_market_ids(t: dict) -> frozenset[int]:
    """The markets whose prices this tournament card's golfers are made of (#4818).

    ``market_ids`` is EVERY market the golf route grouped under the tournament —
    Top 5/10/20, Make Cut, round leader, playoff and hole-in-one props as well as
    the winner fields. Only the winner fields feed ``golfers``; the rest are other
    questions and keep their own cards.

    A market counts only when its name says it is a winner field ("winner" /
    "outright", the words ``_score_golf_tournaments`` already reads) AND the golf
    route's own ``_NON_WINNER_MARKET_RE`` — the rule that keeps a market out of the
    blend — does not refuse it. Both halves are needed: the Open de France's
    "Albatross?" passes the regex (the route drops it as a yes/no market, which a
    name cannot show), and "Third Round Leader" has no "winner" in it but "Nationality
    of Winner" does. A winner field this misses keeps its card, which is the feed as
    it was; a non-winner question is never hidden.

    ``market_ids`` and ``market_names`` are built from the same list in the same
    order (``_build_tournament_entry``). A base where they do not pair cannot be
    asked, and answers empty.
    """
    ids = t.get("market_ids") or []
    names = t.get("market_names") or []
    if not ids or len(ids) != len(names):
        return frozenset()

    from app.routes.golf import _NON_WINNER_MARKET_RE

    blended: set[int] = set()
    for market_id, name in zip(ids, names):
        lowered = (name or "").lower()
        if not isinstance(market_id, int):
            continue
        if "winner" not in lowered and "outright" not in lowered:
            continue
        if _NON_WINNER_MARKET_RE.search(name):
            continue
        blended.add(market_id)
    return frozenset(blended.union(t.get("settled_winner_sibling_ids") or ()))


def _drop_futures_blended_into_tournaments(items: list[dict]) -> list[dict]:
    """A golf winner market yields its slot to the tournament card that blends it (#4818).

    The tournament card is the blend of every source's winner field; a futures card
    for one of those fields is the same question at one source's number. Dealing
    both put Fitzpatrick at 19% (slot 8) and 17% (slot 18) in one feed response on
    2026-09-24 — market 61814765 on its own and inside FedEx Open de France. The
    blend is the product, one number per question, so the constituent goes.

    Only a tournament card that is IN this list removes anything: a dismissed or
    field-mass-refused tournament (#8334) is absent, so its markets keep their cards.
    """
    blended: set[int] = set()
    for item in items:
        if item.get("type") == "tournament":
            blended.update(item.get("_blended_market_ids") or ())
    if not blended:
        return items
    return [item for item in items if _futures_market_id(item) not in blended]


def _tournament_is_live(t: dict, now: datetime) -> bool:
    """Check if a tournament is currently live."""
    # #9212: ESPN called it final. Checked first, because every arm below can
    # still say yes to a tournament that has ended: the date window covers the
    # whole last day, and an in-progress status can lag the final putt.
    if t.get("champion"):
        return False
    if t.get("schedule_status") == "in-progress":
        return True
    start = None
    if t.get("start_date"):
        try:
            start = datetime.fromisoformat(t["start_date"])
            if start.tzinfo is None:
                start = start.replace(tzinfo=timezone.utc)
            # #5105: price discovery before play is not live golf. A known
            # future start cannot be live, even when the listing has no end
            # date. Explicit in-progress above
            # still takes precedence over a stale schedule.
            if start > now:
                return False
        except (ValueError, TypeError):
            pass
    if start is not None and t.get("end_date"):
        try:
            end = datetime.fromisoformat(t["end_date"])
            if end.tzinfo is None:
                end = end.replace(tzinfo=timezone.utc)
            # Published play dates name calendar days, not finish instants.
            # Match the web's supported window: the full last day, exclusive
            # of the following midnight. Removing the price fallback must
            # not retire the final round at noon.
            if start <= now < end + timedelta(days=1):
                return True
        except (ValueError, TypeError):
            pass
    # #9596 / #5105: odds can move before play or after it ends. The web
    # retired this price-only live inference already; without a live status
    # or a supported play window, do not grant the headline or live bonus.
    # The separate movement component in _score_tournament is unchanged.
    return False


def _score_tournament(t: dict, now: datetime) -> int:
    """Score a golf tournament for feed ranking (0-100)."""
    score = 30  # Base score

    # Live tournaments score high
    if _tournament_is_live(t, now):
        score += 35

    # Majors get a boost
    if t.get("is_major"):
        score += 15

    # Tournaments starting soon get a boost; stale ones get penalized
    if t.get("start_date"):
        try:
            start = datetime.fromisoformat(t["start_date"])
            days_until = (start.date() - now.date()).days
            if days_until <= 0 and days_until >= -4:
                # Currently in progress or just started (4-day tournament window)
                score += 20
            elif days_until < -4 and not t.get("winner_market_id"):
                # Stale — started more than 4 days ago, probably over
                return 0
            elif days_until <= 3:
                score += 15
            elif days_until <= 7:
                score += 10
        except (ValueError, TypeError):
            pass

    # Movement in leader odds = more interesting
    golfers = t.get("golfers", [])
    if golfers and golfers[0].get("movement_24h"):
        mv = abs(golfers[0]["movement_24h"])
        if mv >= 0.05:
            score += 10
        elif mv >= 0.02:
            score += 5

    # Multi-source data = more reliable = more interesting
    sources = set(t.get("market_sources", []))
    if len(sources) >= 3:
        score += 5
    elif len(sources) >= 2:
        score += 3

    return min(score, 100)


# ============================================================================
# Event concepts (UFC cards, …) as feed candidates — #999 B3 / L2-84.
# ADDITIVE candidate plumbing: emit event-concept cards into the pool with their
# OWN self-contained score, exactly like _score_golf_tournaments. Does NOT call
# or perturb _score_futures / _score_events / the interestingness blend / the
# +15 cap (RANK discipline). Gated on include_events, so the futures-only feed
# audit never sees these (clean no-regression proof).
# ============================================================================


def _score_event_concept(c: dict, now: datetime) -> int:
    """Self-contained concept score (0-100). Marquee (numbered card) + recency +
    live + card-size. Mirrors _score_tournament's shape — no shared scoring."""
    score = 30  # base
    if c.get("is_major"):
        score += 15  # marquee: a numbered UFC card
    if c.get("status") == "live":
        score += 35
    start = c.get("latest_commence")
    if start is not None:
        try:
            days_until = (start.date() - now.date()).days
            if -1 <= days_until <= 0:
                score += 20   # tonight / just underway
            elif days_until <= 3:
                score += 15
            elif days_until <= 7:
                score += 10
            elif days_until > 21:
                score -= 5    # far-off card — mild demotion
        except (AttributeError, TypeError):
            pass
    # Card size is our proxy for aggregate fight volume (more fights = bigger card).
    fc = c.get("fight_count", 0)
    if fc >= 8:
        score += 8
    elif fc >= 4:
        score += 4
    return max(0, min(score, 100))


def _concept_headline(c: dict, now: datetime) -> Optional[str]:
    """Honest countdown/live headline for a concept card."""
    if c.get("status") == "live":
        return "Live"
    # #6747: a fight card counts down to its OPENING (`opens_at`, the instant its
    # pill lights), not its main event — which walks after UTC midnight and made
    # a Saturday card read "Tomorrow" on the Saturday. Ranking still reads
    # `latest_commence`; concepts without an opening keep it here too.
    start = c.get("opens_at") or c.get("latest_commence")
    if start is None:
        return None
    try:
        days_until = (start.date() - now.date()).days
    except (AttributeError, TypeError):
        return None
    if days_until <= 0:
        return "Today"
    if days_until == 1:
        return "Tomorrow"
    if days_until <= 7:
        return "This week"
    return None


def _concept_surname(name: str) -> str:
    """Last name-token of a competitor, lowercased and accent-folded.

    The two sources of a fight card disagree about how much of a fighter's name
    they carry — measured on production 2026-09-08, the same five bouts were in
    `events` twice, once as `Christian Echols vs Martin Kozák` and once as
    `Kozak vs Echols`. A surname, folded, is the part both always spell the same,
    which is what makes it usable as an identity (never as a display string)."""
    folded = unicodedata.normalize("NFKD", (name or "").strip())
    folded = "".join(ch for ch in folded if not unicodedata.combining(ch))
    parts = [p for p in re.split(r"\s+", folded) if p]
    return parts[-1].lower() if parts else ""


def _concept_main_event(c: dict) -> list[str]:
    """The two names of a concept's MAIN EVENT, or ``[]``.

    Reads the priced bout first (`headline_bout`, ux/1070 item 2). An
    events-table-only card carries no bout — but it IS named for one
    ("Pasley vs Berisha"), so the title is the fallback, minus any promotion
    prefix ("MMA: ", "Fight Night: ")."""
    bout = c.get("headline_bout") or {}
    named = [
        (x.get("name") or "").strip()
        for x in (bout.get("competitors") or [])
        if isinstance(x, dict) and (x.get("name") or "").strip()
    ]
    if len(named) == 2:
        return named
    title = c.get("name") or ""
    if ":" in title:
        title = title.split(":", 1)[1]
    parts = [p.strip() for p in re.split(r"\s+vs\.?\s+", title, flags=re.IGNORECASE)]
    parts = [p for p in parts if p]
    return parts if len(parts) == 2 else []


def _concept_bout_key(data: dict) -> Optional[tuple]:
    """Identity of the card's main event — ``(domain, {surname, surname})`` — or
    ``None`` when the card has no two-sided main event to be identified by.

    Deliberately narrow: two participants or nothing. A card we cannot identify
    is never deduped, because dropping a card we misread is worse than serving
    one twice."""
    names = _concept_main_event(data)
    if len(names) != 2:
        return None
    surnames = frozenset(_concept_surname(n) for n in names)
    if len(surnames) != 2 or "" in surnames:
        return None
    return ((data.get("domain") or ""), surnames)


def _concept_reason(c: dict) -> str:
    """Honest, archetype-correct per-domain reason line for a concept card.

    Each racing/fighting archetype gets its own framing — a cycling Grand Tour is
    NOT "0 fights on the card" (Queue #250). When a domain has no honest line to
    show, return "" — a blank subtitle beats a misleading one.

    **#4066 / ship D1: this line no longer carries a COUNT.** Every count reachable
    from here counts rows WE hold, not things in the world: `fight_count` is
    `len(kalshi["fights"])` or `len(bouts)` in `list_card_concepts`, and
    `entry_count` is a market count. Printing either as "13 fights on the card"
    asserts a fact about the card that we never measured. Alex read page one on
    his phone on 2026-09-08 and found two UFC concepts saying **"2 fights on the
    card"** — a UFC card never has two fights, and both were halves of a card we
    had split in half (#4093). His rule: *the venue's fight count or nothing.* We
    do not hold the venue's count, so it is nothing.

    What replaces it is the best true thing the payload already holds — the main
    event, and only when the card's own title does not already name it (#3989:
    this card printed its name twice once already). Otherwise the card is
    complete without a subtitle: `_concept_can_render` guarantees a bout or a
    leader, and the countdown badge carries the "why now".
    """
    domain = c.get("domain")
    if domain == "ufc":
        names = _concept_main_event(c)
        if names and not _title_names_bout(c.get("name"), names):
            return f"Main event: {names[0]} vs {names[1]}"
        return ""
    if domain == "f1":
        return "Grand Prix race winner"
    if domain == "cycling":
        return "General classification winner"
    # Unknown archetype: nothing. Never a count, and never a wrong-archetype
    # default line.
    return ""


def _title_names_bout(title: Optional[str], names: list[str]) -> bool:
    """True when the card's title already names both sides of `names`."""
    folded = unicodedata.normalize("NFKD", (title or ""))
    folded = "".join(ch for ch in folded if not unicodedata.combining(ch)).lower()
    return all((_concept_surname(n) or "\0") in folded for n in names)


#: How old a MIRROR-served concept envelope may be before the feed refuses to
#: lead a card with its probability (#1948, UX-P095).
#:
#: The mirror lives for 24h because its job is to outlive an outage for the
#: DETAIL page, which discloses `availability: "stale_ok"` beside it. A feed card
#: has nowhere to publish that disclosure, so the feed sets its own, tighter
#: tolerance — and sets it HERE, next to the read that consumes it, rather than
#: inheriting the producer's TTL (ruling 084).
#:
#: One hour is chosen against the producer's MEASURED cadence: `warm_event_concepts`
#: recorded 112 successes in 24h on 2026-08-18 (~13 min apart), so an hour is four
#: consecutive missed rebuilds — a real outage, not jitter. Past it the card falls
#: back to its market count, which is the degradation both resolvers below already
#: promise for "any failure". Read as a module attribute inside the function so an
#: override resolves at CALL time, never as a default argument (ruling 084).
CONCEPT_MIRROR_MAX_AGE_SECONDS = 3600


async def _read_cached_concept_envelope(key: str) -> Optional[dict]:
    """Read one concept detail envelope from Redis, or ``None``. NEVER builds.

    UX-P089 (#1934). Both concept resolvers below had their own copy of this
    read, and both copies did a bare ``redis.get`` + ``json.loads`` — bypassing
    the envelope contract that `app/utils/event_concept_cache.py` exists to
    enforce. That contract is not decoration: `envelope_defect` refuses a payload
    built by a generation this deploy no longer serves, and refuses a partial
    envelope carrying only some of its five fields. #1678 finding 2 is exactly
    that class — `{"cache": {"generation": 2}}` passing as complete — and a feed
    card leading with a probability lifted out of a payload nobody would serve on
    the detail page is the same defect wearing the reader's clothes.

    One function, two callers, so the servability rule cannot drift between them.

    Total by construction (gotcha #39: shared async client, bounded op, no sync
    Redis on the event loop). Any failure is a miss.

    READS BOTH SLOTS, AND THAT IS #1948's WHOLE DEFECT (UX-P095).

    This read used to be ``client.get(f"{CACHE_PREFIX}{key}")`` — the PRIMARY slot
    and nothing else. The key NAME was never wrong: `cache_keys(key).primary` is
    exactly that string, and three cycles spent looking for a mismatch found none,
    because there isn't one. What is wrong is the slot's LIFETIME. One producer
    writes two slots (`write_payload`): the primary at ``ENVELOPE_TTL`` = **60s**,
    and the 24h mirror. This reader only ever looked at the 60-second one.

    Measured on production 2026-08-18, twenty-one seconds apart, same content,
    same `created_at`:

        19:18:13  detail `availability: live`      GET /api/feed -> 4/4 leaders
        19:18:34  detail `availability: stale_ok`  GET /api/feed -> 0/4 leaders

    Nothing changed but which slot still held the bytes. Everything downstream —
    the competitor->leader step, `bounded_redis_call`, the servability contract —
    was proven working by the 4/4 read and is not implicated. The duty cycle is
    the whole story: `warm_event_concepts` recorded **112 successes in 24h**, each
    leaving a 60s primary, so the slot this function read was alive for roughly
    **8% of the day** and every probe in cycles 89, 90 and 91 landed in the other
    92%.

    Why the beat's own comment did not catch it: it justifies the 5-minute cadence
    with "the route serves the 24h mirror on a miss in ~0.44s", which is TRUE of
    `routes/event.py` and FALSE here — UX-P089 (#1934) made the leader resolver
    cache-only with no mirror read, and the cadence's safety argument silently
    stopped covering its second consumer. Ruling 084: the authority on what is warm
    lived where the ROUTE reads, and this reader was looking somewhere else.

    Both slots come back in ONE bounded round trip, so the common path pays no
    extra latency and the mirror costs nothing to consult.
    """
    try:
        from app.utils.event_concept_cache import (
            cache_keys,
            decode_payload,
            is_servable_envelope,
            payload_age_seconds,
        )
        from app.utils.request_cache import bounded_redis_call, get_shared_async_redis

        keys = cache_keys(key)
        client = await get_shared_async_redis()
        result = await bounded_redis_call(
            lambda: client.mget([keys.primary, keys.stale])
        )
        if not result.is_ok:
            return None
        values = list(result.value) if isinstance(result.value, (list, tuple)) else []
        values += [None] * (2 - len(values))

        # Prefer the primary: inside its 60s TTL it is by construction the freshest
        # thing we have, and needs no age check.
        primary = decode_payload(values[0])
        if primary is not None and is_servable_envelope(primary):
            return primary

        mirror = decode_payload(values[1])
        if mirror is None or not is_servable_envelope(mirror):
            return None

        # The mirror is the same bytes the detail page is serving right now, but
        # a card cannot disclose staleness, so the feed bounds it itself.
        max_age = CONCEPT_MIRROR_MAX_AGE_SECONDS
        age = payload_age_seconds(mirror)
        if age is None or age > max_age:
            logger.info(
                "Feed: refusing mirror envelope for %s (age %ss > %ss)",
                key,
                None if age is None else round(age),
                max_age,
            )
            return None
        return mirror
    except Exception:
        return None


async def _resolve_concept_champion(db: AsyncSession, key: str) -> Optional[dict]:
    """Resolve the graded champion of a settled concept for its WHAT-HIT card (#1219).

    The lightweight concept listers carry no outcome data, so a settled marquee
    card can't name its winner — it can only say "Final result, see the recap".
    Mirror the settled-concept sentinel's authoritative crown (exactly one
    competitor with ``won=True`` — the sole-survivor signal that also covers the
    odds_api winner-fields which never grade ``is_winner``) by reading the concept
    detail envelope. Best-effort: any failure (or an ambiguous / absent crown)
    returns ``None`` and the card falls back to the generic recap invite. It never
    fabricates a winner (the L2-159 frontend contract).

    Returns ``{"winner": name, "result_summary": None}`` or ``None``. Prefers the
    warm envelope the detail route already caches so it adds no build cost on the
    hot ``GET /api/feed`` path; a live build only runs on a cold cache (whathit
    concepts are few — at most a handful in any 36h post-settlement window).
    """
    try:
        from app.utils.event_concept import get_adapter, parse_event_key

        # Shared, servability-checked read (see `_read_cached_concept_envelope`).
        envelope = await _read_cached_concept_envelope(key)

        if envelope is None:
            domain, slug = parse_event_key(key)
            adapter = get_adapter(domain)
            if adapter is None:
                return None
            envelope = await adapter.build_event(slug, db)

        if not envelope:
            return None
        primary = envelope.get("primary") or {}
        crowned = [c for c in (primary.get("competitors") or []) if c.get("won")]
        if len(crowned) != 1:
            return None
        name = (crowned[0].get("name") or "").strip()
        if not name:
            return None
        return {"winner": name, "result_summary": None}
    except Exception as e:  # never break the feed for a recap flourish
        logger.warning("Feed: failed to resolve concept champion for %s: %s", key, e)
        return None


def _bout_from_competitors(primary: dict, competitors: list[dict]) -> Optional[dict]:
    """The card's main event as a BOUT, from an envelope's own competitor list, or
    ``None`` (#3058). Shaped exactly like `_attach_headline_bouts`' output so the
    two sources are interchangeable to every renderer.

    GATED ON THE ARCHETYPE, NOT ON THE COUNT ALONE. `co_equal_list` is the
    two-sided archetype — a fight card is a container of bouts. The field
    archetypes publish a different kind (`event:f1:italian-grand-prix-2026` reads
    `winner_field` with 22 drivers on production 2026-09-09), and a Grand Tour or
    a golf major is emphatically not a bout even on the day its field thins to
    two: "0 fights on the card" was Queue #250's version of this mistake. So the
    kind is checked as well as the count, and a two-entry `winner_field` stays an
    outright.

    No `commence_time`: the envelope's competitor list does not carry one, and
    the renderer already falls back to the card's `start_date`
    (`conceptHeadlineBout`, `eventConceptDisplay.ts`). Inventing one from the
    card's own start would be asserting a bout time we never read.
    """
    if primary.get("kind") != "co_equal_list":
        return None
    if len(competitors) != 2:
        return None
    sides = sorted(competitors, key=lambda c: float(c["probability"]), reverse=True)
    pair = [
        {"name": (c.get("name") or "").strip(), "probability": float(c["probability"])}
        for c in sides
    ]
    # Same admission test the callers' renderers apply, applied here so an
    # unusable pair is never serialized: `_conceptBoutIsUsable` (discover/utils.ts)
    # and `conceptHeadlineBout` both demand two named sides in [0, 1].
    if not all(c["name"] and 0.0 <= c["probability"] <= 1.0 for c in pair):
        return None
    # Two names that fold to one competitor is not a bout — it is one side read
    # twice, and printing "Kape 62% / Kape 38%" is worse than printing one name.
    # Case AND internal whitespace are folded: the two sources of a fight card
    # already disagree about spacing and capitalisation of the same fighter
    # (`_concept_surname` exists for that reason), so an exact compare would let
    # the duplicate through on the difference this comparison is meant to ignore.
    def _identity(name: str) -> str:
        return " ".join(name.split()).casefold()

    if _identity(pair[0]["name"]) == _identity(pair[1]["name"]):
        return None
    return {"competitors": pair, "commence_time": None}


async def _resolve_concept_leader(
    db: AsyncSession, key: str
) -> tuple[Optional[dict], Optional[dict]]:
    """Resolve the FAVOURITE of an unsettled concept for its feed card (#1882),
    and — when that field is a two-sided bout — the BOUT itself (#3058).

    Returns ``(leader, bout)``. Either may be ``None``; a bout is only ever
    returned alongside the leader it was derived from, because it is the same
    two entries of the same list.

    **Why the bout comes out of here rather than from its own resolver (#3058).**
    `_attach_headline_bouts` (ux/1070 item 2, `event_combat.py`) already gives a
    card its main event as two fighters and two numbers — but it can only reach a
    card whose main event came from Kalshi, because it keys on `main_event_id`,
    which `list_card_concepts` sets on the Kalshi branch and leaves ``None`` for
    an events-table-only card. Measured on production 2026-09-09 (`GET
    /api/feed?limit=250`, edition `65262ed88e6057a7`), **2 of 9** UFC concept
    cards carried a `headline_bout`; the other seven printed one name and one
    percentage for a two-participant question — Alex's original #3058 sentence,
    *"a two-fighter bout rendered as a one-line outright card"*, still true after
    the wrong-fight half of it was fixed.

    For all nine of those cards this function had ALREADY read an envelope whose
    `primary.competitors` held exactly two priced sides — `event:ufc:26dec27`
    carried `Manel Kape 0.6211 / Joshua Van 0.3789` — taken the max, and
    discarded the complement. So the second side costs no read: it is the other
    element of the list the leader came out of.

    That co-location is also the correctness argument. Both sides come from ONE
    `primary.competitors` list on ONE envelope, so this is a single source's own
    pair and never two sources assembled into a sum that is not 100 (#2582's
    class) — the same constraint `_attach_headline_bouts` states for its own
    read. A resolver that fetched the runner-up separately could not promise it.

    The sibling of `_resolve_concept_champion` above, for the other end of the
    lifecycle. That function answers "who won"; this one answers "who is favoured",
    off the same `primary.competitors` list in the same cached envelope.

    Why it is needed: `_score_event_concepts` serialises `fight_count` /
    `entry_count` and no outcomes, so a card titled "Alexandre Pantoja vs Joshua
    Van" renders as a title and "5 weekend markets" — a directory entry, on a
    product whose whole premise is translating markets into probabilities. And
    concepts carry `_marquee_pin`, so the least quantitative card type is
    disproportionately likely to be the first thing a reader sees.

    Measured 2026-08-17 against production `GET /api/event/{key}`: every live UFC
    concept's envelope carries `primary.competitors` as `[{name, probability}]`
    already sorted favourite-first (e.g. Joshua Van 0.5217 / Alexandre Pantoja
    0.4783). Nothing new is computed here — the number exists and the feed simply
    never asked for it.

    Shaped to match `tournament`'s `golfers[0]` (`name` / `probability` /
    `movement_24h`) so the iOS card reuses the tournament hero rather than
    inventing a second one.

    Best-effort in exactly the way its sibling is: any failure, an empty field, or
    a competitor with no usable probability returns ``None`` and the card falls
    back to today's count. It never fabricates a probability (the L2-159 frontend
    contract).

    CACHE-ONLY, and that is the whole point of this function's cost profile
    (UX-P089, #1934). This started as a copy of ``_resolve_concept_champion``,
    including its cold-cache ``adapter.build_event()`` fallback — and that
    fallback's justification did NOT survive the copy. The champion resolver
    prices it explicitly ("whathit concepts are few — at most a handful in any 36h
    post-settlement window"): it runs for SETTLED marquee concepts only, so a cold
    build is rare and bounded. The leader runs for every UNSETTLED concept, and
    the build loop awaits it SERIALLY — 10 to 14 of them on a normal slate.

    Measured on production 2026-08-17, three cold identified-key builds of
    ``GET /api/feed?limit=50``: total 4.32s / 4.30s / **11.71s**, of which the
    ``concepts`` stage was 2.71s / 2.80s / **10.08s**. The native client's whole
    initial-load budget is **6s** (``DiscoverViewModel.retryBudget``), so the tail
    of that distribution cannot be served at all — the fetch is cancelled, the
    deadline error is non-retryable, and Discover settles to last-good or the
    honest-empty state. Every identified principal gets its own cache key with a
    5s fresh TTL and a 300s stale tier, so a returning reader is cold-building on
    essentially every visit that is more than five minutes after their last one.

    So the fallback is DELETED rather than bounded. A cold envelope returns
    ``None`` and the card falls back to today's count — which is exactly the
    degradation the paragraph above already promises for "any failure". Trading a
    probability flourish on a handful of cards for the whole feed's ability to
    load is not a close call, and a timeout here would still spend the budget.
    """
    try:
        # Shared, servability-checked read — and NO build fallback. See the
        # CACHE-ONLY paragraph above for the measurement that removed it.
        envelope = await _read_cached_concept_envelope(key)
        if not envelope:
            return None, None

        primary = envelope.get("primary") or {}
        competitors = [
            c
            for c in (primary.get("competitors") or [])
            if isinstance(c, dict)
            and (c.get("name") or "").strip()
            and isinstance(c.get("probability"), (int, float))
        ]
        if not competitors:
            return None, None

        # Do NOT trust the envelope's ordering — take the max explicitly. The
        # adapters sort favourite-first today, and a card that silently leads with
        # the underdog because an adapter changed its sort is the #1860 "top line
        # reads as the answer, and the answer is the complement" defect again.
        leader = max(competitors, key=lambda c: float(c["probability"]))
        probability = float(leader["probability"])

        # An independent-binary field can sum well past 100% (gotcha #23); a
        # single leader reading over 1.0 is corrupt rather than merely confident.
        if not 0.0 <= probability <= 1.0:
            return None, None

        movement = leader.get("movement_24h")
        if not isinstance(movement, (int, float)):
            movement = leader.get("probability_change_24h")
        resolved = {
            "name": (leader["name"] or "").strip(),
            "probability": probability,
            "movement_24h": (
                float(movement) if isinstance(movement, (int, float)) else None
            ),
            "field_size": len(competitors),
            # #5778 — when the price behind `probability` was last polled. Read
            # off the envelope rather than recomputed, because this path is
            # CACHE-ONLY by design (see the paragraph above): loading the market
            # to date it would put a DB round-trip on a probability flourish
            # that is explicitly not allowed to cost the feed anything.
            #
            # The stamp is ABSOLUTE, which is what makes it survive the cache.
            # A cached DURATION ("5h ago") would be wrong the moment the
            # envelope aged a minute; an ISO instant stays true however long the
            # envelope sits, and the reader's clock does the subtraction.
            "price_observed_at": (
                primary.get("price_observed_at")
                if isinstance(primary.get("price_observed_at"), str)
                else None
            ),
        }
        return resolved, _bout_from_competitors(primary, competitors)
    except Exception as e:  # never break the feed for a probability flourish
        logger.warning("Feed: failed to resolve concept leader for %s: %s", key, e)
        return None, None


async def _score_event_concepts(
    db: AsyncSession,
    now: datetime,
    sport_filter: Optional[Union[str, tuple[str, ...]]],
    ctx=None,
) -> list[dict]:
    """Score event concepts (UFC cards + F1 Grands Prix, L2-84/L2-86) for the
    unified feed — the "UFC 329 / British GP wasn't bubbling" gap. Returns feed
    items with type="concept" that link to /event/{key}.

    Additive: each domain pulls its own data (no dependency on the futures
    candidate pools) and emits candidates the shared _rank_key sort ranks alongside
    everything else. Best-effort — a per-domain failure never drops the others."""
    concepts: list[dict] = []

    # UFC cards (co_equal_list), F1 Grands Prix (winner-field, L2-86 B5) and
    # cycling grand tours (Queue #223 Item 3) — enumerated by the SHARED concept
    # population (#1948), not inline here.
    #
    # This used to be three copies of the same lister-with-try/except, and the
    # warmer kept a fourth, hand-written list of four golf majors. That was
    # survivable only while `_resolve_concept_leader` could build on a cold
    # cache. UX-P089 made it cache-only, which promoted the warm list to the
    # leader's ONLY source — and the two lists had already drifted, so every
    # non-golf concept shipped with no leader and was suppressed on both
    # surfaces. One enumeration, two consumers; they cannot drift again because
    # there is no second list. See `app/utils/event_concept_population.py`.
    #
    # "settled" is admitted so a just-finished marquee card can hold its WHAT-HIT
    # pin (Queue #235 Item 4); non-marquee settled concepts are dropped again in
    # the build loop below.
    from app.utils.event_concept_population import LISTED_STATUSES, list_all_concepts

    concepts += await list_all_concepts(
        db, sport_filter=sport_filter, statuses=LISTED_STATUSES
    )

    # Queue #223 Item 2 / #235 Item 4: calendar-flagged marquee entries. Loaded once
    # per feed build; best-effort (empty map on any failure — no pin, no crash).
    try:
        from app.utils.majors_calendar import (
            calendar_entry_by_concept_key,
            marquee_pin_state,
        )

        _marquee_entries = calendar_entry_by_concept_key()
    except Exception:
        _marquee_entries = {}

        def marquee_pin_state(*_a, **_k):  # type: ignore[misc]
            return None

    feed_items: list[dict] = []
    for c in concepts:
        # #235 Item 4: pin state is calendar-date driven — "live" during the event,
        # "whathit" for T+36h after settlement, None otherwise. Non-marquee concepts
        # always return None here (harmless — score/status still govern them).
        pin_state = marquee_pin_state(c["key"], now, entries=_marquee_entries)
        _is_marquee = c["key"] in _marquee_entries and bool(
            _marquee_entries[c["key"]].get("marquee")
        )
        # A settled concept is only admitted to hold its WHAT-HIT pin; otherwise a
        # finished (non-whathit) concept is dropped exactly as before.
        if c.get("status") == "settled" and pin_state != "whathit":
            continue
        score = _score_event_concept(c, now)
        if score <= 0:
            continue
        latest = c.get("latest_commence")
        _is_whathit = pin_state == "whathit"
        # #1219: name the champion on the WHAT-HIT card. Only for the handful of
        # settled marquee concepts in their T+36h window — resolved from the graded
        # crown so TdF Sunday leads with "Tadej Pogačar — Won" instead of a bare
        # "Final result, see the recap". Best-effort; None keeps the recap fallback.
        _champion = await _resolve_concept_champion(db, c["key"]) if _is_whathit else None
        # #1882: the favourite, for a concept that is NOT in its WHAT-HIT window.
        # Deliberately mutually exclusive with `_champion` — "settled means
        # settled" (standing Alex ruling): a card with a result must lead with the
        # result, never with a probability that is now history. The exclusivity is
        # enforced here, at the one place both are resolved, rather than left to
        # each renderer to remember.
        _leader, _envelope_bout = (
            (None, None)
            if _is_whathit
            else await _resolve_concept_leader(db, c["key"])
        )
        # Q407 Item 3 — a card that cannot show a probability does not ship.
        #
        # Both clients already refuse this card: `DiscoverViewModel.suppressionReason`
        # and `feedItemSuppressionReason` (discover/utils.ts) each return
        # `empty_concept` for a concept with no usable leader and no nameable
        # result. The SERVER had no such gate, so it kept serving them — and a card
        # both surfaces drop is not a harmless no-op, it is a page slot spent on
        # nothing. Measured on production 2026-08-24 at `limit=50&offset=50`:
        # `event:ufc:26aug25` ("Mario Piazzon vs Guilherme Uriel") shipped at score
        # 54 with no `leader`, `marquee_whathit: false` and `entry_count: 0` — a
        # bare tile carrying a name and "5 fights on the card", ranked third on its
        # page. Dropping it here lets the slot refill with a card that can answer
        # something, which is the whole point of the gate.
        #
        # The arms mirror the client predicate exactly, in the same order and for
        # the same reason: the settled arm is FIRST so "settled means settled"
        # holds (a card with a result leads with the result, never with a
        # probability that is now history), and the WHAT-HIT arm admits the card
        # only when it can NAME the result — `_resolve_concept_champion` returns
        # None for an absent or ambiguous crown by design, and a settled concept
        # that cannot say what happened is the same empty envelope as an unsettled
        # one that cannot say what is likely.
        # ux/1070 item 2: a fight card's main event — two fighters, two numbers,
        # from the one two-sided market. It answers the card's question better
        # than the outright leader does (which on a fight card is the most
        # lopsided bout of the night, often not even the one the card is named
        # for), so it is BOTH a thing to render and a thing that can render:
        # a card carrying a real bout is never the bare tile Q407 Item 3 drops.
        #
        # #3058 coverage half: `_attach_headline_bouts` only reaches a card whose
        # main event came from Kalshi (it keys on `main_event_id`, which is None
        # for an events-table-only card), so 7 of 9 UFC cards on the 2026-09-09
        # feed had no bout and printed one name for a two-sided question. The
        # envelope the leader was just read from already held both priced sides,
        # so it stands in when the attach step could not reach the card.
        #
        # The Kalshi-attached bout WINS when both exist. It is the main event's
        # own `futures_outcomes` pair and carries a real `commence_time`; the
        # envelope pair carries none and would replace a known bout time with the
        # card's start date. Preferring the attached one also keeps this a pure
        # coverage change: every card that had a bout before has the same bout now.
        _headline_bout = (
            (c.get("headline_bout") or _envelope_bout) if not _is_whathit else None
        )
        _concept_can_render = bool(_leader) or bool(_headline_bout) or bool(
            _is_whathit
            and _champion
            and (_champion.get("winner") or _champion.get("result_summary"))
        )
        if not _concept_can_render:
            continue
        feed_items.append(
            {
                "type": "concept",
                "score": score,
                "reason": _concept_reason(c),
                "headline": _concept_headline(c, now),
                "data": {
                    "key": c["key"],
                    "name": c["name"],
                    "domain": c["domain"],
                    # #5603: the chip, evidence-tiered by the lister
                    # (`card_sport_label`). `domain` is the routing token —
                    # "ufc" covers every card this MMA adapter emits, Power Slap
                    # and the Contender Series included — so it is not a claim
                    # any source made and it may not be the chip. ABSENT when
                    # the lister has nothing to say, so an older client and
                    # every other domain are untouched.
                    **({"sport_label": c["sport_label"]} if c.get("sport_label") else {}),
                    "status": c["status"],
                    "start_date": c["start_date"],
                    "is_major": c["is_major"],
                    "fight_count": c.get("fight_count", 0),
                    # ANNOTATED — queue 333, C272/B4 zero-read census (#1620).
                    # NOT dead: this same key is a RANKING INPUT read a few hundred lines
                    # up (`feed.py:7633,7640,7648`) to size a concept card. It is
                    # serialized for the same reason `fight_count` beside it is — so the
                    # card can say "184 in the field" without a second request.
                    "entry_count": c.get("entry_count", 0),
                    # Item 2: calendar-flagged marquee => pinned atop the feed while live.
                    "is_marquee": _is_marquee,
                    # #235 Item 4: true only in the post-settlement window — the card
                    # renders the "what happened" framing instead of the live one.
                    "marquee_whathit": _is_whathit,
                    # #1219: graded champion for the WHAT-HIT card. Present only when a
                    # settled concept has an unambiguous crown; the L2-159 renderer
                    # reads winner/result_summary gracefully and never fabricates them.
                    **({"winner": _champion["winner"]} if _champion else {}),
                    **(
                        {"result_summary": _champion["result_summary"]}
                        if _champion and _champion.get("result_summary")
                        else {}
                    ),
                    # #1882: the favourite and its probability, shaped like
                    # `tournament`'s `golfers[0]` so the iOS card reuses the
                    # tournament hero. Absent (not null) when there is no usable
                    # field, so the renderer's "has a leader" test is a presence
                    # test and an older client ignores it.
                    **({"leader": _leader} if _leader else {}),
                    # #5778 — when this card's price was last seen, at the SAME
                    # key and the SAME level a futures card carries it (#5752),
                    # so one `ActionBar` prop serves both and a reader never
                    # learns which card type they are looking at.
                    #
                    # NOT nested under `leader` even though that is where it is
                    # resolved: `leader` is ABSENT on a card with no usable
                    # field, and the age of a price is a fact about the card,
                    # not about the favourite. Served as null in that case
                    # rather than omitted — #2088, the same rule as every key
                    # above that is null-when-checked.
                    "price_observed_at": (
                        _leader.get("price_observed_at") if _leader else None
                    ),
                    # ux/1070 item 2: the main event as a BOUT. Absent (not
                    # null) when the card has no priced two-sided main event, so
                    # a renderer that has not learned it — and every shipped iOS
                    # build — keeps rendering exactly what it rendered before.
                    **({"headline_bout": _headline_bout} if _headline_bout else {}),
                },
                # #235 Item 4: pin while live OR in the T+36h WHAT-HIT window.
                "_marquee_pin": pin_state in ("live", "whathit"),
                "_sort_time": latest.timestamp() if latest is not None else 0,
            }
        )

    return _drop_duplicate_bout_concepts(feed_items)


def _drop_duplicate_bout_concepts(items: list[dict]) -> list[dict]:
    """One fight night is one card — enforced where the cards are SERVED (#4066).

    Alex, phone, 2026-09-08: "the same fight, Pasley vs Berisha, appears TWICE as
    two cards with two numbers (59% and 57%)". Reproduced on production the same
    afternoon at `limit=40`:

        event:ufc:26sep08  "MMA: Pasley vs Berisha"  fight_count 5  leader .585
        event:ufc:26sep09  "Pasley vs Berisha"       fight_count 8  leader .575

    Both are the Sept 8/9 card. `list_card_concepts` already has a rollover fold
    for exactly this, and it refused: the fold tests contiguity over a span that
    mixes the events table's real fight times with Kalshi's `commence_time`,
    which is a CLOSE time a day later (gotcha #14). `26sep08`'s five Kalshi
    tickers commence 04:00–05:20 on the 9th, so the earlier token's span already
    covers the later token's first bout and the `later_first < earlier_last`
    overlap guard fires. Root cause is **#4093** (filed independently the same
    evening off the same two cards, with the same arithmetic), against ux/#1712, whose
    file `event_combat.py` is; the same read shows `26sep12`/`26sep13` split the
    same way.

    This is not a patch for that bug. "Never serve one bout as two cards" is a
    guarantee the FEED owes regardless of what the concept lister hands it —
    twins in the events table (lane1, D35 = A) would split a card the same way
    with the fold working perfectly. So the rule lives here, keyed on the one
    thing both halves agree about: who is in the main event.

    The keeper is the RICHER half — the one carrying a priced `headline_bout`,
    two names and two numbers — and only then the higher score, first-wins on a
    tie. Richness leads deliberately, because score does not track it: the
    `_score_event_concept` card-size bonus reads `fight_count`, so the half
    holding more of OUR rows can outrank the half that can actually render the
    bout, and on the Sept 8/9 pair it does. (That bonus is the same untrusted
    count wearing a ranking hat; it stays for now because removing it moves
    slots, and this ship changes what cards SAY, not which ones get one —
    logged on #4066 for the ranking pass, #4080.)

    Original order is preserved: this is a filter over the candidate pool, never
    a re-rank. An unidentifiable card is always kept (see `_concept_bout_key`),
    and a card that raises while being read is kept too — one bad item must
    never wipe the pass (gotcha #42).
    """

    def _key(item: dict) -> Optional[tuple]:
        try:
            return _concept_bout_key(item.get("data") or {})
        except Exception:
            logger.debug("concept dedup: unreadable item", exc_info=True)
            return None

    def _rank(item: dict) -> tuple:
        try:
            renders_bout = bool((item.get("data") or {}).get("headline_bout"))
        except Exception:
            renders_bout = False
        return (1 if renders_bout else 0, item.get("score") or 0)

    keys = [_key(item) for item in items]
    winner: dict[tuple, int] = {}
    for idx, key in enumerate(keys):
        if key is None:
            continue
        best = winner.get(key)
        if best is None or _rank(items[idx]) > _rank(items[best]):
            winner[key] = idx
    survivors = [
        item
        for idx, (item, key) in enumerate(zip(items, keys))
        if key is None or winner[key] == idx
    ]

    # #11943: also dedupe concept cards sharing the same `(domain, sport_label, start_date)`
    # when `start_date` is a full ISO timestamp and their key date tokens sit on the
    # same or adjacent UTC calendar day (such as `event:ufc:26nov06` and
    # `event:ufc:26nov07ufcfightnight` both starting at `2026-11-07T22:00:00+00:00`).
    def _start_info(item: dict) -> Optional[tuple[str, str, str, date]]:
        try:
            d = item.get("data") or {}
            domain = str(d.get("domain") or "").strip().lower()
            sport_label = str(d.get("sport_label") or "").strip().lower()
            start_date = str(d.get("start_date") or "").strip()
            token = str(d.get("key") or "").rsplit(":", 1)[-1]
            if domain and "T" in start_date and len(token) >= 7:
                key_day = datetime.strptime(token[:7].lower(), "%y%b%d").date()
                return (domain, sport_label, start_date, key_day)
        except Exception:
            logger.debug("concept dedup: unreadable start_date", exc_info=True)
        return None

    infos = [_start_info(item) for item in survivors]
    dropped_indices: set[int] = set()
    for idx_a, info_a in enumerate(infos):
        if info_a is None or idx_a in dropped_indices:
            continue
        dom_a, label_a, start_a, day_a = info_a
        for idx_b in range(idx_a + 1, len(infos)):
            info_b = infos[idx_b]
            if info_b is None or idx_b in dropped_indices:
                continue
            dom_b, label_b, start_b, day_b = info_b
            if (dom_a, label_a, start_a) != (dom_b, label_b, start_b):
                continue
            if abs((day_a - day_b).days) > 1:
                continue
            if _rank(survivors[idx_b]) > _rank(survivors[idx_a]):
                dropped_indices.add(idx_a)
                break
            else:
                dropped_indices.add(idx_b)
    return [
        item for idx, item in enumerate(survivors) if idx not in dropped_indices
    ]


#: How far apart a one-fight card's date and its bout's event may sit and still be
#: the same night. Kalshi's `commence_time` is a CLOSE time (gotcha #14) and the
#: concept token is a UTC date, so a real match differs by a day; a rematch never
#: lands inside two.
_SINGLE_FIGHT_CONCEPT_DATE_SLACK_DAYS = 2


def _concept_card_date(data: dict) -> Optional[date]:
    """The calendar date a concept card is for, or ``None`` when unreadable.

    `start_date` first (an ISO date or datetime, or None); the key's own date
    token (`event:ufc:26oct02`) is the fallback, because the lister leaves
    `start_date` None for a card whose only time is a market opening."""
    raw = data.get("start_date")
    if isinstance(raw, str) and len(raw) >= 10:
        try:
            return date.fromisoformat(raw[:10])
        except ValueError:
            pass
    token = str(data.get("key") or "").rsplit(":", 1)[-1]
    try:
        return datetime.strptime(token, "%y%b%d").date()
    except ValueError:
        return None


def _drop_single_fight_concepts_shown_as_events(items: list[dict]) -> list[dict]:
    """A fight card holding ONE fight yields to that fight's own event card (#2620).

    Production `/sports`, 2026-10-02 12:55Z (fight day): event 15321791,
    *Mohammad Fahmi vs Ahmed El Sisy*, Fahmi 0.5628, on page 1 — and concept
    `event:ufc:26oct02`, `fight_count: 1`, whose `headline_bout` is the same
    two fighters at the same 0.5628, on page 2. One question, two cards. The
    concept is a container; with one fight in it, it contains nothing the event
    card does not already show.

    `_drop_duplicate_bout_concepts` folds concept against concept and never sees
    an event card, so the rule lives here, in the display chain, where both card
    types share one pool. It runs after the last pass that deletes event cards
    (the Discover noise filter), so it only ever yields to an event card that is
    still going to be served — a concept whose event was filtered out keeps its
    card and the fight is still shown once.

    Deliberately narrow, the same way `_concept_bout_key` is — dropping a card we
    misread is worse than serving one twice:

    * only a UFC concept with `fight_count == 1`. Two or more fights means the
      card holds bouts the event cards may not; 0 (or absent) means we do not
      know what it holds.
    * only when its main event's surnames equal an MMA event card's two
      surnames, within `_SINGLE_FIGHT_CONCEPT_DATE_SLACK_DAYS` of the card's
      date. An unreadable date keeps the card.
    * never a calendar-marquee concept (`is_marquee` / the pin). A marquee
      card is a hub the edition is entitled to lead with, not a duplicate.

    A filter, never a re-rank; an item that raises while being read is kept
    (gotcha #42).
    """
    fights: dict[frozenset, list[date]] = {}
    for item in items:
        if item.get("type") != "event":
            continue
        try:
            data = item.get("data") or {}
            if not str(data.get("sport") or "").startswith("mma"):
                continue
            surnames = frozenset(
                _concept_surname(data.get(side) or "")
                for side in ("home_team", "away_team")
            )
            if len(surnames) != 2 or "" in surnames:
                continue
            fights.setdefault(surnames, []).append(
                date.fromisoformat(str(data.get("commence_time") or "")[:10])
            )
        except Exception:
            logger.debug("single-fight concept dedup: unreadable event", exc_info=True)
    if not fights:
        return items

    def _shown_as_event(item: dict) -> bool:
        if item.get("type") != "concept":
            return False
        try:
            data = item.get("data") or {}
            if data.get("domain") != "ufc" or data.get("fight_count") != 1:
                return False
            if data.get("is_marquee") or item.get(MARQUEE_PIN_KEY):
                return False
            key = _concept_bout_key(data)
            card_date = _concept_card_date(data)
            if key is None or card_date is None:
                return False
            return any(
                abs((day - card_date).days) <= _SINGLE_FIGHT_CONCEPT_DATE_SLACK_DAYS
                for day in fights.get(key[1], ())
            )
        except Exception:
            logger.debug("single-fight concept dedup: unreadable concept", exc_info=True)
            return False

    return [item for item in items if not _shown_as_event(item)]


async def _candidate_tag_counts(
    db: AsyncSession,
) -> dict[str, dict[str, int]]:
    """Count what the CANDIDATE predicate ADMITS, per category.

    Active events (live, scheduled within 12h, completed within 24h) and open
    futures markets. This is a count of rows that are ELIGIBLE to be considered,
    which is not the same thing as a count of what a reader will see, and the
    difference is #4920: candidate admission is necessary, not sufficient.
    ``get_tag_counts`` below prefers a measured render count wherever it has one
    and falls back to this.

    Kept whole, comments and all, as the fallback path. It is still the only
    answer available for a category the producer has not measured, and it is the
    answer this route gave for its entire life before #4920.
    """
    now = datetime.now(timezone.utc)
    recent_cutoff = now - timedelta(hours=24)
    upcoming_cutoff = now + timedelta(hours=12)

    from sqlalchemy import text

    # Both statements below GROUP BY the ORDINAL, not the output alias.
    #
    # `GROUP BY category` looks like it names the `AS category` alias. In
    # PostgreSQL it does not, whenever a table in the FROM has a real column of
    # that name: an input column takes precedence over an output alias in
    # GROUP BY, and the alias is only consulted when nothing else matches.
    # `futures_markets` HAS a `category` column (models.py, right beside
    # `llm_sport_category`), so the futures statement grouped by
    # `futures_markets.category` and left the selected
    # `COALESCE(llm_sport_category, 'other')` ungrouped —
    #
    #     GroupingError: column "futures_markets.llm_sport_category" must
    #     appear in the GROUP BY clause or be used in an aggregate function
    #
    # — an unhandled exception, so `/api/feed/tag-counts` returned Starlette's
    # plain-text 500 and `/categories` rendered "Failed to load categories".
    # That was true from the day the route was written (`c536d738`,
    # 2026-03-01): the column it collides with was already there. The page has
    # never worked.
    #
    # An ordinal cannot be captured by a column name, so it is the fix that
    # does not depend on the schema staying as it is today. The events
    # statement was NOT failing — `events` and `sports` have no `category`
    # column — but it is the identical shape one migration away from the
    # identical silent breakage, so it groups by ordinal too. Verified
    # byte-identical against production before and after the change.
    # Guards: `tests/test_sql_group_by_alias_collision.py` (repo-wide, static)
    # and `tests/integration/test_tag_counts_real_postgres.py` (this handler's
    # own statements, prepared by a real PostgreSQL).

    # #14086: compile `candidate_window_conditions` directly so `_score_events`
    # and `_candidate_tag_counts` evaluate ONE predicate definition with zero
    # hand-written SQL duplication, while preserving the `text(...)` literal
    # shape required by `test_tag_counts_category_vocabulary.py` and
    # `scripts/evals/tag_counts_group_by_mutations.py`.
    from sqlalchemy import bindparam
    from sqlalchemy.dialects import postgresql

    candidate_conditions = candidate_window_conditions(
        now=now,
        live_start_cutoff=now + timedelta(hours=1),
        upcoming_cutoff=upcoming_cutoff,
        recent_cutoff=recent_cutoff,
        marquee_upcoming_cutoff=now + timedelta(hours=MARQUEE_UPCOMING_WINDOW_HOURS),
        marquee_sport_keys=MARQUEE_UPCOMING_SPORT_KEYS,
    )
    compiled_where = and_(*candidate_conditions).compile(
        dialect=postgresql.dialect(paramstyle="named"),
    )
    candidate_where_sql = re.sub(
        r"\(__\[POSTCOMPILE_([a-zA-Z0-9_]+)\]\)",
        r":\1",
        str(compiled_where),
    )
    expanding_binds = [
        bindparam(compiled_where.bind_names[bp], expanding=True)
        for bp in compiled_where.binds.values()
        if bp.expanding
    ]
    candidate_where_params = {
        name: (
            sorted(val)
            if isinstance(val, (set, frozenset))
            else list(val)
            if isinstance(val, tuple)
            else val
        )
        for name, val in compiled_where.params.items()
    }

    # Count events by sport key prefix (first segment before '_')
    event_counts_stmt = text(f"""
            SELECT
                CASE
                    WHEN sports.key LIKE 'americanfootball_%' THEN 'football'
                    WHEN sports.key LIKE 'basketball_%' THEN 'basketball'
                    WHEN sports.key LIKE 'baseball_%' THEN 'baseball'
                    WHEN sports.key LIKE 'icehockey_%' THEN 'hockey'
                    WHEN sports.key LIKE 'soccer_%' THEN 'soccer'
                    WHEN sports.key LIKE 'mma_%' THEN 'mma'
                    WHEN sports.key LIKE 'boxing_%' THEN 'boxing'
                    WHEN sports.key LIKE 'golf_%' THEN 'golf'
                    WHEN sports.key LIKE 'tennis_%' THEN 'tennis'
                    WHEN sports.key LIKE 'cricket_%' THEN 'cricket'
                    WHEN sports.key LIKE 'rugbyleague_%' OR sports.key LIKE 'rugbyunion_%' THEN 'rugby'
                    WHEN sports.key LIKE 'aussierules_%' THEN 'aussierules'
                    WHEN sports.key LIKE 'esports_%' THEN 'esports'
                    WHEN sports.key LIKE 'lacrosse_%' THEN 'lacrosse'
                    -- 'motorsports', PLURAL — matches `llm_sport_category` (#2627).
                    WHEN sports.key LIKE 'motorsport_%' OR sports.key LIKE 'racing_%' THEN 'motorsports'
                    ELSE 'other'
                END AS category,
                COUNT(*) AS cnt
            FROM events
            JOIN sports ON events.sport_id = sports.id
            WHERE ({candidate_where_sql})
            GROUP BY 1
        """)
    if expanding_binds:
        event_counts_stmt = event_counts_stmt.bindparams(*expanding_binds)
    event_counts_result = await db.execute(event_counts_stmt, candidate_where_params)
    event_counts: dict[str, int] = {}
    for row in event_counts_result.all():
        event_counts[row.category] = row.cnt

    # Count futures by llm_sport_category
    futures_counts_result = await db.execute(
        text("""
            SELECT
                COALESCE(llm_sport_category, 'other') AS category,
                COUNT(*) AS cnt
            FROM futures_markets
            WHERE status = 'open'
              AND event_id IS NULL
              AND (resolution_date IS NULL OR resolution_date >= :now)
            GROUP BY 1
        """),
        {"now": now},
    )
    futures_counts: dict[str, int] = {}
    for row in futures_counts_result.all():
        futures_counts[row.category] = row.cnt

    # Merge into response
    all_categories = set(event_counts.keys()) | set(futures_counts.keys())
    counts = {}
    for cat in sorted(all_categories):
        counts[cat] = {
            "events": event_counts.get(cat, 0),
            "futures": futures_counts.get(cat, 0),
        }

    return counts


@router.get("/tag-counts")
async def get_tag_counts(
    db: AsyncSession = Depends(get_db),
):
    """Item counts per category for the Browse index — what the PAGE renders.

    #4920. The tile advertised ``Tennis — 368 events · 4,627 markets`` and the
    page rendered eleven cards. Measured on production 2026-09-11 04:36-05:05Z,
    all 28 visible tiles over-promised and not one was correct; the worst was
    cricket at 784 promised against 1 delivered.

    The honest number was never missing. ``GET /api/feed?category=X`` already
    returns a ``total`` equal to what it renders, so this route's own long-
    standing promise — "this count is a promise about what the category page
    will show" — is kept by READING that number rather than by writing the
    predicate a third time. `app/tasks/tag_counts_warm.py` measures it per
    category; this route prefers it wherever it exists.

    🔴 THE FALLBACK IS THE OLD COUNT, NOT A ZERO. A category the producer has
    not measured keeps its candidate number, because ``/categories`` deletes a
    tile whose counts sum to zero (#2627) and a cold Redis must not empty the
    Browse grid. A measured zero IS published and DOES delete the tile — that is
    #2627 working correctly, and on the production read above exactly one tile
    moves that way (``horse_racing``: candidate 1, renders 0).

    ``source`` is per category and machine-only: ``rendered`` where the count
    came from the pipeline, ``candidate`` where this route still guesses. It is
    how the fix is verified from outside without re-deriving it, and no client
    prints it.
    """
    from app.utils import tag_counts_cache

    counts = await _candidate_tag_counts(db)
    rendered, created_at = tag_counts_cache.read()

    for cat, measured in (rendered or {}).items():
        if cat not in counts:
            # The producer enumerates from this same candidate map, so a
            # category here that is not there means the two have drifted (a
            # category emptied out between the warm and now). Ignore it rather
            # than invent a tile: this route may only ever correct a number the
            # candidate pass already publishes, never add one.
            continue
        if not isinstance(measured, dict):
            continue
        events = measured.get("events")
        futures = measured.get("futures")
        if not isinstance(events, int) or not isinstance(futures, int):
            # A half-written or wrongly-typed entry is "not measured", which is
            # the candidate count — never a zero (see above).
            continue
        counts[cat] = {"events": events, "futures": futures, "source": "rendered"}

    for cat, entry in counts.items():
        entry.setdefault("source", "candidate")

    return {"counts": counts, "rendered_built_at": created_at}
