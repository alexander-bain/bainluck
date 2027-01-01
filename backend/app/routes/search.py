"""Search API endpoints: /search, /typeahead, /search/trending, /search/completions, /search-suggestions.

Moved here from ``routes/events.py``, byte for byte, so Search can change without a
49,000-line file changing with it (#14073). ``main.py`` mounts this router under the same
``/api/events`` prefix, before the events router, so every address and every answer is
what it was.

The helpers these routes call still live in ``routes/events.py`` and are imported below
by name. That module imports this one as its last statement, and this one puts the names
in :data:`OLD_NAMES_ON_EVENTS` back on it, so ``from app.routes.events import
search_events`` still works. The logger is that module's own, so log lines keep their name.
"""

import asyncio
import contextvars
import json
import os
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any, NamedTuple, Optional

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy import and_, case, cast, false, func, or_, select, String, text, union
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from sqlalchemy.sql.visitors import replacement_traverse

from app.config.major_team_search import MAJOR_TEAM_QUERY_ALIASES
from app.config.person_aliases import resolve_reviewed_person_alias
from app.config.team_aliases import expand_club_short_forms
from app.dependencies.auth import get_optional_user
from app.models import Event, FuturesMarket, FuturesOutcome, Sport, Team, User
from app.services import get_db
from app.services.anchor_channel import market_born_duplicates_on_page
from app.services.same_instant_refutation import same_instant_refuted_on_page
from app.services.unplayable_listings import without_unplayable
from app.utils.blank_event_cards import not_a_blank_card
from app.utils.card_projected_pair import (
    attach_card_projected_pair,
    card_projection_read_timeout_ms,
    event_live_projection,
    LIVE_PROJECTION_KEY,
)
from app.utils import search_matched_outcome, search_typo_fallback
from app.utils import search_salience_rerank as salience
from app.utils.futures_liveness import ENTITY_LINKS_METADATA_KEY
from app.utils.cu_entity_search import (
    OPTION_WORD_MATCH,
    STATE_BUDGET,
    STATE_FAILED,
    TITLE_ENTITY_MATCH,
    TOPIC_WORDINGS,
    EntityHit,
    fill_page,
    fill_page_by_words,
    named_entities,
    rank_hits,
)
from app.utils.event_completion import EVENT_SUSPENDED
from app.utils.event_rails import live_first_order, live_scheduled_settled_order
from app.utils.event_twin_fold import fold_twin_events
from app.utils.explicit_search import explicit_search, number_search_intent
from app.utils.feed_market_quality import FEED_MIN_REAL_PROBABILITY
from app.utils.feed_reasons import _points as format_movement_points
from app.utils.futures_price_screen import withheld_team_market_price_ids
from app.utils.game_market_club_names import SEARCH_CARD_FIELDS, TYPEAHEAD_CARD_FIELDS
from app.utils.kalshi_expiration_start import recover_kalshi_expiration_starts
from app.utils.kalshi_occurrence_start import loaded_sport_key
from app.utils.lifecycle import served_event_status
from app.utils.market_display_name import futures_reader_name, rewrite_question_colon_display
from app.utils.market_label_normalization import (
    non_sport_topic_label,
    rewrite_venue_league_vocabulary,
)
from app.utils.name_normalization import expand_search_terms
from app.utils.plain_total_title import plain_total_title, total_title_sport
from app.utils.pregame_projection import attach_pregame_projection, read_pregame_projections
from app.utils.proven_duplicates import (
    bridged_canonical_ids,
    folded_card_numbers_batch,
    FoldedBlendView,
    not_a_proven_duplicate,
)
from app.utils.registered_futures_pairs import get_registered_futures_pair
from app.utils.search_cache import (
    THIN_FUTURES_OUTCOME_ARM_STATES,
    is_complete_search_answer,
    SEARCH_CACHE_HEADER,
    SEARCH_HEAD_WARMER_TTL_SECONDS,
    search_last_good_cache_key,
    SEARCH_LAST_GOOD_TTL_SECONDS,
    search_response_cache_enabled,
    search_response_cache_key,
    search_response_ttl_seconds,
    SEARCH_THIN_RESPONSE_TTL_SECONDS,
    shed_answer_ttl_seconds,
)
from app.utils.search_collections import attach_search_collections, attach_typeahead_collections
from app.utils.search_fixture_dedup import collapse_duplicate_fixtures
from app.utils.search_headline_contender import (
    contender_patterns,
    contender_word_pattern,
    HEADLINE_MARKET_TIER,
    is_traded_contender_market,
    on_page_contender_candidates,
    promote_headline_contenders,
)
from app.utils.search_intent import parse_intent, promote_answering_rows
from app.utils.search_match_class import (
    PROMINENT_SPORT_KEYS as _SEARCH_PROMINENT_SPORT_KEYS,
    query_is_entity_name,
    query_names_both_sides,
    query_names_participant,
    query_resolves_team,
)
from app.utils.settled_hero import is_finished_status
from app.utils.settled_prematch_batch import attach_settled_prematch_odds
from app.utils.search_instant_answer import instant_answer
from app.utils.search_instant_page import (
    side_market_board_first_in_the_dropdown,
    winner_board_first_in_the_dropdown,
)
from app.utils.search_winner_first import WINNER_WORDS
from app.utils.team_search_dedupe import (
    drop_generic_copies_of_college_rows,
    label_school_cards,
    school_sport_cards,
)
from app.utils.venue_settlement_reader import attach_venue_settlement

import app.routes.events as _events_module
from app.routes.events import (
    LIVE_SEARCH_REFRESH_HEADER,
    _EVENT_POOL_FETCH_LIMIT,
    _EVENT_POOL_SIZE,
    _FUTURES_OPEN_STATUS_SQL,
    _IDENTITY_SUBSTITUTED_KINDS,
    _MATCHUP_LAST_MEETING_LIMIT,
    _ORIG_ROSTER_PLAYER_TEAM_QUERY,
    _ParallelFuturesResult,
    _SEARCH_BRIDGE_GHOST_LOOKBACK_SLACK_DAYS,
    _SEARCH_BRIDGE_GHOST_SCAN_LIMIT,
    _SEARCH_BYE_FINALS_CAP,
    _SEARCH_DEADLINE_MS,
    _SEARCH_MIN_STAGE_TIMEOUT_MS,
    _SEARCH_FUTURES_MARKET_WEIGHT,
    _SEARCH_FUTURES_PAGE,
    _SEARCH_FUTURES_REFILL,
    _SEARCH_FUTURES_WINDOW,
    _SEARCH_LIVE_REFRESH_TIMEOUT_S,
    _SEARCH_MULTI_TERM_CORRECTION_FLOOR,
    _SEARCH_OPEN_NOW_SLICE,
    _SEARCH_RESTART_WINDOW_SECONDS,
    _SEARCH_STARTED_STATUSES,
    _SEARCH_STATUSES,
    _SEARCH_TEAM_WINDOW,
    _SEARCH_TS_CONFIG_SQL,
    _SEARCH_WORD,
    _TEAM_PREFIX_REFUSED_TOKENS,
    _TYPEAHEAD_DEADLINE_MS,
    _TYPEAHEAD_FUTURES_POOL,
    _TYPEAHEAD_OUTCOME_ARM_TIMEOUT_MS,
    _TYPEAHEAD_OPEN_NOW_SLICE,
    _admit_search_future,
    _alias_futures_arms,
    _alias_lead_futures_arms,
    _answers_a_served_game_card,
    _apply_search_statement_timeout,
    _apply_search_synonyms,
    _batch_search_withheld_prices,
    _broadcast_slot_scope,
    _build_event_team_lookup,
    _build_expanded_ilike,
    _build_league_ticker_match,
    _build_round_word_ilike,
    _build_search_top_outcomes,
    _build_team_search_filter,
    _build_word_start_ilike,
    _can_batch_search_withheld_prices,
    _can_resolved_team_rewrite_futures,
    _city_lead_tier_order_key,
    _clean_search_terms,
    _club_phrase_event_admissions,
    _club_phrase_event_arms,
    _compose_futures_families,
    _dedup_verified_title_markets,
    _demote_teamless_sport,
    _detect_query_awards_concept,
    _detect_query_golf_major_concept,
    _detect_query_names_ufc,
    _detect_query_world_cup_concept,
    _escape_like,
    _event_arm_expanded,
    _event_name_match,
    _event_search_vector,
    _event_teamless_sport_order_key,
    _exact_marquee_team_order_key,
    _exact_name_matches_first,
    _expanded_tsquery,
    _fetch_sunk_slot_outcome_rows,
    _filter_headline_contenders_against_subject_page,
    _force_cache_rebuild,
    _force_search_cache_rebuild,
    _SEARCH_SCAFFOLDING,
    _suppress_search_log,
    _forced_custom_plan,
    _format_event_with_aggregated_odds,
    _format_futures_for_search,
    _fts_filter,
    _futures_card_has_no_answer,
    _market_volume,
    _futures_game_already_played,
    _futures_market_prices_all_withheld,
    _futures_multi_term_name_conditions,
    _futures_name_arms,
    _futures_name_match_term,
    _futures_postseason_now_order_key,
    _futures_postseason_round_order_key,
    _futures_refill_in_hand,
    _futures_row_is_traded,
    _futures_season_order_key,
    _futures_untraded_order_key,
    _game_listing_event_id,
    _has_extractable_trigram,
    _headline_contender_statement,
    _insert_window_cut_contender,
    _intent_day_order_key,
    _is_finished_club_word,
    _is_individual_sport,
    _is_marquee_team_sport_key,
    _is_over_match_cap,
    _is_query_timeout,
    _is_teamless_sport,
    _is_the_reviewed_title_board,
    _last_match_query,
    _last_token_prefix_tsquery,
    _lead_team_finals_with_latest_fallback,
    _lead_team_next_match_query,
    _live_twin_first,
    _load_gei_percentiles,
    _log_safe,
    _log_search_partial_part,
    _search_card_asks_the_registry,
    _log_search_partial_response,
    _market_facts,
    _market_has_outcome,
    _marquee_club_sport_categories,
    _matchup_subject,
    _multi_term_outcome_match,
    _multi_term_team_correction_rank,
    _names_person_name_award,
    _needs_sunk_slot_outcome_arm,
    _next_match_query,
    _nickname_names_participant,
    _normalize_futures_dedup_key,
    _normalize_team_sport_key,
    _outcome_market_ids,
    _outcome_whole_word,
    _partial_search_parts,
    _person_alias_literal_futures_arms,
    _pick_team_row_per_name,
    _pick_ufc_card_concept,
    _place_todays_finals,
    _plain_total_title_futures_arms,
    _pool_start_floor,
    _postseason_round_event_scope,
    _postseason_round_lead_match,
    _postseason_round_lead_predicate,
    _prime_search_verified_title,
    _query_name_match,
    _search_question_identity,
    _query_names_concept,
    _query_names_team_card,
    _query_names_typeahead_concept,
    _reader_name_override_futures_arms,
    _recent_final_window_start,
    _recheck_cached_number_search_cards,
    _record_search_query,
    _recover_search_session,
    _register_search_parallel_gate,
    _register_search_parallel_task,
    _related_game_listing,
    _repair_search_card_club_names,
    _request_is_automation,
    _rerank_search_futures,
    _rescue_teams_from_rows,
    _resolve_broadcast_slot,
    _resolve_postseason_games,
    _resolve_sport_aliases,
    _resolve_typeahead_outcome_arm,
    _resolved_club_outcome_match,
    _resolved_club_words,
    _resolved_search_sport_category,
    _resolved_team_event_filter,
    _roster_player_name_key,
    _roster_player_team_ids,
    _roster_player_team_query,
    _route_super_bowl_search,
    _winner_boards_first,
    _winner_question_futures_arms,
    _run_number_search,
    _run_parallel_search_futures,
    _same_pairing,
    _search_bye_finals_probe,
    _search_bye_team_ids,
    _search_concept_evidence,
    _search_container_parent_ids,
    _search_games_page_window,
    _search_games_total_pages,
    _search_headline_bound_ms,
    _search_ladder_member_folded_ids,
    _search_outcome_arm_bound_ms,
    _search_market_is_past_and_frozen,
    _search_owned_outcome_names,
    _search_rank,
    _search_rank_order_key,
    _search_rank_tsquery,
    _search_same_question_as_a_kept_card,
    _search_same_question_folded_ids,
    _search_sport_facets,
    _search_stale_game_market_ids,
    _search_surviving_legs,
    _search_tag_boost_keys,
    _search_verified_titles,
    _search_withheld_price_ids,
    _search_worker_age_seconds,
    _select_search_futures_page_with_ladder_fold,
    _serve_stale_and_refresh,
    _settled_day_order_key,
    _sink_over_match_cap,
    _split_futures_arms,
    _split_terms_order_key,
    _sport_facet_labels,
    _stamp_linked_event_kickoff,
    _start_settled_event_prefetch,
    _strip_search_scaffolding,
    _sunk_slot_spare_rows,
    _super_bowl_search_report,
    _team_card_keyed,
    _team_card_lead_order_key,
    _team_card_lead_sport_keys,
    _team_evidence_sport_categories,
    _team_marquee_order,
    _team_nickname_event_admissions,
    _team_nickname_event_arms,
    _team_nickname_futures_arms,
    _team_nickname_team_arms,
    _team_nickname_team_order,
    _team_row_aliases,
    _team_search_rank,
    _todays_final_order_key,
    _topic_category_futures_arms,
    _topic_core_futures_arms,
    _topic_split_futures_arms,
    _typeahead_attach_venue_settlement,
    _typeahead_event_pool_window,
    _typeahead_event_text,
    _typeahead_evidence,
    _typeahead_final_score,
    _typeahead_fold_twins,
    _typeahead_headline_bound_ms,
    _typeahead_infix_only_event,
    _typeahead_lead_fixtures_first,
    _typeahead_outcome_arm_budget_ms,
    _typeahead_settlement_facts,
    _typeahead_seven_without_served_game_winners,
    _typeahead_sliced_futures,
    _typeahead_split_rows,
    _typeahead_stamp_related_game_listings,
    _typeahead_start_outcome_arm_beside,
    _typeahead_stem_only_event,
    _typeahead_stem_only_futures,
    _typeahead_stoppage,
    _typeahead_suspended_last,
    _typeahead_team_sport_category,
    _unify_school_st_spelling,
    _upsert_query_derived_concept,
    _upsert_search_query_derived_concept,
    _wc_concept_dict,
    _weighted_search_vector,
    _window_cut_contender_armed,
    _with_search_parallel_cleanup,
    latest_odds_per_bookmaker_query,
    logger,
    search_parallel_stages_enabled,
)

router = APIRouter()


#: Markets read for one search by a nickname and an option's words. They are ranked here,
#: so the read takes more than a page; a school has about 60 on a full winter slate.
_TOPIC_WORD_CANDIDATES = 200


async def _topic_word_hits(
    db: AsyncSession, terms: list[str], deadline: float | None, *, endpoint: str = "search"
) -> tuple[list[EntityHit], str]:
    """Open markets titled in a venue's words for a nickname, with the other words in one option.

    `stanford march madness`: "Men's 2027 College Basketball Champion", Stanford one of its
    options. The arms are `_topic_split_futures_arms`; a search with no nickname in it, or
    nothing beside one, has none and no statement is sent. Bounded like the endpoint's other
    option reads (the dropdown has its own, shed under the stage floor as its split read is)
    and inside a savepoint, so a cut-off read costs only itself. Returns the markets and
    one of ``absent`` / ``shed`` / ``budget_exceeded`` / ``read`` (gotcha #53).
    """
    arms = _topic_split_futures_arms(terms)
    if not arms:
        return [], "absent"
    bound_ms = _search_outcome_arm_bound_ms(deadline)
    if endpoint == "typeahead":
        left_ms = (
            _SEARCH_DEADLINE_MS if deadline is None else int((deadline - time.monotonic()) * 1000)
        )
        bound_ms = min(left_ms, _TYPEAHEAD_OUTCOME_ARM_TIMEOUT_MS)
        if bound_ms < _SEARCH_MIN_STAGE_TIMEOUT_MS:
            bound_ms = None
    if bound_ms is None:
        _log_search_partial_part(
            part="futures_topic_words", reason="shed", elapsed_ms=0, endpoint=endpoint
        )
        return [], "shed"
    found = union(
        *(
            select(FuturesMarket.id).where(arm, FuturesMarket.status == _FUTURES_OPEN_STATUS_SQL)
            for arm in arms
        )
    ).subquery()
    stmt = (
        select(
            FuturesMarket.id,
            FuturesMarket.name,
            FuturesMarket.external_id,
            FuturesMarket.market_tier,
            FuturesMarket.volume,
        )
        .where(FuturesMarket.id.in_(select(found.c.id)))
        .order_by(
            FuturesMarket.market_tier.asc().nulls_last(),
            FuturesMarket.volume.desc().nulls_last(),
            FuturesMarket.id,
        )
        .limit(_TOPIC_WORD_CANDIDATES)
    )
    await _apply_search_statement_timeout(db, deadline, bound_ms=bound_ms)
    savepoint = await db.begin_nested()
    started = time.perf_counter()
    try:
        rows = (await db.execute(stmt)).all()
    except Exception as exc:  # noqa: BLE001 - re-raised unless it is the bound
        await savepoint.rollback()
        if not _is_query_timeout(exc):
            raise
        _log_search_partial_part(
            part="futures_topic_words",
            reason="budget_exceeded",
            elapsed_ms=round((time.perf_counter() - started) * 1000),
            endpoint=endpoint,
        )
        return [], "budget_exceeded"
    finally:
        await _apply_search_statement_timeout(db, deadline)
    await savepoint.commit()
    return [
        EntityHit(
            market_id=row.id,
            title=row.name or "",
            entity_id=0,
            provenance=OPTION_WORD_MATCH,
            external_id=row.external_id or "",
            market_tier=row.market_tier,
            volume=float(row.volume or 0),
        )
        for row in rows
    ], "read"


async def _search_named_entities(
    db: AsyncSession, q: str, query_terms, markets, deadline: float
) -> tuple:
    """The things ``q`` names among those tied to these markets' options (#14073).

    One small read under the tie read's own bound, and only when it can change a card:
    a market here has words left for an option, no option of it spells them, and the
    registry ties things to its options. A search the title answers, a board that
    prints the name typed, a page with no tied option and a request with no time left
    read nothing. Empty on every such path: the cards are then led by the words alone,
    as they were. The log never holds what was typed.
    """
    among: set[int] = set()
    for m in markets:
        tied = search_matched_outcome.tied_option_entities(m)
        if tied and _search_card_asks_the_registry(m, query_terms):
            among |= tied
    if not among or time.monotonic() >= deadline:
        return ()
    found = await named_entities(db, q, among)
    logger.info(
        "search named entities state=%s elapsed_ms=%s tied=%d named=%d",
        found.state,
        found.elapsed_ms,
        len(among),
        len(found.entities),
    )
    return found.entities


def _search_future_card(market, withheld, *, query_terms, verified, named_entities) -> dict:
    """A futures card of ``GET /search``: the shared card, and what the search names on it.

    ``matched_outcome`` (#14073) is stamped here and not in the shared formatter, which
    also makes the cards of a collection page: those carry no such field. Read off the
    finished rows, so it says the number its own row prints. The field's contract is the
    docstring of ``app.utils.search_matched_outcome``.
    """
    card = _format_futures_for_search(
        market,
        withheld,
        query_terms=query_terms,
        verified=verified,
        named_entities=named_entities,
    )
    card["matched_outcome"] = search_matched_outcome.matched_outcome(
        market, card["top_outcomes"], named_entities
    )
    return card


def _search_named_leaders(markets, cards, query_terms, withheld_by_market, named_entities) -> dict:
    """market id -> the option at the head of its card that the search names, unmarked.

    #14073. A card marks the option the search names (``query_match``) only when it had
    to move it to the head. An option that already leads on price is left exactly as it
    was, which is right for the card and tells the instant answer nothing: a leader may
    be the school typed or only the favourite. This asks the card's own rule
    (``_search_query_matched_leg``) which option the search names, with nothing said to
    lead, and keeps the cards where that option is the one at the head.

    The rule takes the first of several equal matches in the board's order. The head is
    put first here, and that is the true order as far as it matters: had the rule taken
    any other option on the real board, the card would have moved and marked it, and
    such a card is skipped. Reads rows already loaded for the cards: no statement.

    Each entry is ``{"outcome_id", "entity_id"}``; the entity is the registry's thing
    behind the option when the search named one, as ``matched_outcome`` carries it.
    """
    by_id = {market.id: market for market in markets}
    out: dict = {}
    for card in cards:
        market = by_id.get(card.get("id"))
        top = card.get("top_outcomes") or []
        lead = top[0] if top else None
        if market is None or not isinstance(lead, dict) or lead.get("query_match"):
            continue
        legs = list(getattr(market, "outcomes", None) or ())
        head = next((leg for leg in legs if leg.id == lead.get("id")), None)
        if head is None:
            continue
        named = _events_module._search_query_matched_leg(
            market,
            [head, *(leg for leg in legs if leg is not head)],
            [],
            query_terms,
            set(withheld_by_market.get(market.id) or ()),
            named_entities,
        )
        if named is head:
            out[market.id] = {
                "outcome_id": head.id,
                "entity_id": search_matched_outcome.entity_of_option(
                    market, (lead.get("name"), getattr(head, "name", None)), named_entities
                ),
            }
    return out


#: How many team cards `/search` shows (#8756's cap, the default of `_team_card_keyed`).
_SEARCH_TEAM_CARDS = 5


def _school_sport_card_fields(row) -> dict:
    """What differs between a school's cards: the row's own id, page, mark and record.

    The same reads `_team_card_keyed` makes for those keys. Everything else on the card
    (the name as shown, the private evidence) is the leading card's (#14073).
    """
    return {
        "id": row.id,
        "slug": row.slug,
        "abbreviation": row.abbreviation,
        "logo": row.logo_url_small,
        "record": row.current_record,
        "sport_key": _normalize_team_sport_key(row.sport_key),
    }


def _search_seen_marks(seen: tuple[set, dict, list]) -> tuple[set, dict, int]:
    """What `_admit_search_future` has recorded so far, to go back to."""
    keys, by_question, boards = seen
    return set(keys), {key: set(held) for key, held in by_question.items()}, len(boards)


def _search_seen_restore(seen: tuple[set, dict, list], marks: tuple[set, dict, int]) -> None:
    """Put the three records back as they were at ``marks``, in place: the route holds them."""
    keys, by_question, boards = seen
    keys.clear()
    keys.update(marks[0])
    by_question.clear()
    by_question.update({key: set(held) for key, held in marks[1].items()})
    del boards[marks[2] :]


def _salience_facts(
    market,
    expanded,
    *,
    matched: dict[int, str],
    sources: dict,
) -> salience.Row:
    """One market row as the page order reads it: plain values, read while the row is live.

    Every row is passed as priced. The page has already withdrawn a card with no answer
    to show (#6327, and `admit` / `settle` for the rows the ties add), and the dropdown
    keeps such a row as an honest title (#3412), so neither has a tail left to sink.
    """
    return salience.Row(
        title=futures_reader_name(market) or market.name or "",
        entity_match=matched.get(market.id),
        name_match=_query_name_match(market, expanded),
        market_tier=market.market_tier,
        volume=_market_volume(market),
        sources=len(sources.get(_search_question_identity(market)[0], ())) or 1,
        when=market.resolution_date or market.expiration_time,
        ticker=market.external_id or "",
        category=market.llm_sport_category or market.category or "",
    )


def _title_tied_entities(market) -> frozenset[int]:
    """The registry's things tied to this market's title (#13903), or none."""
    links = (getattr(market, "market_metadata", None) or {}).get(ENTITY_LINKS_METADATA_KEY)
    title = links.get("title") if isinstance(links, dict) else None
    if not isinstance(title, (list, tuple)):
        return frozenset()
    return frozenset(e for e in title if isinstance(e, int) and not isinstance(e, bool))


async def _salience_title_ties(db: AsyncSession, q: str, markets, deadline: float) -> dict[int, str]:
    """For rows the page ALREADY HOLDS: which of them the registry ties, in the title, to what ``q`` names.

    The tie read (`fill_page`) only looks for markets the page lacks, so a board the words
    found through its options came to the order with no record that its title is tied to
    the thing typed. A registry name that is the tail of a longer word of that title then
    read as a false friend, and a board that only lists the thing passed it (#14073).

    One small read of the registry's names (`named_entities`: no market row, its own bound,
    its own savepoint), and only when it can change something: a held row has a title tie
    and its title does not already hold every word typed. Named: the row is recorded as a
    title match. Not named: nothing is recorded, and the letters decide as before. Out of
    time, cut off or failed: the row is recorded as unread, which neither sinks nor lifts it.
    """
    asking = {}
    for m in markets:
        tied = _title_tied_entities(m)
        if tied and not salience.names_by_letters(q, futures_reader_name(m) or m.name or ""):
            asking[m.id] = tied
    if not asking:
        return {}
    unread = dict.fromkeys(asking, salience.UNREAD_TITLE_TIE)
    if time.monotonic() >= deadline:
        return unread
    found = await named_entities(db, q, frozenset().union(*asking.values()))
    # Never the search text.
    logger.info(
        "search title ties state=%s elapsed_ms=%s asked=%d named=%d",
        found.state, found.elapsed_ms, len(asking), len(found.entities),
    )
    if found.state in (STATE_BUDGET, STATE_FAILED):
        return unread
    named = {entity.entity_id for entity in found.entities}
    return {mid: TITLE_ENTITY_MATCH for mid, tied in asking.items() if tied & named}


def _salience_order(
    q: str,
    markets: list,
    expanded,
    *,
    matched: dict[int, str] | None = None,
    window=(),
    floor: int = 0,
) -> list:
    """``markets`` in the one order of `search_salience_rerank` (#14073): the same rows, reordered.

    ``window`` is every row the search read, other venues' copies of a market included:
    how many venues list a market is part of its weight, and the page keeps one row of them.
    A failure here leaves the page in the order it had, and is logged without the search text.
    """
    try:
        sources: dict = {}
        for m in (*window, *markets):
            sources.setdefault(_search_question_identity(m)[0], set()).add(getattr(m, "source", None))
        return salience.rerank(
            q,
            markets,
            lambda m: _salience_facts(m, expanded, matched=matched or {}, sources=sources),
            now=datetime.now(timezone.utc),
            floor=floor,
        )
    except Exception as exc:  # noqa: BLE001 - the order is an improvement, never a way to lose the page
        logger.error("search salience order failed (%s); the page keeps its order", type(exc).__name__)
        return markets


async def _fill_search_page_by_entity(
    db: AsyncSession,
    q: str,
    terms: list[str],
    page: list,
    *,
    rows_by_id,
    seen: tuple[set, dict, list],
    served_event_ids: set,
    withheld_by_market: dict[int, set[int]],
    withheld_shed: list,
    deadline: float,
    matched: dict[int, str] | None = None,
) -> list:
    """The finished page, then markets about the thing that was named, in its free slots (#14073).

    ``matched`` is filled with how each added row was found (`EntityHit.provenance`), for
    the one order the caller then gives the whole page (`search_salience_rerank`). It is
    filled for the rows the page ALREADY HELD too (`_salience_title_ties`), and first, so
    that a page out of time still says which of its rows it could not ask about.

    Two reads, the tied markets first: `fill_page` asks the registry for the name, and
    `_topic_word_hits` reads by words for a name it does not hold, when the search also
    says a competition by its nickname. Both only add, after everything the page has.

    CALLED LAST, after every step that ranks, folds, withdraws or hoists, so nothing on the page
    moves because of a row added here. Added sooner, a ladder would fold away a date already shown
    (#14658), a tier-1 row would be hoisted over the page (#9587), and any row that is no name
    match would switch the absent-headline lane off. What those steps refuse is asked of each new
    row here instead, before it takes a slot. A market the words found is never added again:
    ``seen`` holds its key, on the page or withdrawn from it.

    A SLOT THE PAGE TAKES BACK GOES TO THE NEXT ROW. Prices and container parents can only be
    read for rows already seated (`settle`), and a row they send away used to leave its slot
    empty: nine rows, two candidates, the first with every price withheld, and the page stayed
    at nine with an eligible row unread. Each lookup now offers its next row for the slot,
    and the read by words still runs when the tied rows were all sent away. Every row that
    ranks after the one sent away is asked again: with two slots free, the counterpart of a
    reviewed pair was turned down while its first market was still seated, and stayed turned
    down after that market was sent away. All inside ``deadline``: out of time, nobody is
    admitted.

    A read that is cut off leaves today's page, so it is logged and not reported as ``degraded``.
    """
    if matched is not None:
        matched.update(await _salience_title_ties(db, q, page, deadline))
    if time.monotonic() > deadline:
        return page
    shown = list(page)
    folded = _search_ladder_member_folded_ids(page)
    added: list = []
    marks = [_search_seen_marks(seen)]

    def admit(m) -> bool:
        pair = get_registered_futures_pair(m.id)
        peer = pair.peer_for(m.id).market_id if pair else None
        if (
            time.monotonic() > deadline
            or _answers_a_served_game_card(m, served_event_ids)  # #8734
            or _futures_card_has_no_answer(m)  # #6327
            # #14658: a ladder and one of its dates are never both listed.
            or _search_ladder_member_folded_ids([*shown, m]) != folded
            # 514: A. The page swaps a reviewed pair for its first market, in place.
            or any(row.id == peer for row in shown)
            or not _admit_search_future(m, *seen)
        ):
            return False
        shown.append(m)
        return True

    late_checked: set[int] = set()
    parents: set[int] = set()

    async def settle(so_far: list, offered: list) -> list:
        """What the page can only say of rows it has seated: prices, parents, one question.

        Keeps the rows before the first one it sends away, and takes back what was
        recorded for that row and for every row after it. That row must leave no trace:
        the keys it recorded when it was admitted would turn its replacement away
        (another venue's copy of the same question, its counterpart in a reviewed
        pair). The rows after it were admitted beside it and are asked again without
        it (`offer_rows`). A row offered a second time is not read a second time.
        """
        unread = [m for m in offered if m.id not in late_checked]
        if unread:
            withheld_by_market.update(
                await _batch_search_withheld_prices(db, unread, withheld_shed)
            )
            for m in unread:
                if m.id not in withheld_by_market:
                    withheld_by_market[m.id] = await _search_withheld_price_ids(
                        db, m, withheld_shed
                    )
            parents.update(await _search_container_parent_ids(db, unread, deadline))  # #8375
            late_checked.update(m.id for m in unread)
        refused = {m.id for m in offered if m.id in parents}
        refused |= _search_same_question_folded_ids(  # #8851
            [*so_far, *offered], withheld_by_market
        )
        cut = next(
            (
                at
                for at, m in enumerate(offered)
                if m.id in refused
                or _futures_card_has_no_answer(m, withheld_by_market[m.id])  # #8661
            ),
            len(offered),
        )
        kept = offered[:cut]
        if cut != len(offered):
            _search_seen_restore(seen, marks[0])
            del shown[len(page) + len(added) :]
            for m in kept:
                _admit_search_future(m, *seen)
                shown.append(m)
        added.extend(kept)
        marks[0] = _search_seen_marks(seen)
        return kept

    filled, found = await fill_page(
        db,
        q,
        page,
        page=_SEARCH_FUTURES_PAGE,
        rows_by_id=rows_by_id,
        admit=admit,
        settle=settle,
    )
    words = "full"
    hits_by_words: list = []
    if len(filled) < _SEARCH_FUTURES_PAGE and time.monotonic() < deadline:
        hits_by_words, words = await _topic_word_hits(db, terms, deadline)
        filled = await fill_page_by_words(
            db,
            q,
            filled,
            hits_by_words,
            page=_SEARCH_FUTURES_PAGE,
            rows_by_id=rows_by_id,
            admit=admit,
            settle=settle,
        )
    new = filled[len(page) :]
    if matched is not None:
        how = {hit.market_id: hit.provenance for hit in (*hits_by_words, *found.hits)}
        matched.update({m.id: how[m.id] for m in new if m.id in how})
    # Never the search text.
    logger.info(
        "search entity rows state=%s elapsed_ms=%s words=%s added=%d",
        found.state,
        found.elapsed_ms,
        words,
        len(new),
    )
    return [*page, *new]


#: True while Search is answering a corrected search for a page that came out empty
#: (#14073, #1206). That answer is never corrected a second time.
_search_typo_retry: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "search_typo_retry", default=False
)
#: Where the corrected search reports how its own answer came out, for the search that
#: asked it (#14073): a dictionary the retry sets, and `search_events` fills as it
#: publishes. Empty when the answer came out of the cache, which says nothing of it.
_search_typo_retry_health: contextvars.ContextVar[dict | None] = contextvars.ContextVar(
    "search_typo_retry_health", default=None
)
#: A page that took longer than this to come out empty is not asked a second time.
_TYPO_RETRY_WITHIN_S = 3.0
#: The four futures arms whose state decides how long an answer is kept, as the
#: publication block names them.
_TYPO_HEALTH_ARMS = (
    "futures_outcome_arm",
    "futures_split_arm",
    "futures_sunk_slot_arm",
    "super_bowl_arm",
)


def _typo_page_health(
    health: dict,
    *,
    degraded: list,
    arms: dict[str, str],
) -> tuple[list, dict[str, str]]:
    """What the publication block reads for a page the typo retry had a hand in. Pure.

    The typed words found nothing and lost nothing, so by their own lookup the page is
    complete. The page the reader is given is the SECOND answer's, or an empty one that
    the second answer failed to fill, so it is the second answer's health that says
    whether the page is kept, for how long, and whether it may stand as the last
    complete copy. The worse of the two lookups is taken, stage by stage:

    * a stage the second answer shed is a stage this page shed (never cached);
    * an arm of the second answer that did not merge did not merge here (the short life,
      and the last complete copy is left alone);
    * a second answer whose health is not known (it failed, it was read from the cache,
      or the names could not be looked up) is kept as an answer whose outcome arm was
      shed: the short life, and the last complete copy is left alone.

    One thing a second answer can say besides (``last_complete``): the page it handed
    back is the corrected search's own last complete copy, read whole from its cache or
    served in its own restart window. That changes none of the above. It is read by the
    publication block, which then does not put these words' own, never newer, copy in
    its place, and keeps the page as these words' copy for as long as the corrected
    search keeps its own.
    """
    merged = [*degraded, *(stage for stage in health.get("degraded") or () if stage not in degraded)]
    out = dict(arms)
    for arm in _TYPO_HEALTH_ARMS:
        reported = health.get(arm)
        if out[arm] not in THIN_FUTURES_OUTCOME_ARM_STATES and reported in THIN_FUTURES_OUTCOME_ARM_STATES:
            out[arm] = reported
    if health.get("unverified") and out["futures_outcome_arm"] not in THIN_FUTURES_OUTCOME_ARM_STATES:
        out["futures_outcome_arm"] = "shed"
    return merged, out


class _TypoWord(NamedTuple):
    """What the reads of one typed word came back with (#16893)."""

    #: The names that hold a word like it, from every name read that answered.
    names: list[str]
    #: An open market's title holds the word as typed. None: that read gave no answer.
    in_title: bool | None
    #: Every read that was asked answered.
    whole: bool


async def _search_typo_read(
    db: AsyncSession, part: str, statement: str, values: dict, deadline: float | None
) -> list | None:
    """The rows of one bounded read of the typo look-up, or None.

    One statement in a savepoint that is always rolled back: the read changes nothing,
    and rolling back takes the read's own settings (pg_trgm's floor, the plan mode) with
    it. ``None`` when the read was shed, cut off or failed, said in the log under the
    read's own name (``part``) and never with the search text. A failure costs only
    itself: the reads beside it are separate statements.
    """
    left_ms = (
        _SEARCH_DEADLINE_MS if deadline is None else int((deadline - time.monotonic()) * 1000)
    )
    if left_ms < _SEARCH_MIN_STAGE_TIMEOUT_MS:
        _log_search_partial_part(part=part, reason="shed", elapsed_ms=0)
        return None
    bound_ms = min(left_ms, search_typo_fallback.LOOKUP_BOUND_MS)
    await _apply_search_statement_timeout(db, deadline, bound_ms=bound_ms)
    savepoint = await db.begin_nested()
    started = time.perf_counter()
    rows: list | None = None
    failure = None
    try:
        for setting in search_typo_fallback.READ_SETTINGS_SQL:
            await db.execute(text(setting))
        rows = (await db.execute(text(statement), values)).all()
    except Exception as exc:  # noqa: BLE001 - the other reads stand; said in the log
        failure = exc
    # Rolled back first, the timeout put back second: the savepoint was opened under the
    # read's own bound, and rolling back to it would bring that bound back.
    await savepoint.rollback()
    await _apply_search_statement_timeout(db, deadline)
    if rows is None:
        _log_search_partial_part(
            part=part,
            reason="budget_exceeded" if _is_query_timeout(failure) else "error",
            elapsed_ms=round((time.perf_counter() - started) * 1000),
        )
    return rows


async def _search_typo_names(
    db: AsyncSession, word: str, deadline: float | None, skipped: set[str] | None = None
) -> _TypoWord | None:
    """What is known of one typed word: the names near it, and whether a title holds it.

    Four reads, each bounded and each failing alone (`search_typo_fallback`): the titles
    of open markets; team names and the option names of open markets; the registry's
    names that begin with the word's first letter; the registry's names. The registry is
    not asked for a word the names read so far already hold whole, since a known word is
    never changed. ``skipped`` holds the reads that gave no answer
    earlier in this search: they are not asked again, so one read that cannot finish
    costs a search its bound once and not once a word. ``None`` when no read answered.
    """
    skipped = set() if skipped is None else skipped
    asked = answered = 0

    async def _read(part: str, statement: str, values: dict) -> list | None:
        nonlocal asked, answered
        asked += 1
        if part in skipped:
            return None
        rows = await _search_typo_read(db, part, statement, values, deadline)
        if rows is None:
            skipped.add(part)
        else:
            answered += 1
        return rows

    near = {"word": word, "limit": search_typo_fallback.CANDIDATES}
    titled = await _read(
        search_typo_fallback.READ_TITLED,
        search_typo_fallback.TITLED_SQL,
        {"contains": search_typo_fallback.like_contains(word)},
    )
    names = [
        row.name
        for row in await _read(
            search_typo_fallback.READ_NAMES, search_typo_fallback.NAMES_SQL, near
        )
        or ()
        if row.name
    ]
    first, after = search_typo_fallback.letter_range(word)
    for part, statement, values in (
        (
            search_typo_fallback.READ_ALIAS_NAMES_BY_LETTER,
            search_typo_fallback.ALIAS_NAMES_BY_LETTER_SQL,
            {**near, "first": first, "after": after},
        ),
        (search_typo_fallback.READ_ALIAS_NAMES, search_typo_fallback.ALIAS_NAMES_SQL, near),
    ):
        if search_typo_fallback.holds_word(word, names):
            break
        names += [
            row.name
            for row in await _read(part, statement, values) or ()
            if row.name and row.name not in names
        ]
    if not answered:
        return None
    return _TypoWord(
        names=names,
        in_title=None if titled is None else bool(titled and titled[0].in_title),
        whole=answered == asked,
    )


async def _search_typo_correction(
    db: AsyncSession, q: str, deadline: float | None, *, health: dict | None = None
) -> str | None:
    """The search to answer in place of ``q`` on an empty page, or None.

    The rules are `search_typo_fallback`'s. This reads what they need: at most
    ``MAX_LOOKUPS`` words, four small reads each. A read that was shed, cut off or
    failed is not "no correction": it is said in ``health`` (``unverified``), so the
    empty page is not kept as if it were known to be the answer. It no longer ends the
    look-up either (#16893). The words the other reads know are still corrected, a
    misspelled nickname needs no read at all, and a word whose title read gave no answer
    is kept as typed, because it is not known to be in no title.
    """
    nicknames = tuple(TOPIC_WORDINGS)
    names_for: dict[str, list[str]] = {}
    kept: set[str] = set()
    skipped: set[str] = set()
    for word in search_typo_fallback.words_to_look_up(
        q, nicknames=nicknames, skip=_SEARCH_SCAFFOLDING
    ):
        read = await _search_typo_names(db, word, deadline, skipped)
        if (read is None or not read.whole) and health is not None:
            health["unverified"] = True
        if read is None:
            continue
        names_for[word] = read.names
        if read.in_title is not False:
            kept.add(word)
    return search_typo_fallback.corrected_search(
        q, nicknames=nicknames, names_for=names_for, in_a_title=kept
    )


async def _answer_corrected_search(
    corrected: str,
    typed: dict,
    *,
    request: Request,
    db: AsyncSession,
    current_user,
    per_page: int,
    days_back: int,
    include_upcoming: bool,
    deadline: float | None,
    health: dict | None = None,
) -> dict:
    """The corrected search's page under the typed search's name, or the typed page.

    Search is asked once more, for the corrected text, through the route itself: one
    definition of what a search answers. That second answer is not logged as a search
    (nobody typed it) and is never corrected again. An empty or failed second answer
    leaves the first one as it was.

    ``health`` is filled with how the second answer came out (`_typo_page_health` reads
    it): the stages it shed and the state of its futures arms, as it reported them, or
    ``unverified`` when it failed or reported nothing (an answer read from the cache).
    That holds whether or not its page is taken: an empty page from a second answer that
    lost a stage is not known to be empty.
    """
    reported: dict = {}
    retry = _search_typo_retry.set(True)
    quiet = _suppress_search_log.set(True)
    told = _search_typo_retry_health.set(reported)
    try:
        answer = await search_events(
            request=request,
            response=Response(),
            q=corrected,
            sport=None,
            tags=None,
            page=1,
            per_page=per_page,
            days_back=days_back,
            include_upcoming=include_upcoming,
            debug_timing=False,
            db=db,
            current_user=current_user,
        )
    except Exception as exc:  # noqa: BLE001 - the empty page stands; said in the log
        # Never the search text.
        logger.warning("search typo retry failed: %s", type(exc).__name__)
        await _recover_search_session(db, deadline=deadline)
        if health is not None:
            health["unverified"] = True
        return typed
    finally:
        _search_typo_retry_health.reset(told)
        _suppress_search_log.reset(quiet)
        _search_typo_retry.reset(retry)
    if health is not None:
        health.update(reported)
        if "degraded" not in reported:
            health["unverified"] = True
    shown = ("teams", "results", "futures", "futures_families", "event_concepts")
    if not isinstance(answer, dict) or not any(answer.get(key) for key in shown):
        if health is not None:
            # The page is not taken, so nothing of it stands in for a copy of these words.
            health.pop("last_complete", None)
            health.pop("last_complete_seconds_left", None)
        return typed
    # Collections are attached at this route's one exit, for the page as it is served.
    merged = {key: value for key, value in answer.items() if key != "collections"}
    merged["query"] = typed.get("query")
    merged["did_you_mean"] = corrected
    return merged


@router.get("/search")
@_with_search_parallel_cleanup
async def search_events(
    request: Request,
    response: Response,
    q: str = Query(..., min_length=2, description="Search query (team name, city, etc.)"),
    sport: Optional[str] = Query(None, description="Filter by sport key (e.g., basketball_nba)"),
    tags: Optional[str] = Query(None, description="Filter by taxonomy tags (JSON array, e.g., [\"sport:basketball\", \"importance:playoff\"])"),
    page: int = Query(1, ge=1, description="Page number"),
    per_page: int = Query(25, ge=1, le=100, description="Results per page"),
    days_back: int = Query(30, ge=1, le=365, description="How many days back to search"),
    include_upcoming: bool = Query(True, description="Include scheduled games"),
    debug_timing: bool = Query(False, description="Return per-stage timings in ms"),
    db: AsyncSession = Depends(get_db),
    current_user: Optional[User] = Depends(get_optional_user),
):
    """
    Search for events by team name, city, or other keywords.

    Returns paginated results grouped by sport/league for disambiguation
    when multiple teams share the same name (e.g., "Celtics" in NBA vs other leagues).

    Results are ordered:
    1. Live games (currently in progress)
    2. Upcoming scheduled games (soonest first)
    3. Completed games (most recent first)
    """
    # ---- LAT-P090/#2211: the response cache. Read BEFORE any work. ----
    #
    # THE SHIP. This endpoint carries a 20,000 ms deadline and had no response
    # cache at all, while `/typeahead` — the cheaper of the two — has had one
    # since #1866. The head of the real distribution is small and measured
    # (`masters winner` 102, `stanley cup` 101, `world series` 95,
    # `nba champion` 90 over 30 days), so most of the traffic on this endpoint
    # is a handful of questions asked over and over, each one re-assembled from
    # scratch every time.
    #
    # WHY A CACHE RATHER THAN AN INDEX, since the previous two cycles chased
    # indexes: `app/utils/search_cache.py` carries the LAT-P088 per-term table
    # in full. The short version is that a trigram index is a selectivity
    # instrument and the head is not selective — `%winner%` matches 42,336 of
    # 858,938 futures rows, so the bitmap is most of the table and the index
    # saves 2% (collapse 0.979). The common-word head cannot be fixed by any
    # string index; it can only be answered before it is asked.
    #
    # The read is guarded on `debug_timing` alone, and the write below adds
    # `degraded` — see each site for why the two conditions are not the same.
    _number_intent = number_search_intent(q)
    _explicit_search = None if _number_intent is not None else explicit_search(q)
    _next_games = _explicit_search.next_games if _explicit_search else None
    _search_cache_key = search_response_cache_key(
        q=q,
        sport=sport,
        tags=tags,
        page=page,
        per_page=per_page,
        days_back=days_back,
        include_upcoming=include_upcoming,
    )
    if _number_intent is not None:
        _search_cache_key += ":number-v1"
    elif _explicit_search:
        _search_cache_key += ":explicit-v1"
    _search_cache_readable = (
        not debug_timing
        and not _force_search_cache_rebuild.get()
        and search_response_cache_enabled()
    )
    if _search_cache_readable:
        _hit = None
        try:
            from app.tasks.redis_state import get_redis_client as _get_rc

            _cached = _get_rc().get(_search_cache_key)
            _hit = json.loads(_cached) if _cached else None
        except Exception:  # noqa: BLE001
            # Redis down, or a corrupt entry: fall through and rebuild. Both
            # are the pre-LAT-P090 behaviour and both must stay — a cache is an
            # accelerator, never a dependency.
            _hit = None
        if _hit is not None:
            # #14073: asked as a typo's second answer, a page read from the cache says
            # one thing of itself: whether it is these words' last complete copy.
            _told_from_cache = _search_typo_retry_health.get()
            if _told_from_cache is not None and isinstance(_hit, dict):
                _seconds_left = _last_complete_copy_seconds_left(_search_cache_key, _hit)
                if _seconds_left is not None:
                    _told_from_cache["last_complete"] = True
                    _told_from_cache["last_complete_seconds_left"] = _seconds_left
            if _number_intent is not None:
                _hit = _recheck_cached_number_search_cards(
                    _hit, now=datetime.now(timezone.utc)
                )
            # OUTSIDE the try above, on purpose, and it is the #2117 lesson
            # transplanted rather than re-derived. Inside it, an exception here
            # would skip the `return` and silently convert a cache HIT into a
            # full cold build — a counter defect traded for a latency one, on
            # the endpoint that can spend twenty seconds. `_record_search_query`
            # swallows its own errors; this ordering makes that structural
            # instead of a promise about a callee.
            _record_search_query(_hit, q=q, request=request, current_user=current_user)
            response.headers[SEARCH_CACHE_HEADER] = "hit"
            if _number_intent is None:
                # #13514: cached search bodies live up to 180s (or 600s head-warm),
                # so any live (or past-kickoff scheduled) game card is overlaid from
                # current DB state while keeping non-live cache hits at 0 DB reads.
                _hit, _live_refresh_status = await _refresh_live_search_results(db, _hit)
                response.headers[LIVE_SEARCH_REFRESH_HEADER] = _live_refresh_status
            # #9653: publication is live authority, so the hubs this page's games
            # belong to are read on every serve, never from the cached body.
            return await attach_search_collections(db, _hit)
    response.headers[SEARCH_CACHE_HEADER] = (
        "miss" if _search_cache_readable else "bypass"
    )

    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(days=days_back)

    # LAT-P002/#1494 (1e): arm the request budget before the first query.
    # `degraded` names any stage we could not complete — an empty list is a full
    # answer. This is deliberately explicit rather than silently returning fewer
    # results: "we could not measure" must never read as "there is nothing".
    _deadline = time.monotonic() + (_SEARCH_DEADLINE_MS / 1000.0)
    degraded: list[str] = []

    # LAT-P002/#1494: per-stage timings, the #1197 lever (same shape as
    # routes/teams.py). The 2026-08-07 baseline showed the two SLOWEST gold queries
    # returning the two SMALLEST payloads (`us recession 2026` 11.13s/736B,
    # `masters winner` 9.81s/1237B) while the largest payload answered in 4.37s — so
    # cost tracks scan, not results. Which SCAN was still an inference, because no
    # read-only rail on this system can capture a production query plan (#1494 r340).
    # This makes the next measurement decisive instead of another inference.
    _stage_ms: dict[str, int] = {}
    _parallel_stage_ms: dict[str, int] = {}
    _search_wall_t0 = time.monotonic()
    _t0 = time.perf_counter()

    def _mark(label: str) -> None:
        nonlocal _t0
        _stage_ms[label] = round((time.perf_counter() - _t0) * 1000)
        _t0 = time.perf_counter()

    await _apply_search_statement_timeout(db, _deadline)

    if _number_intent is not None:
        _number_resp = await _run_number_search(
            db=db,
            q=q,
            intent=_number_intent,
            deadline=_deadline,
            now=now,
            page=page,
            per_page=per_page,
            sport=sport,
            days_back=days_back,
            include_upcoming=include_upcoming,
            request=request,
            current_user=current_user,
            debug_timing=debug_timing,
            cache_key=_search_cache_key if _search_cache_readable else None,
        )
        if _number_resp is not None:
            return _number_resp

    # T2-3 (#5060) reached `/typeahead` and stopped there; #5688 is the same
    # defect on the page a reader actually lands on. The rule is the one that
    # route's own comment states and is repeated here verbatim because it is the
    # whole of the fix: **`_q_identity` identifies, `q` echoes.** A site that
    # decides WHICH rows exist or WHICH entity the reader means takes the
    # subject; a site that logs, caches, or echoes the query back takes what the
    # reader actually typed.
    #
    # WHY EVERY IDENTITY SITE AND NOT THE OBVIOUS ONE. The multi-word arms here
    # are ANDs over every term, so `lazio today` requires rows matching BOTH
    # "lazio" and "today". MEASURED on production 2026-09-12, the same minute:
    #
    #     q=lazio           results 7   teams 1   futures 10
    #     q=lazio today     results 0   teams 0   futures 0
    #     q=red sox         results 23  teams 2   futures 10
    #     q=red sox today   results 0   teams 0   futures 0
    #     q=lazio 2026      results 0   teams 0   futures 1
    #
    # EVERY arm empties, not just the events one — which is why substituting at
    # the pattern alone would leave the teams, futures, concept and match-class
    # arms dark and call the ship paid. That partial substitution is the
    # two-rules trap `/typeahead` names; the guard for this fix drives the ROUTE
    # and asserts each arm, because a unit test on `parse_intent` passes today
    # and the page is still empty.
    #
    # THIS IS HALF THE FIX. Identity substitution stops the page emptying; it
    # leaves the qualifier decorative, which is CERT-2735's defect wearing the
    # other arm's clothes. The half that makes the named day LEAD is the
    # `order_by` key built by `_intent_day_order_key` — see the comment at the
    # `query.order_by(...)` call below for why it is in the SQL and not a
    # partition over the page. `_intent` is resolved once, here, and used by
    # both halves.
    #
    # SCOPED TO THE TWO TIME KINDS (CERT-2756's required repair,
    # `5688-NON-TIME-QUESTION-KEEPS-ITS-ANSWER`). The first presentation
    # substituted the subject for all seven kinds, and the other five name a
    # MARKET rather than a time band: `patriots playoffs` is answered on
    # production by an actual playoff future, which this route finds because
    # "playoffs" is one of the terms it ANDs. Dropping the word to leave
    # "patriots" returns the broad team page — the reader who asked the more
    # precise question gets the vaguer answer, which is #5688's own defect
    # pointed the other way.
    #
    # `/typeahead` substitutes for every kind and is right to: it re-promotes
    # the answering row afterwards through `promote_answering_rows`, so the
    # qualifier's answer comes back at the top. This route has no such
    # composition step, so here the qualifier has to keep doing its own work.
    # Widening this set therefore requires the promotion half to land first —
    # that is #5060's shape, not a one-line change.
    _intent = parse_intent(q)
    _q_identity = (
        _intent.subject
        if _intent is not None and _intent.kind in _IDENTITY_SUBSTITUTED_KINDS
        else q
    )
    if _explicit_search:
        _q_identity = _explicit_search.subject
    # #9834: a club's short form identifies the club — `man utd` and `bvb` share
    # no word with any name a rail matches, so the page answered them with
    # nothing. An identity site, so it rewrites the subject and never `q`; the
    # same call sits at `/typeahead`'s `_q_identity` so the two cannot disagree.
    _q_identity = expand_club_short_forms(_q_identity)
    # #11617: a person's reviewed initials (`sga`) identify the person the same
    # way. Read from `q` itself, so initials beside another word stay as typed.
    _person_alias = resolve_reviewed_person_alias(q, sport_key=sport)
    if _person_alias is not None:
        _q_identity = _person_alias.canonical_name

    # `search_pattern = f"%{q}%"` STOOD HERE AND WAS DEAD — assigned on this line
    # and read nowhere in the backend (one occurrence in the tree). It is deleted
    # rather than migrated, and the deletion is a finding of #5688's own mutation
    # sweep: reverting it to the raw `q` was the ONE mutant the new guard did not
    # kill, because nothing downstream could observe it. Left in place it is a
    # trap — the next reader taking inventory of this route's identity sites
    # counts it as one, and "fixes" it believing they changed what a reader sees.
    # It almost certainly died in the trigram/FTS rework that replaced the
    # whole-query ILIKE with the per-term arms below.
    terms = _strip_search_scaffolding(_q_identity.strip().split())  # #993 Slice C
    terms = _strip_search_scaffolding(_clean_search_terms(terms))
    expanded = _apply_search_synonyms(expand_search_terms(terms))  # #993 Slice C

    # Collect sport alias keys from any term (not just full query), and remember
    # WHICH terms were league tokens — LAT-P002/#1494 needs the split to stop a
    # league token from widening the event predicate (see below).
    #
    # #4126: `_resolve_sport_aliases` also resolves multi-token TOURNAMENT names
    # ("us open"), and hands back the terms it consumed. `non_league_expanded`
    # MUST be built from that set rather than from `_SPORT_SEARCH_ALIASES`
    # membership — a phrase is invisible to a per-token test, and leaving `us`
    # and `open` in the remaining terms would AND them against team names and
    # return the same zero rows the bug already returns.
    _broadcast_slot, _slot_consumed_terms = _resolve_broadcast_slot(expanded)
    _unslotted_expanded = [
        (t, e) for t, e in expanded if t.lower() not in _slot_consumed_terms
    ]
    sport_alias_keys, _alias_consumed_terms = _resolve_sport_aliases(
        _unslotted_expanded
    )
    # Every reader of this list is an event arm, so it never carries a
    # person-name award expansion (`_event_arm_expanded`).
    non_league_expanded = _event_arm_expanded([
        (t, e) for t, e in _unslotted_expanded
        if t.lower() not in _alias_consumed_terms
    ])

    # LAT-P033/#1732: the `fts_q = " ".join(exp if exp else term …)` string that
    # used to live here is DELETED, not deprecated. Its only consumer was the
    # futures ORDER BY, which now builds `_expanded_tsquery(expanded)` at the use
    # site; leaving the string behind would leave the `if`-instead-of-`or` bug
    # sitting in the file for the next reader to reach for. The /typeahead path
    # keeps its own `ta_fts_q` (:3168) — same shape, but it feeds `_fts_filter`,
    # a WHERE predicate, so changing it would move RECALL and not ranking. That
    # is a separate change with a separate risk profile; see the report.

    # --- Event filter: trigram-servable ILIKE only ---
    # LAT-P002/#1494 (1c): the event WHERE used to OR an FTS arm
    # (`to_tsvector(col) @@ websearch_to_tsquery(q)`) with the ILIKE arm. NO
    # migration creates a tsvector or expression index — the only indexes on these
    # columns are `gin_trgm_ops` trigram GINs (a7b8c9d0e1f2_add_pg_trgm,
    # add_search_indexes), which an FTS `@@` predicate cannot use. A single
    # unindexable arm inside the top-level OR forces a seq scan of `events` for the
    # WHOLE predicate, which is the dominant cost behind the ~20s median.
    #
    # This is the SAME fix already proven in this file for futures (see the
    # `#993 index-usage` note further down): dropping the FTS arm let the planner
    # bitmap-scan the trigram index, 252->90ms with IDENTICAL recall on the frozen
    # benchmark. `ts_rank_cd` still orders results in the ORDER BY, computed only
    # over the rows the trigram WHERE returns.
    #
    # Recall delta is confined to stem-only matches: ILIKE substring is otherwise a
    # SUPERSET of the FTS arm here (the multi-term ILIKE requires every term but
    # allows them to land in different columns, where FTS required them all in one).
    # The frozen gold set is the guard.
    # `oscars` must not reach the fighters named Oscar (`_event_arm_expanded`).
    event_expanded = _event_arm_expanded(expanded)
    if len(terms) > 1:
        team_filter = and_(*[_event_name_match(t, e) for t, e in event_expanded])
    else:
        term, expansion = event_expanded[0]
        team_filter = _event_name_match(term, expansion)

    # LAT-P002/#1494 (1b): a league token must NOT widen the event predicate.
    # The old code OR'd `Sport.key.in_(sport_alias_keys)` in bare, so "nba champion"
    # matched EVERY basketball_nba event in the window — the term "champion" was not
    # required at all. Corpus case `nba-champion-league-or-all-refused`, refusal code
    # LEAGUE_TERM_BROADENS_EVENT_SCOPE
    # (backend/tests/evals/fixtures/search_latency_budget_contract.json).
    #
    # The league arm now has to carry the remaining terms with it:
    #   "nba champion" -> NBA events whose team names match "champion" (correctly ~0;
    #                     the real answer is the futures market, which still surfaces)
    #   "nba lakers"   -> Lakers games, not every NBA game
    #   "nba"          -> the bare league arm is kept, since a league-only query IS
    #                     asking for the league (corpus case `league_only_explicit`).
    _event_recall_arms = [team_filter]

    # #9333: `wild card` names the round's games, which no event text does —
    # see `_POSTSEASON_ROUND_ALIASES`. A separate UNION arm, so it only ADDS
    # cards; the words left beside it (`yankees wild card`) narrow it, and league
    # words (`mlb wild card`) are already consumed.
    # #9578: `playoffs` / `mlb playoffs` name every round in progress.
    _postseason_rounds, _round_consumed_terms = _resolve_postseason_games(terms)
    if _postseason_rounds:
        _event_recall_arms.append(
            and_(
                or_(*[_postseason_round_event_scope(r) for r in _postseason_rounds]),
                *[
                    _event_name_match(t, e)
                    for t, e in non_league_expanded
                    if t.lower() not in _round_consumed_terms
                ],
            )
        )

    # #4809 — the nickname's game-card arm. #4728 gave `pats` the team row and the
    # markets; this gives it the games. A separate UNION arm for the same reason
    # the league arm is one, and additive by construction: it can only ADD cards.
    #
    # Kept in a named local because the "did you mean" fallback below has to know
    # whether one fired — see the `_event_nickname_arms` clause on its trigger.
    _event_nickname_arms = _team_nickname_event_arms(terms)
    _event_recall_arms.extend(_event_nickname_arms)
    _event_club_phrase_arms = _club_phrase_event_arms(terms)
    _event_recall_arms.extend(_event_club_phrase_arms)

    if _broadcast_slot:
        # `mnf` is the league narrowed to Monday nights, so it takes the league
        # arm's place: `mnf nfl` must not also add every NFL game, and a team
        # word beside the slot (`eagles mnf`) is carried exactly as it is there.
        slot_scope = _broadcast_slot_scope(_broadcast_slot)
        if non_league_expanded:
            remaining = [_event_name_match(t, e) for t, e in non_league_expanded]
            slot_scope = and_(slot_scope, *remaining)
        _event_recall_arms.append(slot_scope)
        # The slot NAMES a league, so every "no rows" rescue below gated on
        # `not sport_alias_keys` stands down for it as for `nfl`: a quiet week
        # must not answer `mnf` with a fuzzy team correction.
        sport_alias_keys = list(
            dict.fromkeys([*(sport_alias_keys or ()), *_broadcast_slot[0]])
        )
    elif sport_alias_keys:
        league_scope = Sport.key.in_(sport_alias_keys)
        if non_league_expanded:
            remaining = [_event_name_match(t, e) for t, e in non_league_expanded]
            league_scope = and_(league_scope, *remaining)
        # LAT-P031/#1494: the league arm is a separate UNION arm, NOT `or_()`.
        # See `_event_candidate_filter` below for the measurement and the why.
        _event_recall_arms.append(league_scope)

    # LAT-P002/#1494 (1a): collect the predicate ONCE so the count can be built from
    # it directly. The count used to be `select(count()).select_from(query.subquery())`
    # over the fully-ordered `select(Event)` — so every counted row paid for the
    # ts_rank_cd computation, the 9-arm event_tags JSONB CASE, the status CASE and two
    # commence_time CASE sort keys, plus a full entity projection it never read.
    # Contract: count_shape=predicate_identity_only, count_has_ordering=false,
    # count_has_entity_projection=false.
    #
    # LAT-P031: these are the SCOPE conditions — everything that is not recall. They
    # are pushed into each UNION arm as well as kept here (AND distributes over UNION),
    # exactly as `_futures_open_now` is. Unfiltered arms would hand the outer query
    # every out-of-window event they match.
    #
    # #2263 / CERT-439: the proven-duplicate predicate is a SCOPE condition, and it
    # lives in this list rather than at the four sites built from it BECAUSE that is
    # what the cert blocked on. This branch taught the league rail, the team rail and
    # the feed candidate pass to stop printing a row the registry has proved is a
    # second copy of another game — and left search reading it. The product then
    # answered "one game" or "two games" depending on how you navigated to it, off
    # the same global identity finding. One list, four consumers: the two UNION
    # recall arms below, the outer entity query, the identity-only count, and the
    # substring-existence guard that decides whether "did you mean" may fire. The
    # fuzzy fallback builds its own condition list and carries the clause there.
    #
    # It is scope and not recall: it can only ever REMOVE a row that the recall arms
    # already reached, and it is null-safe by construction (see
    # `app/utils/proven_duplicates.py` — a bare NOT LIKE would drop every untagged
    # row, which is nearly all of them).
    # #4794: and the same reasoning one step further — a row that can render
    # NOTHING is not a search result either. `not_a_proven_duplicate` declines to
    # print a row the registry proved is a second copy; `not_a_blank_card`
    # declines to print a row that is empty, whoever else it may duplicate. Both
    # are scope, both only ever REMOVE a row the recall arms already reached, and
    # neither needs to know what the other decided.
    #
    # Specimen: `/search?q=Galatasaray` returned 16 game cards of which 10 were
    # two team names and "No result reported" — no date, no score, no percentage.
    # The markets those rows hold keep surfacing in this same response's
    # `futures` list, which is why dropping the card loses nothing.
    #
    # It goes in THIS list and not at the four sites built from it for the reason
    # #2263/CERT-439 put its sibling here: search reading a row the other rails
    # decline to print is how the product answers "one game" or "two games"
    # depending on how you navigated to it.
    event_scope_conditions = [
        Event.commence_time >= cutoff,
        not_a_proven_duplicate(),
        not_a_blank_card(now),
    ]

    # Filter by status based on include_upcoming
    if include_upcoming:
        event_scope_conditions.append(Event.status.in_(_SEARCH_STATUSES))
    else:
        event_scope_conditions.append(Event.status.in_(_SEARCH_STARTED_STATUSES))

    # Filter by sport if specified
    if sport:
        event_scope_conditions.append(Sport.key == sport)

    # Filter by taxonomy tags via GIN index
    if tags:
        import json as _json
        try:
            tag_list = _json.loads(tags)
            if isinstance(tag_list, list) and tag_list:
                from app.utils.jsonb_containment import jsonb_contains

                event_scope_conditions.append(
                    jsonb_contains(Event.event_tags, tag_list)
                )
        except (ValueError, TypeError):
            pass

    # LAT-P031/#1494: a league token's arm is UNIONed with the name arm, not OR'd.
    #
    # This is LAT-P006's futures fix arriving on the EVENT predicate, and it is the
    # same defect one table over: `or_(<trigram-servable ILIKE>, <Sport.key IN ...>)`
    # cannot be served by one index, so the planner abandons both and drives off
    # `ix_events_status_commence` instead — heap-scanning the entire 30-day window and
    # filtering row by row.
    #
    # MEASURED in production 2026-08-11 via `db-query` EXPLAIN (ANALYZE, BUFFERS), two
    # warm passes each. The tell is the block count: the OR form touches **6,416 shared
    # blocks for every league query regardless of the answer** — it scans 27,074 events
    # to return 0 for `golf` and to return 2,013 for `tennis`. The UNION form touches
    # blocks proportional to the answer, because each arm gets its own index
    # (`ix_events_home_trgm`/`ix_events_away_trgm` for the name arm,
    # `ix_events_sport_id` for the league arm):
    #
    #     query     OR (exec / blocks)      UNION (exec / blocks)
    #     golf       65.6-176.8ms / 6,416     6.8-11.7ms /    59
    #     nfl         79.5-95.7ms / 6,416     4.1-48.8ms /   584
    #     tennis      53.6-59.6ms / 6,416     9.7-10.2ms / 1,522
    #
    # End to end this is the `golf` bucket: `event_count` was **932ms of a 1,097ms**
    # request (`?debug_timing=1`, production, 2026-08-11 07:0x PT) for a query that
    # returns ZERO events.
    #
    # Recall is preserved BY CONSTRUCTION, not by argument: `A OR B` and `A UNION B`
    # select the same set. Verified anyway against production data before this was
    # written — 8/8 queries returned identical counts through both forms (`golf` 0,
    # `nba` 15, `nba lakers` 0, `nfl` 278, `soccer` 116, `nba champion` 0,
    # `mlb yankees` 17, `tennis` 2,013).
    #
    # UNION and not UNION ALL: `count(*)` here is over the arms directly, so an event
    # matching BOTH arms must not be counted twice. A third form — `id IN (arm UNION
    # ALL arm)` — was measured too and is correct (IN dedups) but slower and noisier
    # than plain UNION on every query tried, so the file keeps ONE pattern, the one
    # `_futures_candidate_filter` already uses.
    #
    # The no-league-token path is deliberately untouched: with a single arm the
    # compiled SQL is exactly what it was before this change.
    if len(_event_recall_arms) > 1:
        _event_arm_selects = [
            select(Event.id)
            .join(Sport, Event.sport_id == Sport.id)
            .where(arm, *event_scope_conditions)
            for arm in _event_recall_arms
        ]
        _event_candidates = union(*_event_arm_selects).subquery()
        event_conditions = [
            Event.id.in_(select(_event_candidates.c.id)),
            *event_scope_conditions,
        ]
    else:
        event_conditions = [_event_recall_arms[0], *event_scope_conditions]

    # #8697: the teams read runs HERE, before the games ORDER BY is built,
    # because that ORDER BY now reads which sports the matched teams play
    # (`_event_teamless_sport_order_key`). It is the teams stage's own statement
    # (`_search_team_rows_q`), read once: the stage below reuses these rows
    # unless the resolved-team rescue hands it roster ids, which change its
    # statement. A SAVEPOINT for the stage's reason; a shed read disarms the
    # evidence (no rows) and marks `teams` degraded exactly once.
    # #9272: a curated nickname recalls its own row — see the helper. #9842: it
    # reads the words AS TYPED, because `terms` has dropped the `vs` of `stamps vs
    # riders`, and the word before a nickname is what says whether it is one.
    _team_nickname_rows = _team_nickname_team_arms(_q_identity.split())

    def _search_team_rows_q(roster_team_ids: list[int]):
        team_rank = _team_search_rank(_q_identity).label("team_rank")
        team_filter = _build_team_search_filter(_q_identity)
        if _team_nickname_rows:
            team_filter = or_(team_filter, *_team_nickname_rows)
        stmt = (
            # `alternate_names` is SELECTed for the scorer, not for the payload — the
            # same correction typeahead needed (spec §3). The recall arms had always
            # FILTERED on this column while never handing it to whatever ranked the
            # rows, so `Boston Red Sox` was only MC1 for `red sox` and lost the kind
            # tie to any market that mentioned the Red Sox. Withholding the evidence
            # a team would win on turns the floor into a ceiling.
            select(Team.id, Team.name, Team.slug, Team.abbreviation,
                   Team.logo_url_small, Team.current_record, Sport.key.label("sport_key"),
                   # #9229: the spelling fold's tie-break reads the board's age.
                   Team.standings_updated_at,
                   Team.alternate_names, team_rank)
            .join(Sport, Team.sport_id == Sport.id, isouter=True)
            .where(
                # #8523: a club the rescue resolved from a PLAYER's name joins by id
                # — its own name shares no word with `patrick mahomes`, so the name
                # filter alone would leave his team off the page it was found for.
                # Non-empty only when that filter resolved nothing (the rescue's own
                # gate), and absent otherwise: the SQL every other query compiles is
                # unchanged.
                or_(team_filter, Team.id.in_(roster_team_ids))
                if roster_team_ids
                else team_filter
            )
            # #8756: the marquee tiebreak BEFORE the name one. `ts_rank_cd` counts
            # how often the word appears across name + aliases, so `eagles` put
            # six college rows at 4.5 and Philadelphia Eagles at 3.0 among 19
            # other ties — and `Team.name` sorted "Philadelphia" to row 26 of a
            # 25-row window. It was never fetched, so nothing below could rank
            # it. Rank still leads; only equal-rank rows reorder.
            .order_by(
                *_team_nickname_team_order(_team_nickname_rows),
                team_rank.desc(), _team_marquee_order(), Team.name,
            )
            .limit(_SEARCH_TEAM_WINDOW)
        )
        if sport:
            stmt = stmt.where(Sport.key == sport)
        return stmt

    _early_team_rows: list | None = None
    if time.monotonic() <= _deadline:
        _evidence_savepoint = await db.begin_nested()
        try:
            _early_team_rows = (await db.execute(_search_team_rows_q([]))).all()
        except Exception as exc:  # noqa: BLE001
            await _evidence_savepoint.rollback()
            if not _is_query_timeout(exc):
                raise
            logger.warning(
                "search teams evidence timed out (query length %d)", len(q)
            )
            await _apply_search_statement_timeout(db, _deadline)
            _early_team_rows = []
            degraded.append("teams")
        else:
            await _evidence_savepoint.commit()
    _teamless_sport_key = _event_teamless_sport_order_key(
        _team_evidence_sport_categories(_early_team_rows, _SEARCH_TEAM_WINDOW)
    )
    # #9044: a club typed in words (`oregon state`) sinks games its words only
    # reach split across both sides (Ohio State vs Oregon Ducks).
    _split_terms_key = _split_terms_order_key(_early_team_rows, _q_identity, expanded)
    # #8738: the games list follows the TEAMS card's leader (see the key).
    _team_card_lead_sports = _team_card_lead_sport_keys(_early_team_rows, _q_identity)
    _team_card_lead_key = _team_card_lead_order_key(_team_card_lead_sports)
    _exact_marquee_key = _exact_marquee_team_order_key(
        _early_team_rows, _q_identity, _team_card_lead_sports,
    )
    # #9040: ...except among finished games, where the newest day leads first.
    _settled_day_key = _settled_day_order_key(_team_card_lead_sports)
    _mark("team_evidence")

    _set_team = None
    if _next_games:
        # Identity remains the existing owned-name resolver's job. A literal
        # set request narrows the fixture selector; it never guesses a club.
        _set_candidates = [
            card for _, card in _team_card_keyed(_early_team_rows, _q_identity, cap=None)
            if _query_names_team_card(card, _q_identity)
            and _is_marquee_team_sport_key(card["sport_key"])
        ]
        if len(_set_candidates) == 1:
            _set_team = _set_candidates[0]
        else:
            # No unique club means no fixture selector. Keep the subject's
            # ordinary search (including every matching team card) and echo
            # the original query; do not invent an empty "next N games" set.
            _next_games = None

    if _next_games:
        _set_scope = [
            Event.status == "scheduled",
            Event.commence_time > now,
            or_(Event.home_team_id == _set_team["id"], Event.away_team_id == _set_team["id"]),
        ]
        # Rescue queries also consume event_scope_conditions. They may not
        # fill an empty requested set with past games or a namesake's games.
        event_conditions.extend(_set_scope)
        event_scope_conditions.extend(_set_scope)

    _resolved_teams = []
    # Also search futures markets by name or outcome name.
    # #993 index-usage: recall is trigram-ILIKE only (name + outcome). The old
    # `to_tsvector(name) @@ tsquery` FTS predicate here was UNINDEXABLE by the
    # existing `ix_futures_markets_name_trgm` GIN, so its presence in the OR
    # forced a full seqscan (defeating the index). Dropping it lets the planner
    # bitmap-scan the trigram index: profiled 252→90ms (single-word) / 257→72ms
    # (lebron james), IDENTICAL recall on the frozen benchmark (ILIKE substring
    # covers the stemming FTS caught for these queries). Ranking is unaffected —
    # ts_rank_cd still orders in the ORDER BY (computed only for the few rows the
    # trigram WHERE returns). Zero new DDL.

    # #993 Slice-Speed: outcome recall via a NON-correlated IN-subquery (one
    # outcome scan) instead of a per-candidate correlated EXISTS/.any() — the
    # correlated form was the single biggest cost (~293ms of the 659ms query).
    # Set-identical to the old .any(), so recall is unchanged (person queries
    # that match an outcome name still resolve).
    def _outcome_id_match(term, exp):
        return _market_has_outcome(
            _build_expanded_ilike(FuturesOutcome.name, term, exp)
        )

    if len(terms) > 1:
        futures_name_conditions = _futures_multi_term_name_conditions(expanded)
        futures_name_ilike = and_(*futures_name_conditions)
        futures_outcome_match = _multi_term_outcome_match(expanded)
    else:
        term, exp = expanded[0]
        futures_name_ilike = _futures_name_match_term(term, exp)
        # LAT-P010/#1494 GAP 1: for a SINGLE sub-3-character term, the outcome arm
        # drops that term and keeps only its expansion (if any).
        #
        # This is LAT-P007's /typeahead fix, arriving on /search. INT-019's control
        # pass found /search slower than /typeahead on every short stem tested,
        # because LAT-P006 closed /search for named MULTI-WORD queries and this
        # single-short-term path was never touched.
        #
        # MEASURED in production 2026-08-08. A 2-char infix pattern is unservable
        # by a pg_trgm GIN, so it seq-scans `futures_outcomes` (3.2M rows / 3 GB):
        #     %re%           374,988 rows   6,830ms
        #     %la%           192,448 rows   4,917ms
        #     %los angeles%    7,726 rows     657ms   <- the expansion IS servable
        # End to end: `re` measured 20.4s wall on TWO passes (futures stage 7.5s of
        # a 8.4s request); `la` 1.9-3.1s (futures 1.4-2.4s).
        #
        # It is not a recall trade — verified by LOOKING, not assumed. For BOTH
        # `re` and `la`, **0 of the 10 visible futures come from the outcome arm**;
        # every one is a name match. The reason is structural: futures are ordered
        # by `ts_rank_cd` over the NAME vector, so a market matched only through an
        # outcome scores ~0 and sorts below every name match. With a 2-char term
        # there are always thousands of name matches, so the outcome arm cannot
        # reach the page. It costs seconds to contribute nothing.
        #
        # The EXPANSION is kept: `la` -> `los angeles` is meaningful, servable, and
        # cheap (4,917ms -> 657ms). Only the unindexable base term is dropped.
        #
        # Scoped to the SINGLE-term path on purpose. LAT-P006 pins that a short
        # term still FILTERS inside a multi-term AND (`us recession` must not admit
        # "Euro area growth"), and that guard must keep passing — so the multi-term
        # branch above is deliberately untouched.
        #
        # LAT-P013 kept that scoping and re-verified it with a control rather than
        # inheriting it: `ballon or` — an explicit 2-char token inside a multi-term
        # AND — measured 85ms against a 36ms control, because the ANDed arms let the
        # selective term drive. The multi-term path does NOT have this defect. What
        # it widened is the PREDICATE, from `len(term)` to pg_trgm's actual rule.
        #
        # LAT-P032 (#1732): READ THIS BEFORE WIDENING THE GATE BELOW. The predicate
        # is about COST — "can pg_trgm serve this pattern" — and it is NOT a
        # relevance test. A term can be perfectly servable and still make this arm
        # actively harmful, so passing the gate is not evidence the arm is earning
        # its place.
        #
        # Measured in production 2026-08-11 on `fed` (3 alnum chars, so it takes the
        # `else` branch and KEEPS the arm). Live top-20 vs the same query with the
        # arm removed, then the causing outcome looked up for each difference:
        # **7 of the 20 results — 35% of the page — were substring collisions inside
        # proper nouns**: Con*fed*eration, Julie *Fed*orchak, Russian *Fed*eration,
        # Vladimir *Fed*oseev (x2), *Fed*erico Capasso, *Fed*erico Coria. Somebody
        # typing `fed` wants the Federal Reserve and gets a chess tournament.
        #
        # It is not cheap either. db-query EXPLAIN ANALYZE/BUFFERS, two passes each:
        #
        #   variant              exec            shared blocks   page
        #   as shipped           96.5 / 55.5ms   10,755          20 results, 7 junk
        #   outcome arm removed  26.7 / 20.7ms    3,371          20 results, 0 junk
        #
        # The arm is 7,384 blocks — 69% of everything the query touches. Quote the
        # BLOCKS, not the ms: blocks were identical across passes while wall-clock
        # varied ~2x. Same shape as the `re`/`la` finding above, but worse — there
        # the arm contributed nothing, here it contributes wrong rows.
        #
        # DELIBERATELY NOT FIXED HERE. It is a recall-semantics change and this lane
        # ships those behind their own gate, never bolted onto a latency queue —
        # LAT-P002 was REVERTED for exactly that (shed the futures stage, returned
        # 200 with the primary result class missing, and it survived a full deploy
        # verification because it read as "no matches"). #1732 carries the numbers
        # and names the two naive fixes that must be resisted. Note in particular
        # that outcome-only matches already score ~0 on the name vector, so the real
        # defect may be that tier separation is not enforced at the page boundary —
        # a RANKING fix, not a recall one. Verify that before deleting anything.
        #
        # #5773 TRIED THE WORD TEST HERE AND MEASURED IT DOWN. Read this before
        # proposing it a third time.
        #
        # The case FOR it looked strong: `?q=yank` on production 2026-09-12 22:48Z
        # served three markets reached only through an outcome the four letters
        # are spelled inside — `Yankiel Rivera` (WBC Flyweight Title), `Priyanka
        # Gandhi Vadra` (Prime Minister of India), `Priyanka` (Love Is Blind).
        # That is `fed` -> `Federico` one column over, and it also refutes half of
        # the paragraph above: the tier split IS enforced (`_futures_name_tier` is
        # the first key of the one ORDER BY) and the junk reached a reader anyway,
        # because `yank` has exactly ONE tier-0 row and nineteen window slots
        # after it. Ranking cannot repair a page whose junk is all that is left to
        # rank. So a tier fix is NOT the answer either.
        #
        # But the arm fix is worse. Measured on production the same night, markets
        # whose outcomes the term reaches, before and after an AND-ed word test::
        #
        #     term      ILIKE markets    surviving a word test
        #     lebro            367                 0
        #     ohtan            987                 0
        #     yank             438                 0
        #     fed            1,379                38
        #     mahom             72                72   <- `Mahomes` STEMS to `mahom`
        #     lebron           364               364
        #     judge            391               391
        #
        # A reader four letters into "lebron" or "ohtani" would lose every market
        # about that player — 367 and 987 of them. Whole words are untouched and
        # `fed` gets its precision, but progressive typing is the common case on a
        # phone, and this arm is the only thing serving it for a PERSON. The event
        # rail can accept the same loss (LAT-P034) because the TEAMS registry
        # rescues it with #4126's prefix arm behind the individual-sport strip;
        # #5773 extended that rescue to game cards. There is NO equivalent
        # registry for an outcome, so here the loss is unrescued and total.
        #
        # The junk and the rescue are therefore the same mechanism, and separating
        # them needs to know which outcome names are entities the reader means —
        # the alias/identity layer again, not a predicate in this file. Left
        # deliberately unfixed, now with the numbers that say why.
        # `test_search_latency_contract.py::test_the_outcome_arm_is_deliberately_
        # not_word_tested` is the guard, and it was right.
        #
        # #5773, THE HALF THAT REGISTRY CAN PAY FOR (2026-09-25). There IS an
        # identity layer on the one page shape the junk came from: `yank` reaches
        # this line only after the teams registry resolved New York Yankees for
        # the empty event rail (`_resolved_teams`, above). When it has, the arm
        # serves the club's own word, the term as a whole word, and the expansion
        # (`_resolved_club_outcome_match`); every other query, `lebro` and `ohtan`
        # included, resolves no club and compiles exactly as before. Measured on
        # production 2026-09-25 04:5xZ, open markets the arm reaches, then dropped:
        #
        #     term   reached   dropped
        #     yank        22         6   Daddy Yankee x2, Yankiel Rivera, Priyanka x3
        #     dodg        28         1   Lucien Dodge (anime voice award)
        #     phil       362        60   Philippines, Phillips, Philippe ...
        #
        # `phil`'s sixty are real prefixes of other names, and that is the cost,
        # named: a reader mid-word on a name the registry reads as a club loses
        # them until the word is finished (`phillips` resolves no club). None of
        # them was on `phil`'s served ten that minute: its one outcome-only row,
        # "Colorado Governor winner?", is reached by `Phil Weiser`, a whole word.
        #
        # #9306: a ROUND word (`_TEAM_PREFIX_REFUSED_TOKENS`) is finished, so the
        # progressive-typing case above does not apply to it, and its substring
        # is somebody's surname: `alds` reached eight politics markets through
        # Byron Don(alds) and Jimmy Don(alds)on. Whole word + expansion only —
        # the same arm with no club words. Measured on production 2026-09-28:
        # `alds` served 2 ALDS markets then 8 of those; `alcs`/`nlds`/`nlcs`
        # collide with nothing today and are unchanged.
        if not _has_extractable_trigram(term):
            futures_outcome_match = (
                _outcome_id_match(exp, None) if exp else None
            )
        elif term.lower() in _TEAM_PREFIX_REFUSED_TOKENS:
            futures_outcome_match = _resolved_club_outcome_match(term, exp, [])
        # #9609: a finished CLUB word, read from the page's own teams read (which
        # runs on every page, not only the empty rail) — whole word + expansion,
        # the round-word arm. See `_is_finished_club_word`. Measured on production
        # 2026-09-29, open markets reached only mid-word, all collisions:
        #     rays 16 (Grayson)  mets 8 (Kimetsu, Emets)  suns 10 (Samsunspor)
        #     nets 39 (Hornets, Volynets)  rams 28 (Abrams)  kings 30 (Vikings)
        elif _is_finished_club_word(term, _early_team_rows):
            futures_outcome_match = _resolved_club_outcome_match(term, exp, [])
        else:
            futures_outcome_match = _outcome_id_match(term, exp)

    futures_name_match = futures_name_ilike

    # #993 L2-43: league-token recall. "nfl mvp" must find "MVP Winner?"
    # (ticker KXNFLMVP, NO "nfl" in the name). Shared helper — same recall in
    # /typeahead so the two paths agree (L2-45).
    league_ticker_match = _build_league_ticker_match(expanded)

    # LAT-P010: `futures_outcome_match` is None when a single sub-3-char term
    # dropped it (see above). Filter rather than append conditionally, so a future
    # arm that also becomes optional cannot silently add a `None` to the UNION.
    _futures_where_or = [
        arm for arm in (futures_name_match, futures_outcome_match, league_ticker_match)
        if arm is not None
    ]

    # LAT-P029 Item 1 (#1494): colloquial multi-word event names ("march madness")
    # reach the market the corpus names differently ("…College Basketball Champion").
    # Extra UNION arms, so recall can only increase and the no-alias path is
    # unchanged. See `_QUERY_PHRASE_ALIASES`.
    _futures_alias_arms = _alias_futures_arms(terms)
    _futures_where_or.extend(_futures_alias_arms)
    # #14073: for "super bowl ads" and "super bowl halftime", which of those rows is
    # the board of the whole question. A subset of the arms above, so recall and the
    # tier<=1 split are untouched; it only gets a tier of its own below.
    _futures_alias_lead_arms = _alias_lead_futures_arms(terms)

    # #14073: "who will win <event>", "<event> winner", "<event> champion". The boards
    # that say who wins the event, by any wording of it. Three wirings like the alias
    # arms: recall here, the tier<=1 split, and a tier of its own. [] for every other
    # search.
    _futures_winner_arms = _winner_question_futures_arms(expanded, q)
    _futures_where_or.extend(_futures_winner_arms)

    # #4728: the one-word sibling — colloquial team nicknames ("pats", "revs",
    # "niners", "bucs"), sport-scoped. Same UNION shape, same both-surfaces rule as
    # the phrase aliases above; see `_team_nickname_futures_arms`.
    #
    # LIKE THE ALIAS ARMS, THIS IS THREE WIRINGS AND NOT ONE, and the comment at
    # `_futures_tier_whens` says why in full: recall alone got `nba finals` from
    # "unreachable" to "on the page", "which sounds like the fix and is not". A
    # recall-only nickname lands in tier 2 with the outcome-only collisions and
    # never reaches the 20-row window at all. Measured here the same way: with
    # only this line, the real-Postgres gate returned an EMPTY futures list for
    # `pats` and `revs`. Recall, tier1 window, relevance tier — all three.
    _futures_nickname_arms = _team_nickname_futures_arms(terms)
    _futures_where_or.extend(_futures_nickname_arms)

    # #14459: markets whose reader display title (`futures_reader_name`) differs
    # from stored `FuturesMarket.name` (e.g. Kalshi `108326` displayed as
    # "Who will be inaugurated U.S. president in 2029?").
    _futures_reader_override_arms = _reader_name_override_futures_arms(expanded)
    # #11617: a market titled with the typed initials is a literal title match, so
    # it rides these arms' three wirings (recall, the tier<=1 split, tier 0).
    _futures_reader_override_arms += _person_alias_literal_futures_arms(
        q, _person_alias
    )
    _futures_reader_override_arms += _plain_total_title_futures_arms(q)  # #14642
    _futures_where_or.extend(_futures_reader_override_arms)

    # #14522: indexed topic arm (`llm_sport_category == 'weather'`) for bare
    # topic queries like `weather` so weather markets enter the UNION cleanly.
    _futures_topic_arms = _topic_category_futures_arms(expanded)
    _futures_where_or.extend(_futures_topic_arms)

    # #10024: a team-plus-competition query (`dodgers world series`) splits across
    # the market name and one outcome. NOT a `_futures_where_or` arm: it is read
    # only when the tier<=1 window comes back short (`_fetch_futures_window`), and
    # ranked tier 1.5 in `_futures_tier_whens`.
    _futures_split_arms = _split_futures_arms(expanded)

    # LAT-P006/#1494: the recall arms are combined with UNION, not OR.
    #
    # MEASURED in production 2026-08-08 (3.2M-row `futures_outcomes`, 3 GB), not
    # inferred. Each arm ALONE is fast — `us recession 2026` name arm 159ms,
    # outcome arm 123ms — but `or_()` of exactly those two arms TIMES OUT (>10s;
    # the live request measured 23.57s and returned zero futures for a market that
    # exists). UNION of the same arms: 437ms, same row. `nba champion`: >10s -> 701ms.
    #
    # WHY: ANDed `IN`-subqueries get transformed into hash semi-joins and ordered
    # by selectivity, so the cheap selective term drives. A top-level OR BLOCKS
    # that transformation — the subqueries degrade to subplans probed against a
    # sequential scan of `futures_markets`, and the worst subplan must materialise
    # first. For `us recession 2026` that worst subplan is `%us%`: a 2-character
    # infix pattern is unservable by a pg_trgm GIN (no complete trigram is
    # extractable), so it seq-scans 3 GB — 6,865ms for 64,200 rows, where the
    # 3-char control `%ing%` returns MORE rows (72,091) in 1,171ms. Pattern length,
    # not row count.
    #
    # This is 1c's lesson restated for subqueries: ONE arm that defeats the planner
    # inside a top-level OR poisons the whole predicate. 1c deleted the bad arm and
    # paid three cycles of unverified-recall risk. Here nothing needs deleting —
    # UNION and OR are SET-IDENTICAL, so recall and precision are preserved by
    # construction, not by argument. That is why this fix, and not the four
    # candidates LAT-P006 staged (each of which traded recall).
    #
    # The open/unresolved filters are pushed INTO each arm (AND distributes over
    # UNION) as well as kept on the outer query: unfiltered arms hand the outer
    # query every RESOLVED market they match, which cost `nba champion` 6,387ms
    # vs 701ms. The outer copy is deliberate redundancy — it keeps the predicate
    # correct if the pushed-down copy is ever removed.
    _futures_open_now = (
        # #10769: inline, so a generic plan can still use the open-only trigram partial.
        FuturesMarket.status == _FUTURES_OPEN_STATUS_SQL,
        or_(
            FuturesMarket.resolution_date.is_(None),
            FuturesMarket.resolution_date >= datetime.now(timezone.utc),
        ),
        # #4914: and the game itself is not already over. Same helper as
        # /typeahead's `_ta_open_now` — this file's own `_build_league_ticker_match`
        # comment records /search keeping a defect for three cycles after
        # /typeahead's twin was fixed, so the two surfaces take one predicate or
        # they drift again. AND distributes over the UNION exactly as the two
        # filters above it do.
        _futures_game_already_played(),
    )
    # #4437: the two CHEAP open-now filters alone, for the ordered slice below.
    _futures_cheap_open_now = _futures_open_now[:2]

    def _futures_candidates_in(arms, open_now=_futures_open_now):
        """The UNION-of-arms candidate filter, for any SUBSET of the arms.

        Extracted from a single inline expression by LAT-P111 so the same
        construction serves the full arm set and the tier-ordered subsets below.
        One builder, so a subset can never drift from the shape the full set
        uses — the `search_cache` key lesson (one key, one place) applied to the
        predicate.

        #4437: ``open_now`` is the full predicate everywhere except the ordered
        slice (:func:`_futures_slice_query`), which pushes only the cheap two.
        """
        _selects = [
            select(FuturesMarket.id).where(arm, *open_now) for arm in arms
        ]
        if len(_selects) > 1:
            return FuturesMarket.id.in_(select(union(*_selects).subquery().c.id))
        return FuturesMarket.id.in_(_selects[0])

    _futures_candidate_filter = _futures_candidates_in(_futures_where_or)

    # LAT-P111/#2261: the arms, split by the TIER they can reach. Used only to
    # order the work below — `_futures_where_or` above is untouched, so the
    # candidate set this route can see is exactly what it was.
    _futures_tier1_arms = (
        [arm for arm in (futures_name_match, league_ticker_match) if arm is not None]
        + list(_futures_alias_arms)
        + list(_futures_winner_arms)
        + list(_futures_nickname_arms)
        + list(_futures_reader_override_arms)
        + list(_futures_topic_arms)
    )

    # #993 Slice-Speed: rank by the NAME vector only. The old vector appended a
    # correlated string_agg(outcome names) computed for every candidate row
    # (~151ms); outcome text was weight C (minor), so ordering on the proven
    # name-matched traces is unchanged while dropping the per-row subquery.
    #
    # LAT-P033/#1732: ranked against `_expanded_tsquery(expanded)`, NOT the old
    # `fts_q` string. `fts_q` was `exp if exp else term` — an expansion REPLACED
    # its term instead of widening it, which zeroed the rank of 311 of the 316
    # `fed` name matches. See `_expanded_tsquery` for the measurement.
    _futures_name_vector = _weighted_search_vector(
        FuturesMarket.name, _SEARCH_FUTURES_MARKET_WEIGHT
    )
    futures_search_rank = _search_rank_tsquery(
        _futures_name_vector,
        _expanded_tsquery(expanded),
    )

    # #4572: a last-token prefix test, as an ORDER BY key below the rank above.
    #
    # 🔴 ORDERING ONLY. This tsquery never enters a WHERE clause, and that is the
    # whole reason it is allowed to exist here. `_futures_name_match_term`'s
    # LAT-P037 docstring refuses prefix matching "with numbers" — `fed:*` ->
    # `federico`, the 25 rows of minor-tour tennis LAT-P033/LAT-P034 closed — and
    # that refusal is about RECALL: a prefix arm in the predicate FETCHES rows
    # that are not answers. Nothing below fetches anything. The candidate set,
    # the tier CASE and every arm in `_futures_where_or` are byte-identical; this
    # can only reorder rows the query already returns. Recall cannot move, so the
    # LAT-P002 revert shape (`f98d8104`, the arm whose emptying reverted a ship)
    # is structurally out of reach.
    #
    # THE DEFECT (#4572), measured on production 2026-09-10. `q=yank`:
    #
    #     to_tsvector('New York Yankees')  -> 'yanke'   websearch_to_tsquery('yank') NO
    #     to_tsvector('Mayank Sharma')     -> 'mayank'  websearch_to_tsquery('yank') NO
    #
    # `yankees` stems to `yanke`, which is not the lexeme `yank`, so the word test
    # rejects the REAL answer too. Both rows therefore fall to tier 2 with
    # `ts_rank_cd` **0.0**, and the page is decided by `market_tier`, `volume` and
    # `updated_at` — none of which is about the query. A $15k ITF qualifier
    # matched on the middle of "Ma*yank*" took slot 0 and the Yankees' own game
    # took slot 3. This is exactly the pathology LAT-P111 and `_expanded_tsquery`
    # both document: when the relevance signal is structurally dead, whatever
    # sorts next decides the page.
    #
    # WHY A PREFIX IS THE RIGHT DISCRIMINATOR HERE, and not a general widening:
    # a prefix is a STRICTLY STRONGER claim than the substring recall that
    # admitted the row. Measured in the same production read:
    #
    #     to_tsvector('…New York Yankees…') @@ to_tsquery('yank:*')  ->  true
    #     to_tsvector('…Mayank Sharma…')    @@ to_tsquery('yank:*')  ->  false
    #
    # `yank:*` matches the lexeme `yanke` and does NOT match `mayank`, because
    # `mayank` does not START with `yank`. So this separates precisely the two
    # cases the issue is about — a real prefix on a marquee entity vs four
    # letters interior to an unrelated foreign first name — and it separates them
    # with a rule, not with a tiebreak that happened to fall the right way.
    #
    # A SEPARATE ORDER BY KEY, BELOW THE RANK — deliberately NOT summed into it,
    # and this differs from `_team_search_rank` (#4126) on purpose.
    #
    # There the prefix arm ADDS RECALL: it fetches teams that would otherwise not
    # appear at all, so those rows need ordering AMONG THEMSELVES and a summed
    # score is the only thing that gives it. Here the prefix fetches nothing. Its
    # entire job is to break a tie that is already dead, so it needs to be a
    # tiebreak and nothing more.
    #
    # Summing would also be strictly less safe. A prefix-only row would score
    # `0 + w*prefix`, and a genuine whole-lexeme match whose cover density is low
    # — a multi-term query whose terms land far apart in a long market name —
    # can rank BELOW that. The sum makes the inversion reachable and then relies
    # on a weight constant to stay out of trouble. Ranking second makes it
    # unreachable: `futures_search_rank` strictly dominates, so a whole-lexeme
    # match can never be displaced by a prefix, whatever either scores. There is
    # no weight to tune and no invariant to protect.
    #
    # Placement is load-bearing in both directions. BELOW the rank, for the
    # reason above. Below `_futures_name_tier` too, because LAT-P033 put the tier
    # ahead of the rank so name matches beat outcome-only collisions across the
    # LIMIT boundary — this only orders WITHIN a tier, which is exactly the place
    # where, today, nothing orders at all. And ABOVE `market_tier`/`volume`/
    # `updated_at`/`id`, because those four are what decided the page in the
    # defect and none of them is about the query.
    #
    # `_last_token_prefix_tsquery` returns None when there is no usable last
    # token (`re`), in which case NOTHING is appended and the compiled SQL is
    # byte-identical to before this change.
    # On the SUBJECT (#5688): the LAST token of `lazio today` is the scaffold
    # word, so the raw query aims this prefix arm at "today:*" — it orders the
    # futures page by a word the reader asked ABOUT nothing with.
    _futures_prefix_tsquery = _last_token_prefix_tsquery(_q_identity)
    _futures_prefix_order_keys = (
        []
        if _futures_prefix_tsquery is None
        else [_futures_name_vector.op("@@")(_futures_prefix_tsquery).desc()]
    )

    # LAT-P033/#1732: enforce the name-match tier IN SQL, ahead of the rank.
    #
    # `_rerank_search_futures` (:680) has always asserted "name-match beats
    # outcome-only-match" — but it runs at :2669, AFTER this `.limit(20)`. It can
    # only reorder the 20 rows SQL already chose, so when the page boundary cut
    # ACROSS the tiers the reranker had nothing left to fix: the name matches it
    # would have promoted were never fetched. Measured on `fed`, 7 of the 20 rows
    # handed to it were outcome-only collisions while 300+ name matches sat below
    # the cut.
    #
    # So the ordering that governs the LIMIT now carries the same signal the
    # reranker applies to its output — SQL and Python finally agree on what the
    # page means. Tier 1 keeps league-ticker recall ("nfl mvp" → "MVP Winner?",
    # ticker KXNFLMVP, no "nfl" in the name) ABOVE outcome-only rows; without it
    # those award markets would sink into tier 2 with the substring collisions.
    #
    # Recall is untouched — this reorders the candidate set, it does not filter
    # it. The arms in `_futures_where_or` are exactly as they were.
    # LAT-P036: an ALIAS hit is a name match too, so it belongs in the tier.
    #
    # LAT-P029 added the alias arms to recall only. That got `nba finals` from
    # "market 350 is unreachable" to "market 350 is on the page", which sounds
    # like the fix and is not: alias rows landed in tier 2 with the outcome-only
    # substring collisions, and `_expanded_tsquery` ranks them against the
    # LITERAL query (`'nba' && 'finals'`), which scores an aliased name **0**. So
    # the ordering fell through to `market_tier` — a market-QUALITY prior, not a
    # relevance signal — and the 194M-volume championship market sorted BELOW
    # five "Get-in ticket price of Pro Basketball Finals Game N" rows. Measured
    # in production SQL 2026-08-11: **position 11 of 20**, and **1st** with this.
    #
    # That is the same pathology `_expanded_tsquery` documents for `fed`: when
    # the relevance signal is structurally dead, whatever sorts next decides the
    # page, and `market_tier` is not about the query at all.
    #
    # Tier **1**, not 0, and the distinction is deliberate: tier 0 means the
    # market's name matches what the user literally typed. An alias matches the
    # canonical phrasing we substituted on their behalf — the same kind of
    # inference the league-ticker arm makes, so it earns the same tier. A literal
    # name match still outranks it.
    #
    # `_alias_futures_arms` returns [] for the overwhelming majority of queries,
    # so this appends nothing and the compiled SQL is byte-identical on the
    # no-alias path — the same no-cost property the recall arms already have.
    _futures_tier_whens = [(futures_name_match, 0)]
    if _futures_topic_arms:
        _futures_tier_whens.insert(0, (or_(*_futures_topic_arms), -0.5))
    _futures_topic_core_arms = _topic_core_futures_arms(expanded)
    if _futures_topic_core_arms:
        _futures_tier_whens.insert(0, (or_(*_futures_topic_core_arms), -1.0))
    if _futures_reader_override_arms:
        _futures_tier_whens.append((or_(*_futures_reader_override_arms), 0))
    # #9340: a bare round query's own markets sit ABOVE the name matches (tier
    # -1) — "Season Series Winner" matches `championship series` by name through
    # the `winner` synonym and would fill the window. Every such row is recalled
    # by `_alias_futures_arms`, i.e. is tier<=1 anyway, so the LAT-P111 split's
    # proof (every tier-2 row sorts below every tier<=1 row) is untouched.
    _futures_round_lead = _postseason_round_lead_match(terms)
    if _futures_round_lead is not None:
        _futures_tier_whens.insert(0, (_futures_round_lead, -1))
    # #14073: a winner question leads with the boards that say who wins. Tier -1, the
    # round lead's own: without a tier the board is one alias row behind dozens of
    # tier-0 titles that merely hold the event's name ("Will <brand> run an ad during
    # the Super Bowl?") and never reaches the window. The arms are in the tier<=1 list
    # above, so the LAT-P111 split's proof stands. Nothing is added for another search.
    if _futures_winner_arms:
        _futures_tier_whens.insert(0, (or_(*_futures_winner_arms), -1))
    # #14073: the board of a side-market search ("Pro Football Championship Halftime
    # Show: Performers" for `super bowl halftime`) leads its yes-or-no slices. Tier -1
    # for the reason the winner boards have it: as one alias row among dozens it never
    # reaches the window. Each arm is one of `_futures_alias_arms`, which are in the
    # tier<=1 list, so the LAT-P111 split's proof stands.
    if _futures_alias_lead_arms:
        _futures_tier_whens.insert(0, (or_(*_futures_alias_lead_arms), -1))
    if league_ticker_match is not None:
        _futures_tier_whens.append((league_ticker_match, 1))
    if _futures_alias_arms:
        _futures_tier_whens.append((or_(*_futures_alias_arms), 1))
    # #4728: a nickname is the same kind of inference as a phrase alias — the
    # canonical phrasing we substituted on the user's behalf — so it earns the
    # same tier 1, and for the same reason: `_expanded_tsquery` ranks against the
    # LITERAL query, which scores an aliased name 0, so without a tier the
    # ordering falls through to `market_tier` and the row loses to whatever
    # market-quality prior happens to sit above it.
    if _futures_nickname_arms:
        _futures_tier_whens.append((or_(*_futures_nickname_arms), 1))
    # #10024: half the query in the name and the rest naming one option — a
    # tier of its own, BELOW the tier-1 inferences and above outcome-only rows.
    # The window reads these arms only when tier<=1 comes back short, and that
    # skip is exact only if no split row can outrank a tier-1 row; as a tier-1
    # row itself it could (the property suite found it on 5 of 40 corpora).
    if _futures_split_arms:
        _futures_tier_whens.append((or_(*_futures_split_arms), 1.5))
    _futures_name_tier = case(*_futures_tier_whens, else_=2)
    # #8805: the named year, inside the tier and above the rank. `[]` without one.
    _futures_season_key = _futures_season_order_key(_intent)
    _futures_season_order = (
        [] if _futures_season_key is None else [_futures_season_key.asc()]
    )
    # #9340: a bare `playoffs` puts the postseason in progress first. `[]` otherwise.
    _futures_postseason_key = _futures_postseason_now_order_key(
        terms, datetime.now(timezone.utc)
    )
    if _futures_postseason_key is not None:
        _futures_season_order.append(_futures_postseason_key.asc())

    # #14073: among a winner question's lead boards, the shortest title first. The
    # event's own board ("2027 Pro Football Champion") is the one with nothing else in
    # its title, and its division, conference and award siblings can outnumber the
    # window. A proxy for the word count `_winner_boards_first` applies to the window.
    if _futures_winner_arms:
        _futures_season_order.insert(
            0,
            case(
                (or_(*_futures_winner_arms), func.char_length(FuturesMarket.name)),
                else_=0,
            ).asc(),
        )

    _futures_untraded_rank = _futures_untraded_order_key()

    def _futures_window_query(candidate_filter, open_now=_futures_open_now):
        """The futures window statement over a given candidate filter.

        LAT-P111: a builder rather than a literal, because the ORDER BY is the
        thing that makes the tier split below provably answer-identical. If the
        subset queries could be ordered differently from the full one — even by
        an edit that only touched one of them — the proof would be void and
        nothing would fail. There is one ORDER BY, so there is one order.
        """
        stmt = (
            select(FuturesMarket)
            .options(selectinload(FuturesMarket.sport))
            .options(selectinload(FuturesMarket.outcomes))
            .where(
                candidate_filter,
                *open_now,
            )
            .order_by(
                _futures_untraded_rank.asc(),
                _futures_name_tier.asc(),
                *_futures_season_order,
                futures_search_rank.desc(),
                # #4572: a real prefix beats an interior substring, but ONLY
                # among rows the rank above could not separate. Empty list for a
                # query with no usable last token.
                *_futures_prefix_order_keys,
                FuturesMarket.market_tier.asc().nulls_last(),
                FuturesMarket.volume.desc().nulls_last(),
                FuturesMarket.updated_at.desc(),
                # LAT-P111: a TOTAL order. Not a tidiness edit — the five keys
                # above do not order a large, common class of rows at all, and
                # until now the PLAN was silently deciding the page.
                #
                # MEASURED on production, `ballon`: `58598676..58598736` are one
                # Kalshi series ("Will <player> finish in the top 3/5 of the 2026
                # Ballon d'Or?"). All 40+ carry tier 0, `ts_rank_cd` 0.4000000059,
                # `market_tier` 3, `volume` NULL and an `updated_at` identical to
                # the MICROSECOND — they were ingested in one batch. Every key is
                # a tie, so which twenty of them fill a twenty-row window was
                # whatever the executor happened to emit. Two DIFFERENT plans over
                # the SAME data returned two different pages (12 of 20 rows
                # changed), while the same plan twice was stable — which is why
                # this was invisible: it looks deterministic right up until an
                # unrelated planner change reshuffles somebody's search results.
                #
                # `id` is not a relevance signal and is not pretending to be one.
                # It orders ONLY rows that are already equal on every signal the
                # route declares, and it is what makes the tier split above
                # provably answer-identical rather than answer-identical-in-
                # practice. Recall is untouched: same candidate set, same twenty
                # slots, a stated rule for filling them instead of an accident.
                FuturesMarket.id.asc(),
            )
            .limit(_SEARCH_FUTURES_WINDOW)
        )
        # Apply sport filter to futures if specified
        if sport:
            stmt = stmt.join(Sport, FuturesMarket.sport_id == Sport.id).where(
                Sport.key == sport
            )
        return stmt

    def _futures_slice_query(arms):
        """#4437: the top :data:`_SEARCH_OPEN_NOW_SLICE` candidate ids, in the
        window's own order, proven open by the two CHEAP filters only.

        The window statement ran "open now" — including the correlated
        `_futures_game_already_played()` anti-joins — on EVERY candidate before
        its LIMIT: `we` on Nov 7 proved 1,024 candidates open (1.6 s of sibling
        probes, plus the outer copy) to keep 60. This is the SAME statement, built
        by the same builder so it cannot be ordered differently, minus that one
        predicate. :func:`_search_sliced_window_rows` applies the full predicate to
        what it returns and falls back to the full statement when too few survive.
        """
        return (
            _futures_window_query(
                _futures_candidates_in(arms, open_now=_futures_cheap_open_now),
                open_now=_futures_cheap_open_now,
            )
            .with_only_columns(FuturesMarket.id)
            .limit(_SEARCH_OPEN_NOW_SLICE)
        )

    futures_query = _futures_window_query(_futures_candidate_filter)

    _sb_report_dict: dict[str, str] = {"state": "not_fired"}
    _parallel_engine = None
    _parallel_futures_task = None
    _pf_phase_a_ready = None
    _pf_phase_b_ready = None
    _pf_phase_a_box: dict[str, Any] = {}
    _pf_phase_b_box: dict[str, Any] = {}
    _settled_prefetch: dict[str, Any] = {}
    if not _next_games and search_parallel_stages_enabled():
        from app.utils.unified_game_read import (
            parallel_pool_headroom_ok,
            resolve_postgres_async_engine,
        )

        _parallel_engine = resolve_postgres_async_engine(db)
        if _parallel_engine is not None and parallel_pool_headroom_ok(
            _parallel_engine, needed=1, reserve=3
        ):
            _pf_phase_a_ready = asyncio.Event()
            _pf_phase_b_ready = asyncio.Event()
            _pf_phase_a_box = {
                "futures_outcome_match": futures_outcome_match,
                "futures_query": futures_query,
                "futures_tier1_arms": _futures_tier1_arms,
                "futures_split_arms": _futures_split_arms,
                "futures_candidates_in": _futures_candidates_in,
                "futures_window_query": _futures_window_query,
                "futures_slice_query": _futures_slice_query,
                "futures_row_is_traded": _futures_row_is_traded,
            }
            _register_search_parallel_gate(_pf_phase_a_ready, _pf_phase_a_box)
            _register_search_parallel_gate(_pf_phase_b_ready, _pf_phase_b_box)
            if not _can_resolved_team_rewrite_futures(terms, expanded):
                _pf_phase_a_ready.set()
            _sb_tok = _super_bowl_search_report.set(_sb_report_dict)
            try:
                _parallel_futures_task = _register_search_parallel_task(
                    asyncio.create_task(
                        _run_parallel_search_futures(
                            async_engine=_parallel_engine,
                            phase_a_ready=_pf_phase_a_ready,
                            phase_a_box=_pf_phase_a_box,
                            phase_b_ready=_pf_phase_b_ready,
                            phase_b_box=_pf_phase_b_box,
                            early_team_rows=_early_team_rows,
                            expanded=expanded,
                            q_identity=_q_identity,
                            q_raw=q,
                            deadline=_deadline,
                        ),
                        name="search-parallel-futures",
                    )
                )
            finally:
                _super_bowl_search_report.reset(_sb_tok)

    # Build base query - search both home and away team names
    query = (
        select(Event)
        .join(Sport, Event.sport_id == Sport.id)
        .options(selectinload(Event.sport))
        .where(*event_conditions)
    )

    # Custom ordering: live first, then upcoming (soonest), then completed (most
    # recent). Q438/CERT-1924: "live" here means live AND started, so a row that
    # is live before its own kickoff ranks with the upcoming games search prints
    # it as, rather than at the head of the results.
    status_order = live_scheduled_settled_order(now)
    _city_lead_48h_key = _city_lead_tier_order_key(
        _early_team_rows, _q_identity, status_order, now
    )

    # Tag-based relevance boost within the live and upcoming groups (#8505:
    # settled games order by recency, see `_search_tag_boost`; #8942: a club's
    # own schedule orders by date, see `_search_tag_boost_keys`).
    tag_boost_keys = _search_tag_boost_keys(_early_team_rows, _q_identity)
    # On the SUBJECT (#5688): `websearch_to_tsquery` ANDs its lexemes, so the raw
    # query ranks every row that does not contain "today" at 0 and flattens the
    # relevance ordering of the very pool the reader asked about.
    search_rank = _search_rank(_event_search_vector(), _q_identity)
    # #9940: a club query ranks by "covers every word", then kickoff.
    search_rank_key = _search_rank_order_key(
        search_rank, names_a_club=not tag_boost_keys
    )
    # #9211: today's final right behind the next game (see the key). A club
    # query is exactly the one #8942 strips the tag tier from, so an empty
    # `tag_boost_keys` IS the TEAMS-card test, already paid for.
    #
    # The "leads the upcoming tier" window is ordered by EVERY key the page
    # sorts that tier by, the ones ABOVE the status tier included. On
    # production 2026-09-27 23:20Z `chiefs` printed today's final ABOVE the
    # Raiders game: *Exeter Chiefs at Bath* (no Team row, so #8738's key is
    # off) outranked it on text, held the window's first place, and was printed
    # last because #8697's teamless key sinks it. The club's next game then
    # read as "the rest".
    _todays_final_key = _todays_final_order_key(
        not tag_boost_keys,
        status_order,
        (
            *(
                k for k in (
                    _intent_day_order_key(_intent, now),  # `_day_boost`, below
                    _teamless_sport_key,
                    _split_terms_key,
                )
                if k is not None
            ),
            *( (_team_card_lead_key,) if _team_card_lead_key is not None else () ),
            search_rank_key,
            Event.commence_time.asc(),
        ),
        now,
    )

    # #5688, second half: a time qualifier LEADS, and it has to do it HERE.
    #
    # Identity substitution alone stops the page emptying, and leaves the
    # qualifier decorative: on 2026-09-12 `lazio today` would then serve the
    # Sep 19 fixture above the Sep 12 game being played that day, because
    # `status_order` ranks `scheduled` above `completed` and today's game had
    # already finished. That is the CERT-2735 defect — the reader's qualifier
    # read as a topic and not as a constraint — reproduced on the other arm.
    #
    # IN THE SQL, NOT IN PYTHON, and that is the whole reason this is an
    # `order_by` key rather than a partition over `formatted_results`. The
    # events arm is PAGINATED: this file's own concept-ranking comment records
    # that re-ordering one page after the fact is "correct within the page and
    # incoherent across pages", and it would also be unable to lift a same-day
    # game that the offset had already pushed onto page 2. A sort key applies to
    # the whole ordered set, before the window is taken.
    #
    # ABOVE `status_order`, deliberately. A same-day game that has FINISHED is
    # still the answer to "today" — that is the specimen above — so a key placed
    # below the status tier could never move it. Nothing else is reordered: the
    # key is a constant 1 for every row whenever the reader named no day, and
    # the compiled SQL is then byte-identical to before this change.
    #
    # Eastern, because `eastern_game_date` is the calendar the rest of this
    # system means by a game's "day" (`market_identity`), and the intent module
    # bands the typeahead rows against exactly that. Two surfaces disagreeing
    # about which day a game is on is the drift this file keeps naming.
    _day_boost = _intent_day_order_key(_intent, now)
    query = query.order_by(
        *( (_day_boost,) if _day_boost is not None else () ),
        # #12366: an exact, unambiguous franchise stays ahead of namesake
        # colleges across states, before the paginated window is cut.
        *( (_exact_marquee_key,) if _exact_marquee_key is not None else () ),
        # #8697: below a named day (the reader's own constraint), above
        # everything else — a namesake's LIVE game still sits under the resolved
        # team's games. Absent when disarmed, like `_day_boost`.
        *( (_teamless_sport_key,) if _teamless_sport_key is not None else () ),
        # #9044: above the status tier, for #8697's reason — a game the query's
        # words reach only split across its two sides names no club typed.
        *( (_split_terms_key,) if _split_terms_key is not None else () ),
        # #13992 (479: B): bare city queries promote <=48h lead-tier above non-lead live.
        *( (_city_lead_48h_key,) if _city_lead_48h_key is not None else () ),
        # #9211: live and the next game, then today's finals, then the rest.
        *( (_todays_final_key,) if _todays_final_key is not None else () ),
        status_order,
        # #9040: among finished games, the newest day first (armed with #8738).
        *( (_settled_day_key,) if _settled_day_key is not None else () ),
        # #8738: within a state, the club the TEAMS card leads with first.
        *( (_team_card_lead_key,) if _team_card_lead_key is not None else () ),
        *tag_boost_keys,
        search_rank_key,
        # For live/scheduled, sort ascending; for completed, we want descending
        # Using a compound sort: status priority, then time
        case(
            (Event.status.in_(["live", "scheduled"]), Event.commence_time),
            else_=None
        ).asc().nulls_last(),
        # live/048 — `suspended` takes the DESCENDING arm. Its commence_time is
        # in the past by construction, so most-recent-first is the same reading
        # a Final gets. Matching NEITHER arm is not neutral: both CASEs would
        # return NULL, both are `nulls_last`, and the row lands at the bottom of
        # its tier in whatever order the plan happens to emit — admitted to the
        # result set and sorted off the end of it.
        case(
            (
                Event.status.in_(["completed", "closed", EVENT_SUSPENDED]),
                Event.commence_time,
            ),
            else_=None
        ).desc().nulls_last(),
    )

    # Get total count (before pagination). LAT-P002/#1494 (1a): built from the shared
    # predicate, NOT from `query.subquery()` — identity only, no ORDER BY, no entity
    # projection. Postgres does not strip a subquery's ORDER BY, so the old form made
    # the count pay the full sort-key cost per candidate row for a number nobody sorts.
    #
    # #5514: and the same statement yields the sport pills, grouped. They used to be
    # tallied from the page's own rows further down, which is why "MLB (24)" could sit
    # under "61 games". `sport_facets` travels beside `total_count` from here on and is
    # replaced wherever `total_count` is.
    try:
        total_count, sport_facets = await _search_sport_facets(db, event_conditions)
    except Exception as exc:  # noqa: BLE001
        if not _is_query_timeout(exc):
            raise
        # LAT-P002/#1494 (1e): the count is what used to ride to H12. Degrade the
        # count to "unknown" rather than 503 the whole answer — futures and teams
        # below can still carry the response.
        logger.warning("search count timed out for %r", _log_safe(q))
        await _recover_search_session(db, _deadline)
        total_count = 0
        # #5514: bind the name so the response can read it, and bind it to the
        # page-local fallback. This assignment is NOT what delivers the fallback
        # today and the next reader should not have to work that out: a degraded
        # count is 0, so `total_pages` is 0, so the `total_pages <= 1` branch
        # further down would reach the page tally anyway. It is here because the
        # alternative is an unbound name on this path, and because the day that
        # branch changes is not the day to discover the pills depended on it.
        sport_facets = None
        degraded.append("event_count")
    _mark("event_count")
    # #9632: the count the primary predicate produced. Every rescue arm below
    # fires only on 0 and replaces `query` wholesale, so the bye-finals probe
    # (which reads `event_conditions`) is armed only when this number is the one
    # the page will be cut from.
    _primary_total_count = total_count
    if (
        total_count > 0
        and _pf_phase_a_ready is not None
        and not _pf_phase_a_ready.is_set()
    ):
        _pf_phase_a_ready.set()

    # #5821 — THE PROVEN-DUPLICATE BRIDGE: a fold must never cost the reader a way in.
    #
    # `not_a_proven_duplicate` is SCOPE, and the comment where it is added says what
    # it does: it "can only ever REMOVE a row that the recall arms already reached".
    # That is exactly right, and it is the defect. When the removed row was the ONLY
    # row the reader's text reached, suppressing the duplicate card does not leave
    # one card — it leaves NOTHING, which is strictly worse than the two-card bug.
    #
    # Measured on production 2026-09-18, before this arm existed:
    #
    #     q=Atletico Madrid      1 event   — ONLY the duplicate 15307707, 0 teams
    #     q=Atlético Madrid     10 events  — canonical 15312071 first, 1 team
    #     q=Real Madrid         16 events  — canonical 15312071 first, 1 team
    #
    # The canonical is stored accented and search does no diacritic folding, so the
    # unaccented duplicate was the reader's ONLY route to that derby. Tagging it —
    # which is the right call, the two rows are one game — takes a plain-keyboard
    # reader from the wrong page to an empty one.
    #
    # NEITHER EXISTING RESCUE CAN COVER IT, which is why this is a third arm and not
    # a tweak to one of them. The resolved-team rescue below needs `_q_identity` to
    # match `Team.name`, and the team row is accented too (`teams n=0`, measured in
    # the same pass). The trigram fallback is `len(terms) == 1` and this query is two.
    #
    # WHY IT OUTRANKS BOTH: they guess — a spelling neighbour, or a club the string
    # resembles. This one does not guess at all. The registry already PROVED these
    # two rows are one game, on an id-anchored correspondence (ruling 048 arm B), and
    # this arm only walks that finding to the row we chose to print instead. So it
    # runs first, and a rail it fills is never then "corrected" to a spelling
    # neighbour.
    #
    # ONLY ON THE EMPTY RAIL, for the reason the resolved-team arm gives one screen
    # down and with the same consequence: on every query whose rail is not empty the
    # compiled SQL is unchanged and no extra statement is issued. That matters more
    # here than there, because `is_a_proven_duplicate` is a prefix LIKE and cannot be
    # served by `ix_events_event_tags` — it is affordable strictly because the
    # reader's own recall arm leads it and has already narrowed the pool.
    #
    # 🔴 KNOWN LIMIT, MEASURED RATHER THAN ASSUMED. A rail that is non-empty can
    # still be missing a bridged canonical: if the text reaches OTHER events as well
    # as the duplicate, `total_count` is not 0 and this arm does not fire. Production
    # 2026-09-18, all 617 tagged rows: 34 carry an ASCII duplicate against an accented
    # canonical, of which **3 rows / 1 canonical** are upcoming — so the population
    # that can hide behind a non-empty rail today is one row, and paying an
    # unindexable LIKE on every search to reach it is the wrong trade. The general
    # repair is diacritic-insensitive recall, which removes the asymmetry at its
    # source rather than bridging around it, and is its own ship (#6977).
    #
    # SCOPE COMES FROM `event_scope_conditions` — the canonical must clear every rule
    # the surface already applies (window, status, sport, not-blank). The bridge can
    # therefore only ever admit a row search would have been willing to print; it
    # cannot smuggle one past a filter. The ghost side is deliberately NOT scoped
    # that way: a duplicate is often the blank row, and demanding it render would
    # refuse precisely the folds most worth bridging.
    # `not sport_alias_keys` for the reason both sibling rescues carry it, plus one
    # this arm owns: a league token contributes a `Sport.key IN (...)` recall arm,
    # and pairing that with an unindexable prefix LIKE is the one shape where this
    # query has no selective leader. A reader typing "la liga" is also not asking to
    # be sent to one specific fixture.
    _bridged_canonical_ids: list[int] = []
    if total_count == 0 and not degraded and not sport_alias_keys:
        try:
            _bridged_canonical_ids = await bridged_canonical_ids(
                db,
                or_(*_event_recall_arms),
                limit=_SEARCH_BRIDGE_GHOST_SCAN_LIMIT,
                commence_cutoff=cutoff - timedelta(
                    days=_SEARCH_BRIDGE_GHOST_LOOKBACK_SLACK_DAYS
                ),
            )

            if _bridged_canonical_ids:
                _bridge_conditions = [
                    Event.id.in_(_bridged_canonical_ids),
                    *event_scope_conditions,
                ]
                _bridge_count, _bridge_facets = await _search_sport_facets(
                    db, _bridge_conditions
                )
                # Counted BEFORE `query` is replaced, exactly as the resolved-team
                # arm does it: a bridge that lands on nothing printable leaves the
                # primary statement untouched rather than swapping in an empty one.
                if _bridge_count:
                    # #5514: the pills describe whatever set the rows come from, so
                    # they are swapped in the same breath as `query` and never a
                    # statement later.
                    sport_facets = _bridge_facets
                    query = (
                        select(Event)
                        .join(Sport, Event.sport_id == Sport.id)
                        .options(selectinload(Event.sport))
                        .where(*_bridge_conditions)
                        .order_by(
                            *((_day_boost,) if _day_boost is not None else ()),
                            status_order,
                            *tag_boost_keys,
                            # `search_rank` is absent for the reason the
                            # resolved-team arm states: every row here scores 0
                            # against the literal query — the canonical is the row
                            # the reader's spelling did NOT reach — so the key would
                            # order nothing while reading as relevance.
                            case(
                                (
                                    Event.status.in_(["live", "scheduled"]),
                                    Event.commence_time,
                                ),
                                else_=None,
                            ).asc().nulls_last(),
                            case(
                                (
                                    Event.status.in_(
                                        ["completed", "closed", EVENT_SUSPENDED]
                                    ),
                                    Event.commence_time,
                                ),
                                else_=None,
                            ).desc().nulls_last(),
                        )
                    )
                    total_count = _bridge_count
                    # The reader's own string is withheld for the reason the
                    # resolved-team arm's log line gives: CodeQL flags `q` reaching
                    # a log verbatim as log injection. Ids are ours.
                    logger.info(
                        "search proven-duplicate bridge -> %s (%d events)",
                        ", ".join(str(i) for i in _bridged_canonical_ids),
                        _bridge_count,
                    )
        except Exception as exc:  # noqa: BLE001 — the bridge is best-effort
            # Recovered on ANY failure and not only a timeout, for the reason the
            # sibling rescues give: any error here leaves the transaction aborted
            # and would fail every later stage on InFailedSqlTransaction (#1494
            # (1e)), which does not care what aborted it. Failing closed leaves
            # `total_count` at 0 and the arms below behave exactly as they do today.
            logger.warning("search proven-duplicate bridge failed: %s", exc)
            await _recover_search_session(db, _deadline)
            _bridged_canonical_ids = []
    _mark("proven_duplicate_bridge")

    # Fuzzy fallback: re-query with trigram similarity when ILIKE finds nothing
    fuzzy_corrected: str | None = None
    if total_count == 0 and not degraded and terms and not sport_alias_keys:
        # #8155: this ran for SINGLE-TERM queries only, and the `else` below
        # assigns `had_substring_match = False` — i.e. it fails OPEN for every
        # multi-term query. That was safe only because the correction gate below
        # was itself single-term, so the value was never read. Enabling multi-term
        # corrections there turns this dead default into a live input, and a
        # fail-open default is exactly what this guard exists to prevent: the
        # `yank -> Petr Yan` substitution would come straight back in two-word
        # form. So the guard is widened WITH the capability, in the same commit —
        # the protection travels with the thing it protects.
        #
        # LAT-P034: "did you mean" means YOUR QUERY MATCHED NOTHING. Since
        # `_event_name_match` added the word-boundary arm, a query can match rows
        # and still show zero — and firing a trigram correction there replaces one
        # noise class with a worse one. Measured on production 2026-08-11, the
        # correction each newly-empty query would have drawn:
        #
        #     ipo  -> "IPK"       (sim 0.333)     yank -> "Petr Yan"  (sim 0.273)
        #     pats -> "Paterno"   (sim 0.300)     sox  -> "Sora"      (sim 0.286)
        #     fed  -> none        apple -> none
        #
        # `yank` is the case that decides it: today it returns Yankees games, and a
        # silent substitution to an MMA fighter's fights is strictly worse than an
        # honest empty bucket. So the correction is offered only when the SUBSTRING
        # recall is also empty — i.e. when the query really did match nothing,
        # which is the condition this fallback was written for.
        #
        # Cost is confined to the already-empty path: one EXISTS, short-circuiting
        # on the first row, and only when we are about to do the (more expensive)
        # trigram team lookup anyway.
        try:
            substring_only = [
                or_(
                    _build_expanded_ilike(Event.home_team_name, t, e),
                    _build_expanded_ilike(Event.away_team_name, t, e),
                )
                for t, e in expanded
            ]
            had_substring_match = await db.scalar(
                select(
                    select(Event.id)
                    .join(Sport, Event.sport_id == Sport.id)
                    .where(*substring_only, *event_scope_conditions)
                    .exists()
                )
            )
        except Exception as exc:  # noqa: BLE001 — never break search on the guard
            # Recovered on ANY failure, not just a timeout. This is the one stage
            # guard that deliberately departs from the `if not _is_query_timeout:
            # raise` pattern the four essential stages use, for two reasons: it is
            # best-effort instrumentation on a path that has already produced zero
            # rows, so raising would turn "we could not decide whether to offer a
            # correction" into a 500; and ANY error here — not only a timeout —
            # leaves the transaction aborted, which would fail every later stage on
            # InFailedSqlTransaction. That is the #1494 (1e) failure mode, and it
            # does not care what aborted the transaction.
            logger.warning(
                "search word-boundary guard failed for %r: %s", _log_safe(q), _log_safe(exc)
            )
            await _recover_search_session(db, _deadline)
            # Unknown means "do not substitute": the guard exists to prevent a
            # correction, so failing it open would defeat it.
            had_substring_match = True
    else:
        had_substring_match = False
    _mark("substring_guard")

    # #5773 — THE RESOLVED-TEAM RESCUE ARM: reuse the club this page has ALREADY
    # matched, instead of guessing at a spelling neighbour.
    #
    # Ship 7's own acceptance sentence failed on production 2026-09-12 23:0xZ:
    # `?q=yank` served the New York Yankees team row and **zero games**. Measured
    # the same minute, `dodg` and `phil` do it too — 1 and 5 real clubs resolved,
    # 0 game cards each. "The team first, its game next" has no second half.
    #
    # THE WORD TEST IS NOT THE BUG AND IS NOT TOUCHED. `_event_name_match` ANDs an
    # FTS whole-word arm onto the ILIKE, and `yank` is not a lexeme of `yankees`
    # (which stems to `yanke`) exactly as `fed` is not a lexeme of `Federico`.
    # LAT-P034 refuses prefix matching in this file "in full", LAT-P037 names this
    # very query while doing it, and a minimum-length constant is the other repair
    # it measured and rejected (it lets `apple` -> `Appleton` straight back in).
    # Both refusals stand; nothing below widens either arm.
    #
    # What LAT-P034 said the separation actually needs is "the team registry
    # (`Yankees` is a team, `Federico` is a first name)" — and THIS PAGE HAS
    # ALREADY ASKED IT. `_build_team_search_filter` carries #4126's last-token
    # prefix arm, and the teams rail then strips individual-sport rows (tennis
    # players, MMA fighters, golfers, boxers), which is precisely the population
    # `fed` -> `Federico` was made of. So the registry's answer costs one small
    # indexed query over a curated table, and it is STRUCTURALLY immune to the
    # defect the refusal is about. Measured on production 2026-09-12 23:0xZ:
    #
    #     query   teams it resolves                              games today
    #     yank    New York Yankees (MLB)                          0
    #     dodg    Los Angeles Dodgers (MLB)                       0
    #     phil    Phillies, Flyers, 76ers, Eagles, Union          0
    #     fed     -- nothing --                                   0
    #     apple   -- nothing --                                   0
    #
    # `fed` and `apple` resolve NO team, so they keep the honest empty rail. That
    # is the entire safety argument, and it is a property of the registry rather
    # than of a constant somebody can tune.
    #
    # ONLY ON THE EMPTY RAIL. The query runs where the (more expensive) trigram
    # "did you mean" lookup was already about to run, and it runs FIRST: knowing
    # what `yank` names is strictly better than guessing its nearest spelling,
    # which is the judgment #4809 wrote one screen down for `niners` -> `UTEP
    # Miners`. On every query whose rail is not empty the compiled SQL is
    # unchanged and no extra statement is issued.
    #
    # SCOPE COMES FROM `event_scope_conditions`, NOT A HAND-ROLLED COPY. The fuzzy
    # path below rebuilds its own condition list and has had to be repaired twice
    # for a clause left behind in it (#2263's proven-duplicate, #4794's
    # blank-card); reusing the shared list makes this arm immune to that class by
    # construction rather than by review.
    _resolved_teams: list[tuple[str, str]] = []
    # #8523: the clubs a PLAYER's name resolved to, by id, for the teams bucket
    # below — which otherwise finds a team only by its own name.
    _roster_team_ids: list[int] = []
    if total_count == 0 and not degraded and not sport_alias_keys:
        try:
            # 25 then cap, the same shape as the teams bucket itself (:6638) —
            # the individual-sport strip runs in Python there and here, so the
            # real contenders have to be in hand before the cap is applied.
            _resolved_rows = (
                await db.execute(
                    select(Team.name, Sport.key.label("sport_key"))
                    .join(Sport, Team.sport_id == Sport.id, isouter=True)
                    .where(_build_team_search_filter(_q_identity))
                    .order_by(_team_search_rank(_q_identity).desc(), Team.name)
                    .limit(25)
                )
            ).all()
            _resolved_teams = _rescue_teams_from_rows(_resolved_rows)

            # #8523 — no club by NAME: is it a rostered player's full name?
            # `patrick mahomes` -> Kansas City Chiefs, and from here the arm
            # below is unchanged: his club's games fill the rail, the sport
            # facet becomes NFL, and `_demote_wrong_sport` sinks the Madden and
            # SNL novelty markets beneath his award markets. A resolved player
            # also declines the trigram "did you mean", for the reason #5773
            # gives for a resolved club: we know who he is.
            _roster_key = (
                None if _resolved_teams else _roster_player_name_key(_q_identity)
            )
            if _roster_key is not None:
                if _roster_player_team_query is _ORIG_ROSTER_PLAYER_TEAM_QUERY:
                    _matched_roster_ids = await _roster_player_team_ids(db, _roster_key)
                    if _matched_roster_ids:
                        _roster_rows = (
                            await db.execute(
                                select(Team.id, Team.name, Sport.key.label("sport_key"))
                                .join(Sport, Team.sport_id == Sport.id, isouter=True)
                                .where(Team.id.in_(list(_matched_roster_ids)))
                                .order_by(Team.name, Team.id)
                                .limit(25)
                            )
                        ).all()
                    else:
                        _roster_rows = []
                else:
                    _roster_rows = (
                        await db.execute(_roster_player_team_query(_roster_key))
                    ).all()
                _resolved_teams = _rescue_teams_from_rows(_roster_rows)
                _roster_team_ids = [
                    row.id
                    for row in _roster_rows
                    if (row.name, row.sport_key) in _resolved_teams
                ]

            if _resolved_teams:
                _rescue_conditions = [
                    _resolved_team_event_filter(_resolved_teams),
                    *event_scope_conditions,
                ]
                # One count idiom per function is worth more than one saved
                # line — and since #5514 that idiom is `_search_sport_facets`,
                # which every count in this function now goes through. The
                # number still lands in `total_count`, which the response
                # arithmetic compares and divides.
                _rescue_count, _rescue_facets = await _search_sport_facets(
                    db, _rescue_conditions
                )
                # Counted BEFORE `query` is replaced, so a rail that is still
                # empty leaves the primary statement exactly as it was.
                if _rescue_count:
                    # #5514: pills follow the rows they describe.
                    sport_facets = _rescue_facets
                    query = (
                        select(Event)
                        .join(Sport, Event.sport_id == Sport.id)
                        .options(selectinload(Event.sport))
                        .where(*_rescue_conditions)
                        .order_by(
                            *((_day_boost,) if _day_boost is not None else ()),
                            status_order,
                            *tag_boost_keys,
                            # `search_rank` is deliberately absent. Every row
                            # here scores 0 against the literal query — that IS
                            # the defect being repaired — so including the key
                            # would order nothing while reading as relevance.
                            case(
                                (
                                    Event.status.in_(["live", "scheduled"]),
                                    Event.commence_time,
                                ),
                                else_=None,
                            ).asc().nulls_last(),
                            case(
                                (
                                    Event.status.in_(
                                        ["completed", "closed", EVENT_SUSPENDED]
                                    ),
                                    Event.commence_time,
                                ),
                                else_=None,
                            ).desc().nulls_last(),
                        )
                    )
                    total_count = _rescue_count
                    # The reader's own string is NOT logged here. CodeQL flags
                    # it as log injection (`q` is user-provided and reaches the
                    # log verbatim, newlines and all), and the club names say
                    # what the query was anyway — they are the registry's words,
                    # not the reader's.
                    logger.info(
                        "search resolved-team rescue -> %s (%d events)",
                        ", ".join(name for name, _ in _resolved_teams),
                        _rescue_count,
                    )
        except Exception as exc:  # noqa: BLE001 — the rescue is best-effort
            # Recovered on ANY failure, not only a timeout, for the reason the
            # word-boundary guard above gives: any error here leaves the
            # transaction aborted and would fail every later stage on
            # InFailedSqlTransaction (#1494 (1e)), which does not care what
            # aborted it. Failing closed means `_resolved_teams` stays empty and
            # the fuzzy path below behaves exactly as it does today.
            # `q` withheld for the reason the info line above gives.
            logger.warning("search resolved-team rescue failed: %s", exc)
            await _recover_search_session(db, _deadline)
            _resolved_teams = []
            _roster_team_ids = []
    _mark("resolved_team_rescue")

    if _resolved_teams and _can_resolved_team_rewrite_futures(terms, expanded):
        _rt_term, _rt_exp = expanded[0]
        _rt_club_words = _resolved_club_words(_rt_term, _resolved_teams)
        if _rt_club_words:
            futures_outcome_match = _resolved_club_outcome_match(
                _rt_term, _rt_exp, _rt_club_words
            )
            _futures_where_or = [
                arm
                for arm in (futures_name_match, futures_outcome_match, league_ticker_match)
                if arm is not None
            ]
            _futures_where_or.extend(_futures_alias_arms)
            _futures_where_or.extend(_futures_winner_arms)
            _futures_where_or.extend(_futures_nickname_arms)
            _futures_candidate_filter = _futures_candidates_in(_futures_where_or)
            futures_query = _futures_window_query(_futures_candidate_filter)
            _pf_phase_a_box["futures_outcome_match"] = futures_outcome_match
            _pf_phase_a_box["futures_query"] = futures_query
    if _pf_phase_a_ready is not None and not _pf_phase_a_ready.is_set():
        _pf_phase_a_ready.set()

    # #4809 — a query that resolved a CURATED nickname is never "corrected".
    #
    # `_event_nickname_arms` above fixes the empty rail; this fixes what filled it
    # while it was empty. `niners` returned 0 events, fell through to the trigram
    # "did you mean" below, matched the nearest team NAME — `UTEP Miners`, similarity
    # over 0.25 on the shared `iners` — and served two college football games in a
    # response whose 10 markets were all correctly San Francisco 49ers.
    #
    # The recall arm alone would usually hide that: with 49ers games in the window
    # `total_count` is no longer 0 and this branch never runs. "Usually" is the
    # problem — a bye week, an off-season or a narrow `days_back` puts the count
    # back to 0 and the Miners come back. The two halves fix different things and
    # the guard suite asserts each with the other mutated away.
    #
    # We KNOW what `niners` names: the map is curated, franchise-anchored and
    # sport-keyed. Guessing at a spelling neighbour is strictly worse than showing
    # the honest empty rail, and the markets and team rails still answer.
    #
    # #5773 extends that same judgment to `_resolved_teams`, and it is the second
    # of the rescue arm's two halves rather than a tidy-up. The arm above replaces
    # `query` only when the resolved clubs actually HAVE games in the window; a bye
    # week, an off-season or a narrow `days_back` leaves the count at 0 with the
    # club still positively identified, and that is exactly the state in which the
    # trigram would answer `yank` with `Petr Yan`'s fights (sim 0.273, measured in
    # the table below). We know what `yank` names for the same reason we know what
    # `niners` names — the registry told us — so the correction is declined on the
    # same terms, with the same "the markets and team rails still answer" backstop.
    # #8155 — a MISSPELLING THAT SPANS TWO WORDS gets the same rescue as a
    # one-word one. `Yankes` returned 38 results while `Red socks` returned a
    # blank page, both misspellings of a currently-playing MLB club; a TestFlight
    # tester reported the second in an in-app shake ("Red socks is actually a
    # legit team and it says no results"). `len(terms) == 1` was the only clause
    # standing between them, and the route's own comment three lines down already
    # warned that "this path is reached by the MISSPELLED queries, so a clause left
    # behind here is missing from the searches a person actually types".
    #
    # Multi-term does NOT simply inherit the single-term predicate — see
    # `_SEARCH_MULTI_TERM_CORRECTION_FLOOR`, where the measurement shows that
    # doing so answers `red socks` with `Red Star`. The single-term path below is
    # left byte-identical, so this change can only turn a blank page into an
    # answer; it can never alter a correction the route already makes.
    if (
        total_count == 0
        and not degraded
        and terms
        and not sport_alias_keys
        and not had_substring_match
        and not _event_nickname_arms
        and not _event_club_phrase_arms
        and not _resolved_teams
    ):
        try:
            # LAT-P002/#1494 (1c): the WHERE uses the `%` OPERATOR, which the
            # ix_teams_name_trgm GIN can serve; `similarity(a,b) > 0.25` is the
            # function form and cannot use the index at all — and it was evaluated
            # three times per row (SELECT, WHERE, ORDER BY).
            #
            # `%` tests `similarity >= pg_trgm.similarity_threshold`, which defaults to
            # 0.3 — STRICTER than the 0.25 this path has always used, so switching
            # naively would silently narrow "did you mean". Pin the threshold for this
            # transaction and keep the explicit `> 0.25` as the exact boundary check
            # (`%` is `>=`, the old predicate was `>`). Recall is therefore identical;
            # only the access path changes.
            await db.execute(
                text("SET LOCAL pg_trgm.similarity_threshold = 0.25")
            )
            # On the SUBJECT (#5688): this is the "did you mean" arm, and trigram
            # similarity is computed over the WHOLE string. The scaffold word is
            # pure noise in that distance — `similarity('Lazio', 'lazio today')`
            # is far below the same pair without it, so the fallback that exists
            # to rescue a near-miss was itself defeated by the reader's question.
            _best_team_q = select(
                Team.name, func.similarity(Team.name, _q_identity).label("sim")
            ).where(
                Team.name.op("%")(_q_identity),
                func.similarity(Team.name, _q_identity) > 0.25,
            )
            if len(terms) > 1:
                # #8155 — the multi-term arm. The `%` prefilter above is KEPT
                # exactly as it is, deliberately: `word_similarity` is not
                # servable by `ix_teams_name_trgm`, and ranking the survivors of
                # the indexed predicate instead of replacing it is the difference
                # between a Bitmap Index Scan and a Seq Scan on `teams` —
                # measured on production, total cost 49.41 vs 1769.54. Candidate
                # generation stays indexed; `word_similarity` only ranks and
                # floors what the index already found.
                #
                # The floor is the correctness half (see the constant). The
                # explicit tiebreak is the other half and is not cosmetic:
                # `red sax` ties at 0.625 between `Red Star` and `Boston Red Sox`,
                # and `LIMIT 1` over a tie is heap order — the same query would
                # answer differently on two days. Ordering by `sim` then `name`
                # makes the answer deterministic even where it is arguable.
                _word_sim, _mt_order = _multi_term_team_correction_rank(_q_identity)
                _best_team_q = _best_team_q.where(
                    _word_sim > _SEARCH_MULTI_TERM_CORRECTION_FLOOR
                ).order_by(*_mt_order)
            else:
                _best_team_q = _best_team_q.order_by(
                    func.similarity(Team.name, _q_identity).desc()
                )
            best_team = await db.execute(_best_team_q.limit(1))
            best = best_team.first()
            if best:
                fuzzy_corrected = best.name
                fuzzy_pattern = f"%{fuzzy_corrected}%"
                fuzzy_filter = or_(
                    Event.home_team_name.ilike(fuzzy_pattern),
                    Event.away_team_name.ilike(fuzzy_pattern),
                )
                # LAT-P002/#1494 (1a): same predicate-list shape as the primary path,
                # so the fallback count is identity-only too.
                #
                # #2263 / CERT-439: and the same proven-duplicate scope, for the same
                # reason. This path replaces `query` and `total_count` wholesale, so a
                # clause carried only by `event_scope_conditions` above would be
                # silently dropped for exactly the queries that reach here — the
                # misspelled ones, which are the ones a person types.
                #
                # #4794: and the blank-card scope, for the same reason and with
                # the same force. The paragraph above is the whole argument —
                # this path is reached by the MISSPELLED queries, so a clause
                # left behind here is missing from the searches a person
                # actually types.
                fuzzy_conditions = [
                    fuzzy_filter,
                    Event.commence_time >= cutoff,
                    not_a_proven_duplicate(),
                    not_a_blank_card(now),
                ]
                if include_upcoming:
                    fuzzy_conditions.append(Event.status.in_(_SEARCH_STATUSES))
                else:
                    fuzzy_conditions.append(
                        Event.status.in_(_SEARCH_STARTED_STATUSES)
                    )
                if sport:
                    fuzzy_conditions.append(Sport.key == sport)
                query = (
                    select(Event)
                    .join(Sport, Event.sport_id == Sport.id)
                    .options(selectinload(Event.sport))
                    .where(*fuzzy_conditions)
                )
                fuzzy_search_rank = _search_rank(_event_search_vector(), fuzzy_corrected)
                query = query.order_by(
                    status_order,
                    fuzzy_search_rank.desc(),
                    Event.commence_time.desc().nulls_last(),
                )
                # #5514: this arm replaces `query` and `total_count` wholesale, so
                # it replaces the pills too — a facet list left over from the
                # unmisspelled predicate would describe a set these rows are not
                # drawn from.
                total_count, sport_facets = await _search_sport_facets(
                    db, fuzzy_conditions
                )
        except Exception as exc:  # noqa: BLE001 — the fallback is best-effort
            # LAT-P002/#1494 (1e): a timeout in here ABORTS the transaction, so the
            # old bare `pass` would have left every later stage failing on
            # InFailedSqlTransaction. Recover the session before continuing.
            if _is_query_timeout(exc):
                logger.warning("search fuzzy fallback timed out for %r", _log_safe(q))
                await _recover_search_session(db, _deadline)
                degraded.append("did_you_mean")
            fuzzy_corrected = None
    _mark("fuzzy_fallback")

    if _pf_phase_b_ready is not None and not _pf_phase_b_ready.is_set():
        _pf_phase_b_box["resolved_sport_category"] = _resolved_search_sport_category(
            sport_facets
        )
        _pf_phase_b_box["roster_team_ids"] = list(_roster_team_ids)
        _pf_phase_b_ready.set()

    # Apply pagination
    # #9632: a club with nothing left to play and live futures (`dodgers` on a
    # postseason bye) keeps only its latest finals on page one, so the pennant
    # rows are not buried under three weeks of results. Decided BEFORE the page
    # is cut, from the query alone, so page two computes the same answer and
    # starts where page one stopped. A shed probe leaves the page as it was.
    _bye_finals_capped = False
    # #9762: an unservable term (no 3+ character word) cannot name the club's
    # own outcome, so it leaves the page uncapped.
    _bye_pattern = contender_word_pattern(_q_identity)
    _bye_team_ids = (
        _search_bye_team_ids(_early_team_rows, _q_identity)
        if _early_team_rows
        and _bye_pattern
        and _primary_total_count > _SEARCH_BYE_FINALS_CAP
        else []
    )
    if _bye_team_ids and time.monotonic() <= _deadline:
        _bye_savepoint = await db.begin_nested()
        try:
            _bye_finals_capped = bool(
                (await db.execute(
                    _search_bye_finals_probe(
                        event_conditions, _bye_team_ids, _bye_pattern
                    )
                )).scalar()
            )
        except Exception as exc:  # noqa: BLE001
            await _bye_savepoint.rollback()
            if not _is_query_timeout(exc):
                raise
            logger.warning("search bye-finals probe timed out for %r", _log_safe(q))
            await _apply_search_statement_timeout(db, _deadline)
        else:
            await _bye_savepoint.commit()
    _mark("bye_finals_probe")

    offset, _page_limit = _search_games_page_window(page, per_page, _bye_finals_capped)
    if _next_games:
        # Fold through the existing canonical-game machinery before cutting
        # the requested set. The bounded overfetch leaves room for twins.
        offset, _page_limit = 0, 100
        query = query.order_by(None).order_by(Event.commence_time.asc(), Event.id.asc())
    query = query.offset(offset).limit(_page_limit)

    # Execute
    try:
        result = await db.execute(query)
        events = result.scalars().all()
    except Exception as exc:  # noqa: BLE001
        if not _is_query_timeout(exc):
            raise
        # LAT-P002/#1494 (1e): degrade the events page rather than 503 the request.
        logger.warning("search event page timed out for %r", _log_safe(q))
        await _recover_search_session(db, _deadline)
        events = []
        degraded.append("events")
    _mark("event_page")

    # #2623: collapse the duplicate-fixture twins BEFORE anything downstream
    # spends on them. A search for "Sabalenka" was returning every WTA match
    # twice — the tournament row (full names, score) and a scoreless
    # surname-only ghost from the generic `tennis_wta` bucket, start times up
    # to 23h apart. Rationale, the measured population and why the rule is
    # conjunctive: `app/utils/search_fixture_dedup.py`.
    #
    # Placed here rather than in the query because the pairing is a naming and
    # scoring judgement, not a predicate — and because it must run before the
    # odds LATERAL, the GEI load and the team lookup, all of which are per-row.
    # Dropping a ghost therefore makes this endpoint slightly CHEAPER.
    _fixture_duplicates_dropped = 0
    if len(events) > 1:
        events, _fixture_duplicates_dropped = collapse_duplicate_fixtures(events)
        if _fixture_duplicates_dropped:
            logger.info(
                "search collapsed %d duplicate-fixture row(s) for %r",
                _fixture_duplicates_dropped, _log_safe(q),
            )
    _mark("event_fixture_dedup")

    # #5513: and then the TWIN fold, which is a different collapse for a
    # different population — not a widening of the one above.
    #
    # `collapse_duplicate_fixtures` is a DOMINANCE test scoped to individual
    # sports: a row goes only when another row on the page is strictly more
    # specific, and the scope is measured (run on team sports it ate consecutive
    # games of an MLB series, because a club plays the same opponent on
    # back-to-back days as a matter of routine). Its own docstring names the
    # rows it therefore declines and says why:
    #
    #     "The duplicate rows that pass 5 found in MLB are real ... but they are
    #      a DIFFERENT shape: equally specific, equally scored, so no dominance
    #      test can pick a survivor and none should try."
    #
    # `fold_twin_events` (#4100) is what was written for that declined shape. It
    # does not rank by specificity at all — it keys on `(sport_id, normalised
    # away, normalised home, commence MINUTE)`, ELECTS a survivor by
    # `twin_identity_rank`, and unions the loser's venues onto it. The minute is
    # what makes it safe on team sports where the dominance test is not: a
    # doubleheader is the same clubs on the same DAY and never the same MINUTE.
    # Authority/148 measured the Δt distribution and found a 220x gap with
    # nothing between 300s and 66,000s, so the key is measured, not tuned.
    #
    # Search was the last read path without it: `/api/feed`, `GET /api/events`
    # and `/api/teams/{identifier}` (authority's #5487) all fold already.
    # Measured on production 2026-09-12, `q=red sox` page 1 carried THREE
    # duplicate `(commence_time, home, away)` groups out of 22 — a second card
    # for the next Red Sox game reading "No price yet", a 0-0 MLB FINAL, and an
    # undated "No result reported" row.
    #
    # This widens no key and adds no correspondence, so D35 does not bar it: the
    # rows stay in the database, visible to the sentinels and to #2693, which is
    # still the durable repair.
    #
    # ORDER. After the `offset`/`limit` at the top of this block, for the reason
    # `list_events` spells out: folding after the limit keeps `offset` in
    # raw-row space, so no row is skipped or repeated across pages and only the
    # page size varies. After the dominance pass too, so a ghost is gone before
    # the election runs and cannot be elected over the row it duplicates.
    #
    # `set_committed_value` (gotcha #4) puts the unioned sources on the hydrated
    # row without marking it dirty, so no later flush can persist a serve-time
    # blend into `events`. The whole stage is wrapped (gotcha #42 applied to a
    # stage): the fold improves the page, it is never a precondition for having
    # one — if it raises, the unfolded page is served, which is today's bug.
    #
    # ONE ROW IS ENOUGH TO RUN THIS, AND `> 1` WAS A LIVE BUG (#5905, measured on
    # production 2026-09-13 16:20Z, 30 minutes after the fix below it shipped).
    # The stage no longer only FOLDS: since #5905 `fold_twin_events` first
    # recovers the kick-off of a row whose hour is Kalshi's expected-expiration
    # instant, and that correction is PER ROW, not per pair. Under `> 1` a query
    # matching exactly one event skipped it, so `q=atletico real madrid` served
    # the Madrid derby at 17:15Z for a 14:15Z kick-off while `q=sevilla
    # barcelona` — two matches, so the stage ran — served 19:00Z correctly on the
    # same deploy, from the same column, in the same minute. A reader searching
    # the marquee fixture by name got the wrong hour precisely BECAUSE the search
    # was specific enough to return one row.
    #
    # Folding a one-row page remains a no-op by construction (a group of one
    # elects itself and drops nobody), so nothing about the collapse changes;
    # `test_a_single_row_page_is_untouched` pins that and still passes.
    #
    # ── #6568 acceptance 2, the LIST half: search answered one fighter's name
    # ── with two cards, and dated the wrong one later so it sorted first ──────
    #
    # `/search?q=Orobio` at 390px on 2026-09-16, banked as this ship's BEFORE:
    #
    #     BOXING                                    Tomorrow 3:00 PM
    #     JO  Jhon Orobio     No price yet     AM  Antonio Moran
    #
    #     BOXING                            No result reported · Sep 3
    #     JO  Jhon Orobio  90%              AM  Antonio Moran  10%
    #     Pre-match · sportsbooks
    #
    # One fight, two cards, and the card promising "Tomorrow" is the one with
    # nothing in it. Kalshi fought and graded that bout on September 3 — the
    # honest row is the second card, which carries the real pre-match reading.
    # The lie sorts ABOVE it precisely because its date is fabricated fourteen
    # days into the future, so the surface that exists to answer a question
    # leads with the answer that is wrong.
    #
    # The correction is the same one `/api/events/{id}` and the league rail
    # already run, and it has to be here because the mechanism they reach it
    # through cannot be: `fold_twin_events` recovers a kick-off at its own top
    # (#5905), but it is SYNCHRONOUS and this correction needs the event's
    # Kalshi markets, i.e. a query. So the fold cannot host it and the route
    # must. Measured reach at this surface before building: eight of eight
    # cohort events probed by fighter name on production 2026-09-16 were served
    # here, every one of them carrying the fabricated date, and four of the
    # eight sat directly above their honest twin in the same result list.
    #
    # BEFORE THE FOLD, deliberately. The fold's key includes the commence
    # MINUTE, so folding on a fabricated minute can only mis-group; this is the
    # same ordering #5905 chose when it put the soccer pad at the fold's top.
    #
    # NOTHING IS DROPPED HERE, and that is the difference from the league rail.
    # There the drop was the rail's own `commence_time > now` filter being
    # applied to the corrected value instead of the stored one. Search has no
    # such filter and no such claim: a reader who searches a fighter's name
    # wants the fight, and this bout is real and was fought. Withholding it
    # would answer a question with silence in order to avoid answering it
    # wrongly. Correcting the date is the whole ship.
    #
    # THE RESIDUAL, because the fix is partial and says so. A recovered row
    # claims a DATE and no hour (midnight UTC, `commence_time_source`
    # `kalshi_ticker`), which a wall-clock formatter renders as the evening
    # before for a Pacific reader — so the two cards above become "Sep 2" and
    # "Sep 3" rather than one card. That is one day apart instead of fourteen
    # and no longer a countdown to a finished fight, but it is still two cards:
    # collapsing them needs a day-tolerant twin key, which is #2693's durable
    # matching work and is not smuggled in here.
    try:
        await recover_kalshi_expiration_starts(db, events)
    except Exception:  # noqa: BLE001 — see the gotcha #42 note above
        # `q` is NOT in this line, for the reason the fold's own log below
        # spells out: CodeQL grades changed code and a user-provided value in a
        # log entry is `py/log-injection` at medium severity, which notice 32
        # refuses. The traceback names the route.
        logger.exception(
            "search: kalshi expiration recovery failed; "
            "serving the stored kick-offs"
        )

    async def _search_post_fold(curr_events: list) -> list:
        if curr_events:
            try:
                _drained = await market_born_duplicates_on_page(db, curr_events)
                if _drained:
                    curr_events = [e for e in curr_events if e.id not in _drained]
                    logger.info(
                        "search market-born drain: %d ghost row(s) suppressed (%s)",
                        len(_drained),
                        list(_drained.items())[:20],
                    )
            except Exception:  # noqa: BLE001 — see gotcha #42
                logger.exception(
                    "search market-born drain failed; serving the undrained page"
                )
        _mark("market_born_drain")

        if curr_events:
            try:
                _refuted = await same_instant_refuted_on_page(db, curr_events)
                if _refuted:
                    curr_events = [e for e in curr_events if e.id not in _refuted]
                    logger.info(
                        "search same-instant refutation: %d listing(s) suppressed (%s)",
                        len(_refuted),
                        list(_refuted.items())[:20],
                    )
            except Exception:  # noqa: BLE001 — gotcha #42
                logger.exception(
                    "search same-instant refutation failed; serving the page"
                )
        _mark("same_instant_refutation")
        return curr_events

    from app.utils.unified_game_read import load_unified_game_reads

    def _on_search_stage(stage: str) -> None:
        if stage == "event_odds_query":
            _mark("event_odds_query")
        elif stage == "event_odds_aggregate":
            _mark("event_odds_aggregate")
        elif stage == "event_twin_fold":
            _mark("event_twin_fold")

    def _on_search_folded_map_ready(
        ev_list: list[Any],
        folded_card_map: dict[int, Any],
        same_orient_ids_by_ev: dict[int, tuple[int, ...]],
    ) -> None:
        if search_parallel_stages_enabled() and _parallel_engine is not None:
            _settled_prefetch.update(
                _start_settled_event_prefetch(
                    async_engine=_parallel_engine,
                    ev_list=ev_list,
                    folded_card_map=folded_card_map,
                    same_orient_ids_by_ev=same_orient_ids_by_ev,
                    deadline=_deadline,
                    parallel_stage_ms=_parallel_stage_ms,
                )
            )

    _unified_search = await load_unified_game_reads(
        db,
        events,
        collapse_in_page=True,
        include_same_league_external=True,
        include_odds=True,
        include_live_projections=True,
        include_recent_projections=True,
        post_fold_filter_fn=_search_post_fold,
        fold_fn=fold_twin_events,
        fold_card_fn=folded_card_numbers_batch,
        odds_query_fn=latest_odds_per_bookmaker_query,
        on_stage=_on_search_stage,
        on_folded_map_ready=_on_search_folded_map_ready,
        fault_tolerant_external=True,
        now=datetime.now(timezone.utc),
    )
    events = _unified_search.events
    _fold = _unified_search.fold_result
    _twin_duplicates_dropped = _fold.folded_count
    if _fold.dropped_ids:
        logger.info(
            "search twin fold: %d duplicate event row(s) collapsed, "
            "%d row(s) gained a venue (dropped=%s)",
            _twin_duplicates_dropped,
            len(_fold.merged_sources),
            _fold.dropped_ids[:20],
        )

    folded_map = _unified_search.folded_card_map
    aggregated_odds_map = _unified_search.odds_map
    _prematch_absorbed_ids: dict[int, list[int]] = {
        eid: list(read.absorbed_ids)
        for eid, read in _unified_search.by_id.items()
        if read.absorbed_ids
    }

    # Load GEI percentiles for formatting
    gei_percentiles = await _load_gei_percentiles(db)
    _mark("event_gei")

    team_lookup = await _build_event_team_lookup(db, events)
    _mark("event_teams")

    formatted_results = []
    sports_found = {}

    for event in events:
        _read = _unified_search.by_id.get(event.id)
        formatted = _format_event_with_aggregated_odds(
            event,
            _read.odds_data if _read is not None else None,
            gei_percentiles,
            team_lookup,
            folded_sources=_read.folded_sources if _read is not None else None,
            folded_opening=_read.folded_opening if _read is not None else None,
            three_way_books=_read.three_way_books if _read is not None else None,
        )
        # #2920 — the event page's marked in-play pair, from the rows this route
        # already read, so a search row and the page it opens agree.
        _odds_entry = aggregated_odds_map.get(event.id)
        if _odds_entry and isinstance(formatted.get("current_odds"), dict):
            _search_blend_view = (
                FoldedBlendView(event, _read.folded_sources)
                if _read is not None and _read.folded_sources is not None
                else event
            )
            try:
                attach_card_projected_pair(
                    formatted["current_odds"],
                    {
                        LIVE_PROJECTION_KEY: event_live_projection(
                            _odds_entry["all_snapshots"],
                            event,
                            served_status=formatted.get("status"),
                            sport_key=loaded_sport_key(event),
                            blend_view=_search_blend_view,
                        )
                    },
                )
            except Exception:  # noqa: BLE001 — gotcha #42: one row, not the page
                logger.exception("live projection failed for event %s", event.id)
        formatted_results.append(formatted)

        # Track sports for disambiguation info.
        #
        # #5514: this tally is PAGE-LOCAL and stays that way deliberately. It is
        # no longer what the `sports` pills are built from — those are counted
        # over the whole matched set — but the World Cup surfacing rule below
        # asks "is a WC game in the RESULTS", which is a question about these
        # rows and not about the corpus behind them. It is also the fallback
        # when the grouped count times out.
        sport_key, sport_name = _sport_facet_labels(event.sport)
        if sport_key not in sports_found:
            sports_found[sport_key] = {
                "key": sport_key,
                "name": sport_name,
                "count": 0,
            }
        sports_found[sport_key]["count"] += 1

    # ── #7092: search results stop denying a result the venue already named ──
    #
    # THE SECOND CALLER, AND IT IS NOT SCOPE CREEP — IT IS THE SAME ROW.
    # `_format_event_with_aggregated_odds` has exactly two callers, this one and
    # `list_events`, so a fix applied to one of them leaves the identical card
    # denying the identical result on the other. Measured on production
    # 2026-09-19 01:1xZ: `GET /api/events/search?q=Fonseca` served `15314179`
    # with `status: suspended`, no score, and `venue_settled` /
    # `venue_settled_result` ABSENT — the same row, in the same state, that
    # `/sports/tennis_other` was denying in the same minute.
    #
    # #6739's own docstring records why this is not left for later: "Scoping to
    # the issue's own sample would have shipped the fix to a third of its own
    # class." Search is bounded at `per_page` = 100, a fifth of the list route's
    # ceiling, so it is strictly the cheaper of the two call sites.
    await attach_venue_settlement(db, events, formatted_results, now)
    # #1619: the event page's fold + settlement reads are their own stage. Until
    # this mark they were billed to `futures`, so a slow futures number could not
    # say whether the futures arms or the event formatting spent it.
    _mark("event_format")

    _prefetched_prematch: dict[int, dict] | None = None
    _prefetched_proj: dict[int, dict] | None = None
    if _settled_prefetch.get("combined_task") is not None:
        try:
            _prefetched_prematch, _prefetched_proj = await _settled_prefetch[
                "combined_task"
            ]
        except Exception:  # noqa: BLE001 — fail open to serial reads
            _prefetched_prematch, _prefetched_proj = None, None
    else:
        if _settled_prefetch.get("prematch_task") is not None:
            try:
                _prefetched_prematch = await _settled_prefetch["prematch_task"]
            except Exception:  # noqa: BLE001
                _prefetched_prematch = None
        if _settled_prefetch.get("proj_task") is not None:
            try:
                _prefetched_proj = await _settled_prefetch["proj_task"]
            except Exception:  # noqa: BLE001
                _prefetched_proj = None

    _served_status = {f.get("id"): f.get("status") for f in formatted_results}
    _pf_settled_ids = _settled_prefetch.get("settled_ids") or set()
    _pf_initial_status = _settled_prefetch.get("initial_status") or {}
    _unchanged_settled_ids = {
        eid
        for eid in _pf_settled_ids
        if _served_status.get(eid) == _pf_initial_status.get(eid)
    }

    await attach_settled_prematch_odds(
        db, events, formatted_results, folded_map,
        absorbed_ids=_prematch_absorbed_ids,
        timeout_ms=card_projection_read_timeout_ms(_deadline - time.monotonic()),
        surface="search",
        prefetched=(
            {
                eid: val
                for eid, val in _prefetched_prematch.items()
                if eid in _unchanged_settled_ids
            }
            if _prefetched_prematch is not None
            else None
        ),
        prefetched_ids=(
            _unchanged_settled_ids if _prefetched_prematch is not None else None
        ),
    )
    _mark("prematch_odds")

    # #11296: a final row's pregame projected score, the same object the event
    # page serves. One bounded statement for the page, billed to its own stage;
    # a failure answers `read_failed` on the settled rows and costs nothing else.
    if _prefetched_proj is not None:
        _proj_delta = [e for e in events if e.id not in _unchanged_settled_ids]
        _projections = {
            eid: val
            for eid, val in _prefetched_proj.items()
            if eid in _unchanged_settled_ids
        }
        if _proj_delta:
            _projections.update(
                await read_pregame_projections(
                    db,
                    _proj_delta,
                    loaded_sport_key,
                    status_of=lambda e: _served_status.get(e.id),
                )
            )
    else:
        _projections = await read_pregame_projections(
            db, events, loaded_sport_key, status_of=lambda e: _served_status.get(e.id)
        )
    for _formatted in formatted_results:
        attach_pregame_projection(_formatted, _projections.get(_formatted.get("id")))
    _mark("pregame_projection")

    # #1619: empty means no futures statement ran, including a game-set response.
    _futures_arm_ms: dict[str, int] = {}
    if _next_games:
        _set_results = formatted_results[:_next_games]
        _set_count = len(_set_results)
        _set_name = _set_team["name"]
        _set_title = (
            f"{_set_name}: next {_set_count} game{'s' if _set_count != 1 else ''}"
            if _set_count else f"{_set_name}: no upcoming games"
        )
        _set_pages = max(1, (_set_count + per_page - 1) // per_page)
        _set_offset = (page - 1) * per_page
        _set_payload = {
            "query": q, "teams": [], "event_concepts": [], "futures": [],
            "futures_families": [], "collections": [],
            "results": _set_results[_set_offset:_set_offset + per_page],
            "game_set": {
                "title": _set_title,
                "selector": {"team_id": _set_team["id"],
                             "count": _next_games, "state": "scheduled"},
            },
            "pagination": {"page": page, "per_page": per_page,
                           "total_results": _set_count, "total_pages": _set_pages,
                           "has_next": page < _set_pages, "has_prev": page > 1},
            "sports": [],
            "filters": {"sport": sport, "days_back": 0, "include_upcoming": True},
            **({"degraded": degraded} if degraded else {}),
            **({"debug_timing": {**_stage_ms, "total_ms": sum(_stage_ms.values()),
                                 "wall_ms": round((time.monotonic() - _search_wall_t0) * 1000),
                                 "parallel_ms": _parallel_stage_ms,
                                 "futures_arm_ms": _futures_arm_ms}}
               if debug_timing else {}),
        }
        _record_search_query(_set_payload, q=q, request=request, current_user=current_user)
        return _set_payload

    # Calculate pagination metadata
    total_count = total_count or 0
    # #2623: `total_results` is what the page prints as "· 16 games", so a count
    # that still includes the collapsed twins contradicts the rows beside it.
    # This is an adjustment on the page we actually looked at, not a re-count of
    # the corpus — the count query cannot see the pairing without doing the join
    # for every candidate row. It is therefore an UNDER-count of the collapse on
    # later pages, never an over-count, and it is floored at what is rendered so
    # the number can never claim fewer games than the user can see.
    #
    # #5513 folds a second population out of the same page (the twin rows the
    # dominance pass above deliberately declines), and it is the same kind of
    # adjustment for the same reason, so the two drop counts are summed rather
    # than given competing rules. Every property the paragraph above claims is
    # preserved by the sum: still an adjustment on the page we looked at, still
    # an under-count on later pages, still floored at what is rendered.
    #
    # 🔴 AND THE PAGE COUNT IS NOT THE SAME QUESTION. `total_results` is a
    # sentence about the rows ("· 16 games"); `total_pages` is a claim about
    # what the NEXT button can still reach, and the two live in different
    # spaces. The page window (`_search_games_page_window`) indexes the UNFOLDED result set
    # — folding after the limit is what keeps it there (see the fold stage
    # above) — so every page boundary is a raw-row boundary, and a page count
    # derived from the adjusted number can retire a page that still holds rows.
    #
    # Measured by CERT-2694 on the first presentation of #5513: 26 raw matches,
    # `per_page` 25, ONE twin pair on page one. The reader sees 24 rows,
    # `total_results` reads 25, `total_pages` collapses to 1, `has_next` goes
    # false — and the distinct 26th row at raw offset 25 becomes unreachable,
    # because `search/page.tsx` hides the pager entirely when `total_pages`
    # is 1. A collapse that was supposed to remove a DUPLICATE removed a GAME.
    # #2623 shipped this arithmetic and #5513 fed a second population into it;
    # the fix repairs both at once, and is the reason neither drop count may
    # reach `total_pages`.
    #
    # An empty tail page cannot be the price of this. Both stages elect — a
    # dominance pass keeps the dominant row, a twin fold keeps the survivor —
    # so a group never collapses to nothing and a raw page holding N ≥ 1 rows
    # always serves at least one. Raw reachability and non-empty pages are
    # therefore both true, not traded off.
    # 🔴 #5559: AND THE ADJUSTMENT ONLY GENERALISES WHEN THE PAGE IS THE CORPUS.
    # Everything above is true of one page. Applied to page two it is a DIFFERENT
    # subtraction from the same corpus count, so the header moves as the reader
    # pages — and because later pages fold less, it moves UPWARD. Measured on
    # production 2026-09-12, `red sox`: 61 raw rows, three groups folded on page
    # one, one on page two, none on page three, so the same query printed
    # 58 -> 60 -> 61 games. A count that grows when you press Next reads as a
    # bug whichever number is right, and it disagrees with the pager beside it,
    # which has counted raw rows since #5513.
    #
    # The rule is the one the paragraph above already states, taken literally:
    # this is an observation about the rows we actually looked at. When those
    # rows ARE all the rows (`total_pages <= 1`, i.e. the corpus fits inside
    # `per_page`), the observation is complete and the count is exact — that is
    # #2623's ship, the case where the reader can literally count the cards and
    # catch us. When they are one sample of several, the observation does not
    # generalise, so we do not extrapolate from it: the raw count stands, stable
    # on every page and equal to what the pager is built on. It over-counts by
    # the duplicates we never looked at, which is the same direction #2623
    # already accepted (an under-count of the COLLAPSE) and the only estimate
    # that does not change under paging.
    #
    # Measured with it: 3 of 8 marquee team queries paginate and all three fold
    # on page one; the other five already satisfy `total_results == rendered`
    # and are untouched by this branch.
    _raw_total_count = total_count
    total_pages = _search_games_total_pages(_raw_total_count, per_page, _bye_finals_capped)
    _page_duplicates_dropped = _fixture_duplicates_dropped + _twin_duplicates_dropped
    if _page_duplicates_dropped and total_pages <= 1:
        total_count = max(len(formatted_results), total_count - _page_duplicates_dropped)

    # #5514, and it is the SAME boundary as the line above rather than a second
    # rule that happens to look like it.
    #
    # The grouped count (`_search_sport_facets`) counts raw rows over the whole
    # matched set. The page's own tally counts SURVIVORS, because it is built
    # after `collapse_duplicate_fixtures` and `fold_twin_events` have run. Each
    # is exact in one regime and wrong in the other:
    #
    # * the set does NOT fit on the page — the page-local tally is reporting
    #   `per_page`, which is #5514's whole complaint ("MLB (24)" under "61
    #   games"). The grouped count is the only one that can see the rest of the
    #   set, and it is un-adjusted for folds for exactly the reason
    #   `total_results` is un-adjusted here: the collapse happens after the
    #   limit, so later pages' duplicates are not knowable without joining every
    #   candidate row. An under-count of the collapse, never an over-count.
    #
    # * the set DOES fit on the page — then the page IS the set, so its tally is
    #   not an approximation of the grouped count, it is the grouped count minus
    #   the duplicates the reader cannot see. #5513's
    #   `test_the_sport_count_follows_the_surviving_rows` pins this: a folded
    #   twin pair must read "MLB (1)", not "MLB (2)". Serving the page tally
    #   here keeps single-page queries byte-identical to their pre-#5514
    #   behaviour — order included — which is most queries.
    #
    # So the pills track `total_results` in both regimes by construction, and
    # neither number can drift from the other without this branch moving too.
    # #7259 — TAKEN HERE, AND THE LINE BELOW IS THE WHOLE REASON WHY.
    #
    # `_resolved_search_sport_category` needs the GROUPED tally, and two lines
    # from now a single-page query throws it away. That nulling is a DISPLAY
    # decision — "serve the page-local tally so single-page queries stay
    # byte-identical to their pre-#5514 behaviour" — not a statement that the
    # sport is unknown; on a one-page query the two tallies are the same numbers
    # by definition, since every matched row is on the page.
    #
    # 🪤 Derived after it (at the futures stage, where it is consumed) the guard
    # reads None on every query returning <= `per_page` games and is INERT on
    # most of the population it exists for — `astros` itself only escapes because
    # 39 games happen to spill onto a second page. It would have passed its own
    # specimen and done nothing for the class, which is the worst of both.
    _resolved_sport_category = _resolved_search_sport_category(sport_facets)
    if total_pages <= 1:
        sport_facets = None


    # LAT-P005/#1494: futures is NOT "non-essential enrichment" — that
    # classification (LAT-P002's) is what got this reverted.
    #
    # For a large class of queries the futures market IS the answer: "masters
    # winner", "nba champion", "us recession 2026" have no event to return, only a
    # market. Dropping this stage does not produce a slower answer, it produces a
    # WRONG one — HTTP 200, zero results, and a `degraded` key the caller has to
    # know to read. Post-deploy that read as "no matches" to everyone who looked,
    # including the Integrator, and it survived a full deploy verification.
    #
    # So the stage is re-armed with the deadline actually REMAINING (a fixed 4s
    # constant is what killed it: the futures query legitimately costs more than
    # the events query), and a timeout here is logged at ERROR — it is a recall
    # incident, not routine shedding.
    _pf_result: Optional[_ParallelFuturesResult] = None
    if _parallel_futures_task is not None:
        try:
            _pf_result = await _parallel_futures_task
        except Exception:  # noqa: BLE001 — fall back cleanly to serial execution
            logger.exception("search parallel futures failed; running serial fallback")
            _pf_result = None
    if _pf_result is not None and _pf_result.stage_ms:
        _parallel_stage_ms.update(_pf_result.stage_ms)

    _futures_outcome_arm = "not_reached"
    _futures_split_report: dict = {"state": "not_reached"}
    _futures_spare_rows: list = []
    if _pf_result is not None and _pf_result.phase_a_done:
        futures_markets_raw = list(_pf_result.futures_markets_raw)
        _futures_spare_rows = list(_pf_result.futures_spare_rows)
        _futures_outcome_arm = _pf_result.futures_outcome_arm
        _futures_split_report = dict(_pf_result.futures_split_report)
        _futures_arm_ms.update(_pf_result.futures_arm_ms)
        degraded.extend(_pf_result.degraded_items)
    else:
        await _apply_search_statement_timeout(db, _deadline)
        # LAT-P111: "not reached" is its own state and is never coerced to "skipped".
        # A stage that never ran and a stage that ran and skipped the arm are
        # different facts (gotcha #53).
        # #10024: the split arms' state, beside the outcome arm's (gotcha #53).
        # #8704: tier<=1 rows ranked 21-60, fetched by the window's own statement.
        # See `_futures_refill_in_hand` for when they ARE the collapse refill.
        if time.monotonic() > _deadline:
            logger.error(
                "search deadline exceeded before futures for %r — returning an answer "
                "with the primary result class MISSING", _log_safe(q)
            )
            futures_markets_raw = []
            degraded.append("futures")
        else:
            try:
                # Through the module, not a name bound here at import: whoever swaps
                # `events._fetch_futures_window` (a test, a mutation run) swaps this call.
                (
                    futures_markets_raw,
                    _futures_outcome_arm,
                ) = await _events_module._fetch_futures_window(
                    db,
                    _futures_window_query,
                    _futures_candidates_in,
                    _futures_tier1_arms,
                    futures_outcome_match,
                    _deadline,
                    tier1_limit=_SEARCH_FUTURES_WINDOW + _SEARCH_FUTURES_REFILL,
                    split_arms=_futures_split_arms,
                    split_report=_futures_split_report,
                    arm_ms=_futures_arm_ms,
                    slice_query=_futures_slice_query,
                    row_is_traded=_futures_row_is_traded,
                )
                _futures_spare_rows = futures_markets_raw[_SEARCH_FUTURES_WINDOW:]
                futures_markets_raw = futures_markets_raw[:_SEARCH_FUTURES_WINDOW]
            except Exception as exc:  # noqa: BLE001
                if not _is_query_timeout(exc):
                    raise
                logger.error(
                    "search futures TIMED OUT for %r — this is a recall failure, not "
                    "load shedding: the answer is now missing its primary result class",
                    _log_safe(q),
                )
                await _recover_search_session(db, _deadline)
                futures_markets_raw = []
                degraded.append("futures")
        _sb_serial_tok = _super_bowl_search_report.set(_sb_report_dict)
        try:
            futures_markets_raw = await _route_super_bowl_search(
                db, futures_markets_raw, q, _deadline
            )
        finally:
            _super_bowl_search_report.reset(_sb_serial_tok)
    _mark("futures")

    # #7355: the teams stage runs HERE, between the futures window and its
    # re-rank, because the re-rank now reads which sports the matched teams play
    # (`_team_evidence_sport_categories`). It was the same query further down;
    # moving it adds none. A shed teams stage disarms that signal (no rows).
    # Search teams — FTS-gated (see _build_team_search_filter): the dedicated Teams
    # surface must be a genuine token match, not a substring-ILIKE artifact. A
    # low-confidence trigram "did you mean" is deliberately NOT injected here (it
    # produced "Spain" for "spacex"); the correction still drives the events
    # fallback + the top-level did_you_mean field. Fetch a wider candidate set (25)
    # so the marquee tie-break has the real contenders before the 5-row cap.
    # #4126: `_team_search_rank`, not `_search_rank` — the prefix arm this query
    # now recalls scores 0.0 against the whole-lexeme tsquery, so ranking it with
    # the old expression would recall the Yankees for `yank` and then sort them
    # by name. Identical expression when the query has no usable prefix token.
    # The teams arm, on the SUBJECT (#5688). This is the arm the measurement
    # above shows going 1 -> 0 and 2 -> 0: the filter is an AND over the terms
    # and no team owns a name containing "today", so the reader's own team
    # vanished from the page they went to find it on.
    team_search_q = _search_team_rows_q(_roster_team_ids)
    # LAT-P002/#1494 (1e): teams is a non-essential stage too.
    if _early_team_rows is not None and not _roster_team_ids:
        # #8697: the evidence read above WAS this statement (no roster ids), so
        # its rows are this stage's rows — read once. A shed evidence read left
        # [] and already marked `teams` degraded.
        _team_result_rows = _early_team_rows
    elif time.monotonic() > _deadline:
        # #7355: the query text stays out of this line. The stage moved in this
        # change, and CodeQL (py/log-injection) reads a moved `%r, q` as new;
        # the length is enough to tell a long query from a short one.
        logger.warning(
            "search deadline exceeded before teams (query length %d)", len(q)
        )
        _team_result_rows = []
        degraded.append("teams")
    else:
        # #7355: a SAVEPOINT, because this stage now runs while the futures
        # rows are live and read afterwards — a session `rollback()` on its shed
        # path would expire them and 500 the request (the refill lane's reason).
        _teams_savepoint = await db.begin_nested()
        try:
            team_search_result = await db.execute(team_search_q)
            _team_result_rows = team_search_result.all()
        except Exception as exc:  # noqa: BLE001
            await _teams_savepoint.rollback()
            if not _is_query_timeout(exc):
                raise
            logger.warning("search teams timed out (query length %d)", len(q))
            await _apply_search_statement_timeout(db, _deadline)
            _team_result_rows = []
            degraded.append("teams")
        else:
            await _teams_savepoint.commit()
    _mark("teams")
    # #9987: a sport only a minor club holds is no club's sport once a marquee
    # club matched (`lakers`: Växjö's hockey stops carrying a Swiss game onto
    # the Lakers card). Every reader of this set below is the futures list or
    # the ANSWERS card; the games list reads its own evidence above.
    _team_sport_categories = _team_evidence_sport_categories(
        _team_result_rows, _SEARCH_TEAM_WINDOW
    )
    _team_sport_categories = _marquee_club_sport_categories(
        _team_sport_categories, _team_result_rows
    )

    # Re-rank FIRST (name-match priority + volume + wrong-league), THEN dedup —
    # so dedup keeps the volume-winning representative per key. (Dedup-then-rerank
    # let dedup keep the highest-ts_rank variant — e.g. the 820-vol "English
    # Premier League Champion" over the 16M-vol "…Winner?" — which then lost the
    # volume sort to lacrosse.) #993
    # #7259. `_resolved_sport_category` was bound far above, before the pill
    # tally is discarded for single-page queries — see the trap note at its
    # assignment. Resolved once, so this window and its refill below are
    # partitioned on the same answer.
    reranked_futures = _rerank_search_futures(
        futures_markets_raw, expanded, _resolved_sport_category,
        _team_sport_categories, raw_query=q,
    )
    seen_search_keys: set[str] = set()
    # #8378/#8410: question key -> (venue, person-series) kept, so a second venue's copy of a question
    # already on the page is dropped even when the two classified to different
    # tiers. See `_is_repeat_of_a_kept_question`.
    kept_sources_by_question: dict[str, set] = {}
    # #8843: (venue, title, listed names) of every kept row, for the paraphrase arm.
    kept_boards: list = []
    # #8628 r2: rows past a fixture's cap are SUNK below every other row and do
    # not count toward a full page, so the refill below can bring in another
    # question. See `_is_over_match_cap`.
    _query_words = frozenset(_SEARCH_WORD.findall(_q_identity.lower()))
    _match_counts: dict[str, int] = {}
    _over_match_cap_ids: set[int] = set()
    deduped_futures = []
    for m in reranked_futures:
        if not _admit_search_future(
            m, seen_search_keys, kept_sources_by_question, kept_boards
        ):
            continue
        if _is_over_match_cap(m, _match_counts, _query_words):
            _over_match_cap_ids.add(m.id)
        deduped_futures.append(m)

    # LAT-P038/#1769 (defect 1b): dedup runs AFTER the LIMIT, so a collapsing
    # key SHRINKS the page instead of merging within it — the 20-row window is
    # consumed, the survivors are fewer than the page holds, and the eligible
    # markets at rank 21+ are never consulted. `president` was left holding one
    # row with 441 more waiting below the cut.
    #
    # Fixing the dedup KEY removes today's cause; this removes the failure MODE.
    # A future coarse key — a new taxonomy field, a normalization that merges
    # too hard — would otherwise silently starve the page again, and the recall
    # gate cannot see it (that is Item 2's `bucket_collapse` verdict).
    #
    # DELIBERATELY NOT A WIDER `LIMIT`. The futures stage's cost is #1731's open
    # subject and the outcome arm is 69% of its blocks, so paying for 40 more
    # rows on every search to protect against a case that no longer happens is a
    # latency change wearing a recall fix's clothes. This pays only when the
    # collapse is OBSERVED: the window came back saturated AND dedup could not
    # fill the page. Measured over the 46-query gold set on the fixed key, it
    # fires **0 times** — every saturated window now yields a full page of 10.
    #
    # One refill, never a loop, and never at the cost of a late answer: if the
    # deadline is spent the short page ships as-is. A timeout here leaves the
    # already-good page alone rather than degrading the whole stage.
    #
    # #7355 r2: a row `_demote_teamless_sport` sank does not fill the page either.
    # `kings` on production 2026-09-25: the window was twenty Honor of Kings rows
    # (their names repeat "king", so they out-rank every club market on
    # `ts_rank_cd`), the demotion had nothing to sink them BELOW, and the card
    # was all esports while 17 Kings hockey and 4 Kings basketball markets sat at
    # ranks 21-60. So the collapse test counts ANSWER rows — rows that are not
    # teamless — and the refilled page is re-partitioned so the refill's club
    # rows land above the window's sunk ones. With the evidence disarmed every
    # row is an answer row, and this gate is byte-for-byte the old one.
    _answer_rows = sum(
        1 for m in deduped_futures
        if not _is_teamless_sport(m, _team_sport_categories)
    )
    _futures_refill_source = "not_fired"
    if (
        _answer_rows < _SEARCH_FUTURES_PAGE
        and len(futures_markets_raw) >= _SEARCH_FUTURES_WINDOW
        and time.monotonic() < _deadline
    ):
        logger.warning(
            "search futures bucket COLLAPSED (query length %d) — %d rows deduped "
            "to %d (%d answer rows); refilling from rank %d",
            len(q), len(futures_markets_raw), len(deduped_futures), _answer_rows,
            _SEARCH_FUTURES_WINDOW,
        )
        # #8628 r2: the gate above counts an over-cap row as an answer, so the
        # cap never FIRES a refill that would not have run — the refill costs
        # 2.4-4.0 s on `united` (production `dda40b8b`, 2026-09-25) against
        # 3 ms on `city`, where it does not fire. Once it has run, its rows are
        # already fetched, so from here the count is of rows that can lead the
        # page and the loop below reads further into them instead of stopping
        # on a fixture's sunk rows.
        _answer_rows -= sum(
            1 for m in deduped_futures
            if m.id in _over_match_cap_ids
            and not _is_teamless_sport(m, _team_sport_categories)
        )
        # #8704: the rows this would fetch may already be in hand. `united` on
        # production 2026-09-25 read `futures_outcome_arm: skipped` and then spent
        # 4-12 s here, because the query below is the FULL arm set — it re-ranks
        # every candidate and pays the outcome arm the window had just proved it
        # could skip. When the window's statement already returned ranks 21-60
        # (see `_futures_refill_in_hand` for when that is exact), use them.
        refill_rows = _futures_refill_in_hand(
            _futures_outcome_arm,
            _futures_spare_rows,
            _futures_row_is_traded,
        )
        _futures_refill_source = "window" if refill_rows is not None else "query"
        if refill_rows is None:
            if (
                _pf_result is not None
                and _pf_result.prefetched_refill_rows is not None
            ):
                refill_rows = list(_pf_result.prefetched_refill_rows)
            elif _pf_result is not None and _pf_result.refill_degraded:
                degraded.append("futures_refill")
                refill_rows = []
            else:
                await _apply_search_statement_timeout(db, _deadline)
                # A SAVEPOINT, for the same reason the headline lane below has one
                # (LAT-P255/#3731). This lane also runs while `deduped_futures` is live
                # and read afterwards by `_formatted_by_id`, so a session `rollback()`
                # on its shed path would expire those rows and 500 the request exactly
                # as the headline lane did on production. It is fixed here on the
                # evidence of the sibling rather than waiting for its own outage: the two
                # lanes hold the same rows across the same kind of failure, and the only
                # reason this one has not been seen is that a paged re-read of a query
                # that already ran is far cheaper than an unselective regex.
                #
                # No bound of its own: unlike the headline lane this is the SAME query
                # already executed once, one page further in, so the request deadline is
                # the right budget for it and a second constant would be a number with no
                # measurement behind it.
                _refill_savepoint = await db.begin_nested()
                try:
                    refill_result = await db.execute(
                        futures_query.offset(_SEARCH_FUTURES_WINDOW).limit(
                            _SEARCH_FUTURES_REFILL
                        )
                    )
                    refill_rows = refill_result.scalars().unique().all()
                except Exception as exc:  # noqa: BLE001
                    await _refill_savepoint.rollback()
                    if not _is_query_timeout(exc):
                        raise
                    # #8704: the query text stays out of this line — the block moved
                    # under the in-hand check, and CodeQL (py/log-injection) reads a
                    # moved `%r, q` as new (#7355's teams line, same reason).
                    logger.error(
                        "search futures REFILL timed out (query length %d) — "
                        "shipping the short page rather than nothing", len(q)
                    )
                    # AND SAY SO, FOR THE REASON THE HEADLINE LANE BELOW SAYS IT (#7243).
                    #
                    # This lane runs ONLY when the bucket already collapsed — the gate
                    # above is "the window came back saturated AND dedup could not fill
                    # the page" — so by the time this handler runs the page is KNOWN
                    # short and this query was the one thing that could have filled it.
                    # The log line says exactly that ("shipping the short page"). Without
                    # the mark, LAT-P007's rule at the cache write below does not fire and
                    # that short page is written to the response cache and served to every
                    # reader of the term for the full SEARCH_RESPONSE_TTL_SECONDS.
                    #
                    # 🔴 THIS CORRECTS MY OWN CLAIM ON THE SIBLING FIX. `d45510b58`'s
                    # comment below states the headline lane "was the only shed path in
                    # the handler that never joined `degraded`". That was wrong: this
                    # handler is a second one, and it was missed because the census that
                    # produced the claim walked the paths that mark and not the paths that
                    # shed. The two are mutually exclusive and so never co-occur — a
                    # `futures` shed empties `futures_markets_raw`, which fails this
                    # lane's own `>= _SEARCH_FUTURES_WINDOW` gate — which is precisely why
                    # no observation of one could ever reveal the other.
                    #
                    # #3399's LOOP CANNOT FORM HERE, and the reason is structural rather
                    # than measured: unlike the headline lane this arm has NO bound of its
                    # own (see the note above — it is the same query one page further in,
                    # so the request deadline is the right budget). Shedding therefore
                    # requires burning the full 20,000 ms deadline, so it cannot be the
                    # deterministic every-time shed that made four typeahead head terms
                    # permanently uncacheable under LAT-P241. A term that reaches this
                    # handler has a far larger problem than its cache entry.
                    degraded.append("futures_refill")
                    # The savepoint rollback restored the transaction; re-arm the
                    # statement timeout for the stages that follow and leave the
                    # session — and the futures rows it holds — alone.
                    await _apply_search_statement_timeout(db, _deadline)
                    refill_rows = []
                else:
                    await _refill_savepoint.commit()
        for m in _rerank_search_futures(
            refill_rows, expanded, _resolved_sport_category,
            _team_sport_categories, raw_query=q,
        ):
            if not _admit_search_future(
                m, seen_search_keys, kept_sources_by_question, kept_boards
            ):
                continue
            if _is_over_match_cap(m, _match_counts, _query_words):
                _over_match_cap_ids.add(m.id)
            deduped_futures.append(m)
            if (
                not _is_teamless_sport(m, _team_sport_categories)
                and m.id not in _over_match_cap_ids
            ):
                _answer_rows += 1
            if _answer_rows >= _SEARCH_FUTURES_PAGE:
                break
        # #7355 r2: window and refill were each partitioned on their own; one
        # stable pass over the joined list puts every club row above every sunk
        # row. A no-op when the evidence is disarmed or nothing was sunk.
        deduped_futures = _demote_teamless_sport(
            deduped_futures, _team_sport_categories
        )

    # #9724 r2: before paying for outcome-only rows, read the name matches the
    # window statement already returned past rank 20. No query. Counted fresh, for
    # the same reason as the arm below. See `_sunk_slot_spare_rows`.
    _spare_answer_rows = sum(
        1 for m in deduped_futures
        if m.id not in _over_match_cap_ids
        and not _is_teamless_sport(m, _team_sport_categories)
    )
    _spare_for_sunk = _sunk_slot_spare_rows(
        _futures_outcome_arm,
        _futures_spare_rows,
        _over_match_cap_ids,
        _spare_answer_rows,
        _futures_refill_source,
        _futures_row_is_traded,
    )
    if _spare_for_sunk:
        _futures_refill_source = "spare"
        _deduped_ids = {m.id for m in deduped_futures}
        for m in _rerank_search_futures(
            _spare_for_sunk, expanded, _resolved_sport_category,
            _team_sport_categories, raw_query=q,
        ):
            if m.id in _deduped_ids or not _admit_search_future(
                m, seen_search_keys, kept_sources_by_question, kept_boards
            ):
                continue
            if _is_over_match_cap(m, _match_counts, _query_words):
                _over_match_cap_ids.add(m.id)
            deduped_futures.append(m)
            if (
                not _is_teamless_sport(m, _team_sport_categories)
                and m.id not in _over_match_cap_ids
            ):
                _spare_answer_rows += 1
            if _spare_answer_rows >= _SEARCH_FUTURES_PAGE:
                break

    # #9597: a sunk row that would be SHIPPED is a slot the name matches gave
    # back, and the outcome-only rows the window skipped are what it owes. Counted
    # fresh, because the window path above counts an over-cap row as an answer.
    # The rows join the list and the sink below puts them above every sunk row.
    _futures_sunk_slot_arm = "not_fired"
    if _needs_sunk_slot_outcome_arm(
        _futures_outcome_arm,
        sum(
            1 for m in deduped_futures
            if m.id not in _over_match_cap_ids
            and not _is_teamless_sport(m, _team_sport_categories)
        ),
        _over_match_cap_ids,
    ):
        _sunk_slot_rows, _futures_sunk_slot_arm = await _fetch_sunk_slot_outcome_rows(
            db,
            _futures_window_query,
            _futures_tier1_arms,
            futures_outcome_match,
            _deadline,
        )
        _deduped_ids = {m.id for m in deduped_futures}
        for m in _rerank_search_futures(
            _sunk_slot_rows, expanded, _resolved_sport_category,
            _team_sport_categories, raw_query=q,
        ):
            if m.id in _deduped_ids or not _admit_search_future(
                m, seen_search_keys, kept_sources_by_question, kept_boards
            ):
                continue
            if _is_over_match_cap(m, _match_counts, _query_words):
                _over_match_cap_ids.add(m.id)
            deduped_futures.append(m)

    # #8628 r2: sink the over-cap rows, on EITHER path — the window alone can
    # hold them. Then the teamless pass again, so a nickname cousin still sits
    # below a real match's third row. Both partitions are stable; with nothing
    # over a cap this is skipped and the list is untouched.
    if _over_match_cap_ids:
        deduped_futures = _demote_teamless_sport(
            _sink_over_match_cap(deduped_futures, _over_match_cap_ids),
            _team_sport_categories,
        )

    # THE STAGE BOUNDARY, AND IT IS HERE BECAUSE THE OLD ONE MEASURED TWO LANES.
    #
    # Until this line, `_mark("futures")` above and `_mark("headline_contenders")`
    # below bracketed EVERYTHING between them: the re-rank, the dedup, the
    # unbounded REFILL query, this withdrawal filter, and only then the bounded
    # headline lane. So `headline_contenders` was never that lane's cost — it was
    # the sum of two DB lanes with different budgets (the refill runs against the
    # 20,000 ms request deadline, the headline lane against its own 2,000 ms
    # bound), and reading it as one is what a stage clock is for.
    #
    # MEASURED COST OF NOT HAVING IT, #7243's after-check on release `ea8438fe`:
    # 35 reads of `q=red&debug_timing=1` came back 7/7 marked on the shed reads
    # and 28/28 unmarked on the completing ones — clean — EXCEPT one 2,004 ms read
    # that did not mark. That row reads as a missed shed against a "≥2,000 ms
    # marks" criterion and cost 20 extra samples to clear by hand. It was not a
    # miss: a real shed costs the 2,000 ms bound PLUS the savepoint rollback and
    # the timeout re-arm and therefore lands at 2,018-2,037 ms, while a merely
    # slow COMPLETING stage can sit just under the bound and is correctly cached.
    # With the two lanes split, that row is self-explaining instead of an
    # anomaly, and the honest criterion — every SHED marks, no COMPLETING read
    # marks — is readable straight off the stage clock.
    #
    # #8375 moved this mark up past the #6327 filter below. The filter is pure
    # Python over rows already in memory, and the container read that now sits
    # between them is a DB lane with its own clock (`futures_containers`).
    _mark("futures_refill")

    # #11933: start the first title composition while the independent container
    # and headline reads run. It already owns a separate session and single-flight
    # task. Keep the handle even if it finishes without a cached verdict, so this
    # request never starts that same read twice.
    _title_started = _prime_search_verified_title(db, deduped_futures, _deadline)

    # #8375: a Polymarket game CONTAINER is not a market. It is the game's event
    # row, and its "outcomes" are copies of its own sub-markets' lead legs, so
    # `q=falcons packers` answered "Falcons vs. Packers · O/U 24.5 95%". The game
    # is already the GAMES result and every sub-market is its own row, so nothing
    # is lost by withholding it. The ids are read here, between the refill mark and
    # the #6327 filter, so the read has its own stage clock and both reader lists
    # below (the flat bucket and the families) exclude them in the SAME
    # comprehension that withdraws the answerless cards: filter-then-slice, so
    # rank 11 takes the slot, and no third copy of the #6327 predicate.
    _pf_container_ids = (
        set(_pf_result.container_parent_ids)
        if _pf_result is not None and _pf_result.container_parent_ids is not None
        else None
    )
    _pf_container_checked = (
        _pf_result.container_checked_ids
        if _pf_container_ids is not None
        else None
    )
    _container_parent_ids = await _search_container_parent_ids(
        db,
        deduped_futures,
        _deadline,
        precomputed_parent_ids=_pf_container_ids,
        checked_ids=_pf_container_checked,
    )
    _mark("futures_containers")

    # #6327: withdraw the cards that can only draw dashes. The builder empties
    # their ladder (see its note); this is what stops the empty-laddered card
    # itself reaching the reader, on the surface where the defect was measured.
    #
    # FILTER-THEN-SLICE, so a real market from rank 11 takes the withdrawn row's
    # slot instead of the page simply getting shorter — the withdrawal costs the
    # reader no answer it would otherwise have had.
    #
    # `deduped_futures` is deliberately left WHOLE. It also drives the event
    # CONCEPT derivation below, and an unpriced winner field is still a real
    # tournament: the specimen ("WTA Guadalajara Winner") is exactly the tennis
    # winner-field shape that resolves to a tournament page. Filtering the
    # shared list would have deleted a legitimate destination to fix a card.
    #
    # `_deduped_page` is the page as it stood BEFORE this filter — byte-for-byte
    # the old `futures_markets`. TWO decisions below are deliberately still made
    # on it, and both would be wrong on the filtered page:
    #
    #   1. THE HEADLINE-CONTENDER GATE. It asks a RANKING question — "did name
    #      matches saturate the window, so the outcome-only arm never ran" — which
    #      is a property of what the page was composed from, not of what a later
    #      suppression left on it. Read the filtered page instead and a page whose
    #      every row is withdrawn is EMPTY, `and <page>` short-circuits falsy, and
    #      the one lane that could have refilled it with a priced tier-1 market
    #      never runs: the reader goes from ten dashes-only cards to nothing at
    #      all. Promotion itself still operates on the SHIPPED page, and a
    #      contender is priced by its own query (`current_probability >=
    #      MIN_CONTENDER_PROBABILITY`), so the lane can never put a dashes-only
    #      card back on the page this filter just cleared.
    #   2. THE `bucket_collapse` VERDICT — see its own note below.
    #
    # #3412 widened WHAT is withdrawn, not HOW: `_futures_card_has_no_answer` is
    # the #6327 predicate unioned with the no-outcome-rows population it fenced
    # out as unmeasured. Every note above — filter-then-slice, `deduped_futures`
    # left whole for concept derivation, `_deduped_page` for the two decisions
    # that must see the unfiltered page — is unchanged and load-bearing for both.
    _deduped_page = deduped_futures[:_SEARCH_FUTURES_PAGE]
    # #6993's refusal set per market — see the note where the formatter map is
    # built below. Asked HERE, before the filter, since #8661: a board whose
    # every priced leg is refused is withdrawn by `_futures_card_has_no_answer`,
    # and it must be withdrawn BEFORE the slice so the page refills (#6327's
    # filter-then-slice rule). Same markets the map below always asked about,
    # so this moves the queries earlier and adds none.
    # #10028: a refusal check that times out withholds instead of 500ing, and
    # lands here so the answer is marked degraded and never cached.
    _withheld_shed: list = []
    _prefetched_withheld: dict[int, set[int]] = (
        dict(_pf_result.withheld_by_market)
        if _pf_result is not None and _pf_result.withheld_by_market is not None
        else {}
    )
    if _pf_result is not None and _pf_result.withheld_shed:
        _withheld_shed.extend(_pf_result.withheld_shed)
    _missing_withheld_1 = [
        m for m in deduped_futures if m.id not in _prefetched_withheld
    ]
    if _missing_withheld_1 and _can_batch_search_withheld_prices():
        _prefetched_withheld.update(
            await _batch_search_withheld_prices(
                db, _missing_withheld_1, _withheld_shed
            )
        )
    _withheld_by_market = {
        m.id: (
            _prefetched_withheld[m.id]
            if m.id in _prefetched_withheld
            else await _search_withheld_price_ids(db, m, _withheld_shed)
        )
        for m in deduped_futures
    }
    # #8734: the events this response serves. A game's own winner market is left
    # out of both reader lists when its game is among them (see
    # `_answers_a_served_game_card`). Same filter-then-slice as the two
    # exclusions above it, so the next market takes the slot. Read off the
    # formatted dicts, not the ORM rows: a stage between here and the event page
    # may have rolled the session back, and an expired row's `id` would try to
    # refresh (gotcha #6).
    _served_event_ids = {r.get("id") for r in formatted_results} - {None}
    futures_markets = [
        m for m in deduped_futures if not _futures_card_has_no_answer(
            m, _withheld_by_market.get(m.id)
        )
        and m.id not in _container_parent_ids  # #8375
        and not _answers_a_served_game_card(m, _served_event_ids)  # #8734
    ]
    # #8851: one question, one row — filter-then-slice; families reuse the ids.
    _same_question_folded_ids = _search_same_question_folded_ids(
        futures_markets, _withheld_by_market
    )
    _surviving_futures = [
        m for m in futures_markets if m.id not in _same_question_folded_ids
    ]
    # #14658: fold container_member single-date markets when their same-group
    # `field` ladder is listed in the same results (filter-then-slice).
    _ladder_page, _ladder_member_folded_ids = (
        _select_search_futures_page_with_ladder_fold(
            _surviving_futures, page_size=_SEARCH_FUTURES_PAGE
        )
    )
    futures_markets = [
        m for m in _ladder_page
    ][:_SEARCH_FUTURES_PAGE]  # flat list (unchanged shape)

    # UX-P259/#2579: the tournament a player can win is reachable by their name.
    #
    # `Alcaraz` returned 10 futures mid-US-Open and NONE was a US Open winner
    # market. The cause is this route's own ORDER BY: `_futures_name_tier` is
    # absolute, so all 41 open name matches outrank every outcome-only row and
    # fill the 20-row window before `market_tier` — the QUALITY prior, third key —
    # is ever consulted. `_fetch_futures_window` makes it literal: with the tier<=1
    # arms saturating the window it SKIPS the outcome arm, so for `Alcaraz` that
    # arm never runs. Mahomes is the control that proves it is arithmetic and not
    # tennis: 4 name matches, 6 slots spare, and his outcome-only markets DO
    # surface today.
    #
    # This is the fix LAT-P032 (#1732) predicted and deliberately left for its own
    # gate — "tier separation is not enforced at the page boundary — a RANKING
    # fix, not a recall one. Verify that before deleting anything." Verified on the
    # live corpus; the measurement is in `search_headline_contender`.
    #
    # NOT A WIDER `LIMIT`, for LAT-P038's stated reason: paying on every search to
    # protect a case that mostly does not happen is a latency change wearing a
    # recall fix's clothes. It pays only when the defect is OBSERVED — the window
    # came back saturated AND every row that survived to the page is a name match,
    # which is exactly the state in which an outcome-only row cannot have reached
    # it. A narrow query never saturates the window and never runs this.
    #
    # MEASURED cost when it does run (production EXPLAIN ANALYZE, two passes each,
    # quoting BLOCKS because wall-clock varied ~2x while blocks did not):
    #     Alcaraz    38.3 / 6.4ms    1,172 / 1,166 shared blocks, 0 read
    #     Sabalenka  14.7 / 9.2ms    1,286 / 1,280
    #     Mahomes     6.5 / 6.6ms      828 /   828
    # Bounded because tier 1 + open is 15,875 markets holding 91,822 outcomes —
    # 2.3% of the 3.9M-row table. For scale, #1732 measured the general outcome arm
    # at 7,384 blocks, 69% of everything that query touched.
    _headline_patterns = contender_patterns(expanded)
    _headline_promoted = 0
    # #6327: `_deduped_page`, not `futures_markets` — the gate reads the page as
    # dedup produced it, so this lane's firing condition is unchanged by the price
    # filter. Full reasoning at `_deduped_page`'s definition above.
    _headline_absent_arm = bool(
        len(futures_markets_raw) >= _SEARCH_FUTURES_WINDOW
        and _deduped_page
        and all(_query_name_match(m, expanded) for m in _deduped_page)
    )
    # #9587 — THE HOIST ARM. The gate above fires only when the contender cannot
    # be on the page; when it IS on the page it kept the reranker's slot. On the
    # first day of MLB's postseason `cubs` served `MLB World Series Champion
    # 2026` at row 7 behind six game props while `yankees` (market absent, lane
    # fired) had it at row 0. So when the SHIPPED page holds a tier-1
    # outcome-only row below row 0, the same statement runs restricted to those
    # ids: same rule, same bound, same savepoint and shed path, and it can only
    # REORDER the page — every id it may return is already on it, and
    # `promote_headline_contenders` hoists the page's own row. `futures_markets`,
    # not `_deduped_page`: a row the price filter withdrew is not on the page,
    # and handing it to the promoter would put it back.
    _headline_hoist_ids = (
        []
        if _headline_absent_arm or not _headline_patterns
        else on_page_contender_candidates(
            futures_markets, lambda m: _query_name_match(m, expanded)
        )
    )
    # Resolved ONCE and reused. Calling the helper in the condition and again for
    # the value would read the clock twice, and the two reads can disagree across
    # the stage floor — the gate passes, the value comes back `None`, and the
    # arming line raises `TypeError` on the rarest request in the system.
    _headline_bound_ms = _search_headline_bound_ms(_deadline)
    if (
        _headline_patterns
        and (_headline_absent_arm or _headline_hoist_ids)
        and _headline_bound_ms is not None
    ):
        # THE LANE'S OWN BOUND, not the request's remainder — see
        # `_SEARCH_HEADLINE_ARM_TIMEOUT_MS` for the production measurement that
        # made this necessary. Armed BEFORE the savepoint on purpose: `SET LOCAL`
        # issued inside a subtransaction is reverted by its rollback, so arming
        # it inside would leave the recovery path re-arming a timeout that had
        # already vanished.
        try:
            await db.execute(
                text(f"SET LOCAL statement_timeout = {int(_headline_bound_ms)}")
            )
        except Exception as exc:  # noqa: BLE001 — never fail the page on the guard
            logger.warning("search headline bound not applied: %s", exc)
        # 🔴 A SAVEPOINT, AND THE SAVEPOINT IS THE FIX (LAT-P255/#3731).
        #
        # This lane runs while LIVE ORM ROWS are held: `deduped_futures` and
        # `futures_markets` were materialised above and are read again below, at
        # the `_formatted_by_id` dict comprehension.
        #
        # The old recovery here was `_recover_search_session`, i.e. a session
        # `rollback()`. That call is correct for the stages that hold nothing and
        # CATASTROPHIC here: an async rollback EXPIRES every ORM object in the
        # session (gotcha #6 — `expire_on_commit=False` does not prevent it), so
        # the very next attribute read below — `m.id` in `_formatted_by_id` —
        # tried to lazy-refresh an expired row from inside a sync greenlet
        # context and raised `MissingGreenlet`. The user got an HTTP 500.
        #
        # MEASURED, production 2026-09-06: `GET /api/events/search?q=Red Sox`
        # returned 500 at 20.28s, reproduced 2/2, as did `Boston Red Sox` and
        # `Red`. The dyno log carries both halves 70 ms apart —
        #
        #     23:38:16.412 WARNING search headline-contender lane timed out for
        #                  'Boston Red Sox' — shipping the page unchanged
        #     23:38:16.426 INFO    GET /api/events/search?q=Boston%20Red%20Sox
        #                          500 Internal Server Error
        #
        # — so the lane that logs "shipping the page unchanged" is the lane that
        # ships a 500. Sentry BAINLUCK-16P. This is #3394 exactly, one endpoint
        # over: that fix landed on `/typeahead` and the identical lane here was
        # left alone, which is why the same query broke the same way the day
        # after it was declared fixed.
        #
        # A SAVEPOINT rolls back only this statement. Nothing outside it was
        # modified (this lane is read-only), so SQLAlchemy expires nothing and
        # the futures rows survive intact.
        #
        # AWAITED, not `async with`. `AsyncSession.begin_nested()` supports both,
        # and only this form survives contact with the route's own test doubles:
        # a session mocked as `AsyncMock` returns a COROUTINE from every method,
        # and a coroutine is not an async context manager (#3394 measured 56
        # existing tests broken by the `async with` spelling, with the production
        # path correct in both).
        # #10230 r2: the absent arm also reads traded contenders below tier 1
        # when the window's cut can have dropped one (the hoist arm reads only
        # rows already on the page, so it never needs to).
        _headline_any_tier = _headline_absent_arm and _window_cut_contender_armed(
            futures_markets, futures_markets_raw, _SEARCH_FUTURES_WINDOW, expanded
        )
        _headline_savepoint = await db.begin_nested()
        try:
            _headline_statement = _headline_contender_statement(
                _headline_patterns,
                _futures_open_now,
                limit=_SEARCH_FUTURES_PAGE,
                options=(
                    selectinload(FuturesMarket.sport),
                    selectinload(FuturesMarket.outcomes),
                ),
                any_tier=_headline_any_tier,
                hoist_ids=_headline_hoist_ids or None,
            )
            if _headline_hoist_ids:
                # #9587: the hoist arm may only answer about rows already shipped.
                _headline_statement = _headline_statement.where(
                    FuturesMarket.id.in_(_headline_hoist_ids)
                )
            _headline_result = await db.execute(_headline_statement)
            _headline_rows = _headline_result.scalars().unique().all()
        except Exception as exc:  # noqa: BLE001
            # THE SAVEPOINT ROLLBACK, and it comes before the re-raise decision
            # on purpose: an unclassified exception leaves the request to fail,
            # but it must not also leave an open savepoint behind it.
            await _headline_savepoint.rollback()
            if not _is_query_timeout(exc):
                raise
            # A bonus lane must never cost the page it was meant to improve.
            logger.warning(
                "search headline-contender lane timed out for %r — shipping the "
                "page unchanged", _log_safe(q)
            )
            # AND SAY SO, OR THE THIN PAGE IS THE ONE EVERY READER GETS (#7243's
            # residual tail). LAT-P007's rule is stated at the cache write below:
            # a degraded answer is never cached, because pinning an incomplete
            # body for the full `SEARCH_RESPONSE_TTL_SECONDS` — 180 s by ruling
            # D81 — turns one slow moment into a sticky wrong answer.
            # (#4437 (b), AMENDED: a shed of THIS lane alone is now written for
            # `SEARCH_THIN_RESPONSE_TTL_SECONDS` when the page has content —
            # `chi` sheds it on every build, so never caching it cost every
            # repeat a full build. 30 s, not 180 s; see
            # `SEARCH_CACHEABLE_SHED_STAGES`.) This lane
            # was one of two shed paths in the handler that never joined
            # `degraded` (CORRECTED: `d45510b58` said "the only" — the futures
            # REFILL lane above is the other, and it is fixed in the same commit
            # as this note; its handler carries why the census missed it),
            # so a single 2,000 ms excursion published a `red sox` page with no
            # `MLB World Series Champion 2026` card to everyone asking that
            # question for the next three minutes.
            #
            # 🔴 THIS IS NOT LAT-P241's CONFLATION COMING BACK, and what
            # separates them is a measurement rather than an argument. #3399 let
            # the TYPEAHEAD outcome-name arm out from under this rule because its
            # shed is DETERMINISTIC — 5/5 or 0/5, never in between, over 35
            # trials — so no fuller answer existed to displace and suppressing
            # the write only made four head terms permanently uncacheable, ~88
            # no_writes an hour. THIS lane on THIS endpoint is the opposite.
            # Measured on production 2026-09-19 (after `bfd08691`) with
            # `?debug_timing=1`, so every probe is a real miss-path build:
            #
            #     term          shed    headline_contenders ms
            #     red           1/5     2027 · 409 1401 421 576
            #     red sox       1/45    one 2011, card ABSENT · else 19-167
            #     winner        0/5     146 98 238 491 282
            #     sox           0/5     25 51 35 29 39
            #     world series  0/5     154 31 31 52 18
            #     dodgers       0/5     23 25 26 23 21
            #
            # NO TERM SHEDS EVERY TIME, so #3399's closed loop cannot form here:
            # this suppresses roughly one build in forty-five, and what it buys
            # is that one of the other forty-four is what a reader is served.
            # LAT-P007's premise — a fuller answer exists and a transient is
            # displacing it — is exactly true on this lane and was exactly false
            # on that one.
            #
            # READER-INVISIBLE APART FROM THAT. `searchAnswerState` returns
            # "present" whenever any section has content (CONTENT WINS OVER
            # `degraded`), and a shed page still carries its teams, games and
            # futures — so this adds a wire key and a cache decision, not a
            # banner over a page that is visibly working.
            #
            # THE TYPEAHEAD TWIN WAS CHECKED, NOT ASSUMED — #3394's standing
            # lesson in this file is a fix landing on one endpoint while its copy
            # keeps the defect. Its headline lane shed 0/25 across five terms the
            # same minute and `red` does not even arm it, so there is nothing to
            # repair there and `_ta_degraded`, which LAT-P241 narrowed on
            # purpose, is deliberately left alone.
            degraded.append("headline_contenders")
            # NO `_recover_search_session` HERE — that is the 500 (see the block
            # comment above). The savepoint's own rollback has already restored
            # the transaction, so the session needs no rollback and the futures
            # rows the formatter reads below are still live. What DOES need
            # restoring is the statement timeout: the lane's bound was armed for
            # this lane only, and the stages after it must run against the
            # request deadline, not against a 2s budget left lying around.
            await _apply_search_statement_timeout(db, _deadline)
            _headline_rows = []
        else:
            # RELEASE the savepoint on the happy path. Not cosmetic: an
            # unreleased savepoint is held for the rest of the transaction.
            await _headline_savepoint.commit()

        # Outcome-only by the route's OWN definition, so a market whose name
        # already matches cannot spend a reserved slot on a row the page holds
        # (Sabalenka's tier-1 "…vs Camila Osorio: Set 1 Winner" is a name match
        # and is filtered here, not by a second hand-rolled rule).
        # #10230 r2: a traded contender below tier 1 is not a headline; it takes
        # r1's slot ahead of the first thin name match instead.
        if _headline_any_tier:
            futures_markets = _insert_window_cut_contender(
                futures_markets, _headline_rows, expanded,
                _normalize_futures_dedup_key,
            )
        _headline_rows = [
            m for m in _headline_rows
            if not _query_name_match(m, expanded)
            and (
                not _headline_any_tier
                or getattr(m, "market_tier", None) == HEADLINE_MARKET_TIER
            )
        ]
        futures_markets, _headline_promoted = promote_headline_contenders(
            futures_markets,
            # #8417: one slot, contenders by volume — a frozen twin must not
            # take it from the same question's live row.
            # #14522: cross-category outcome-only rows never jump standalone
            # Tier 1-2 subject markets already answering the query.
            _filter_headline_contenders_against_subject_page(
                futures_markets, _live_twin_first(_headline_rows), expanded
            ),
            dedup_key=_normalize_futures_dedup_key,
        )
        if _headline_promoted:
            logger.info(
                "search promoted %d headline-contender market(s) for %r",
                _headline_promoted, _log_safe(q),
            )
    _mark("headline_contenders")

    # LAT-P038/#1769 Item 2: say so when the bucket is short BECAUSE rows were
    # merged away, not because the corpus had nothing.
    #
    # The recall gate grades "is the expected id present", and 112897 is the one
    # row that survived `president` — so `search-gold-president-001` PASSED while
    # 461 markets were deleted behind it. A recall score is structurally blind to
    # bucket COLLAPSE; the sibling of LAT-P037's `empty_expected_bucket`, which
    # covers only the size-zero case.
    #
    # A CLIENT cannot compute this. From outside, a one-row `president` and a
    # one-row `tush push` are the same response — the candidate count is the
    # missing half, and only the server holds it. So the server reports it, in
    # the same additive-when-true grammar as `degraded`: absent key == the page
    # is short because the corpus is, which is an honest answer.
    #
    # Saturated window AND a short page AFTER the refill. Both halves matter: an
    # unsaturated window means we saw every candidate, and a refilled page means
    # the collapse was survivable. This fires only when a user really is being
    # shown fewer distinct markets than exist.
    # #6327: measured on the page DEDUP produced, not on the page the price
    # filter ships. This verdict's whole meaning is "rows were merged away", and
    # a deliberate withdrawal is not a merge — folding the two together would
    # report a bucket outage every time we correctly suppress a dashes-only
    # card, reddening the recall gate on the fix (`bucket_collapse`,
    # `tests/evals/test_search_bucket_stability.py`). `max(...)` mirrors
    # `promote_headline_contenders`' documented contract — it HOISTS within the
    # page and returns `max(len(page), promoted)`, never appending — so this is
    # byte-for-byte the old `len(futures_markets)` on every query that withdraws
    # nothing, which is 12,919 of the 13,397 open tier-1/2 markets.
    _futures_collapsed = (
        len(futures_markets_raw) >= _SEARCH_FUTURES_WINDOW
        and max(len(_deduped_page), _headline_promoted) < _SEARCH_FUTURES_PAGE
    )

    # A page that shows a spelling correction is left alone: one market on it withdraws the
    # correction and its games (#8750), and "Perth Glory FC" -> Perth Glory is a right one.
    if not fuzzy_corrected:
        _entity_matched: dict[int, str] = {}
        futures_markets = await _fill_search_page_by_entity(
            db, q, terms, futures_markets,
            rows_by_id=lambda ids: _futures_window_query(FuturesMarket.id.in_(ids)),
            seen=(seen_search_keys, kept_sources_by_question, kept_boards),
            served_event_ids=_served_event_ids, withheld_by_market=_withheld_by_market,
            withheld_shed=_withheld_shed, deadline=_deadline, matched=_entity_matched,
        )
        _mark("futures_entities")
        # #14073: ONE order for the page, whichever read found a row. The tied rows were
        # only ever added under the rows the words found; here they are scored beside them.
        # A reordering and nothing else: no read, no row dropped or added, and the rows an
        # earlier ruled step hoisted (`_headline_promoted`) stay where that step put them.
        futures_markets = _salience_order(
            q, futures_markets, expanded,
            matched=_entity_matched, window=futures_markets_raw, floor=_headline_promoted,
        )
    else:
        _mark("futures_entities")
    _mark("futures_salience")

    # Format each deduped market ONCE and reuse in both flat + families (avoids
    # double outcome_display work — protects the L2-38 latency gains). #993 L2-41
    # UX-P259/#2579: `futures_markets` may now hold a promoted headline-contender
    # row that is NOT in `deduped_futures` (it was never in the window — that is
    # the whole defect), so the map is keyed over both. A dict comprehension
    # collapses by id, so on every query that promotes nothing this is exactly the
    # old map: `futures_markets` is a slice of `deduped_futures`.
    # #6993: the refusal set per market, built here because the union is
    # `async(db, market)` (two arms read the snapshot table) and the formatter
    # below is sync. Same keying as the map it feeds, so a market formatted once
    # is also asked once.
    #
    # The cost is bounded by the union's own screen, not by this loop: each arm
    # filters the outcome rows already in memory and returns early when nothing
    # reaches a candidate shape, so a market with no suspicious book pays no
    # query at all. Browse measured 16 of 200 markets paying one; a search page
    # carries a page of futures, not two hundred.
    from app.utils.event_awards import grammy_nominee_fields, prefer_grammy_nominee_fields

    nominee_fields = await grammy_nominee_fields(db, (*deduped_futures, *futures_markets))
    if nominee_fields:
        deduped_futures = prefer_grammy_nominee_fields(deduped_futures, nominee_fields)
        futures_markets = prefer_grammy_nominee_fields(futures_markets, nominee_fields)

    # #8661: the deduped rows were asked before the filter above; only a
    # promoted headline contender can be new here, and one whose every price is
    # refused leaves the page like any other withdrawn card.
    _missing_withheld_2 = [
        m
        for m in (*futures_markets, *nominee_fields.values())
        if m.id not in _withheld_by_market
    ]
    if _missing_withheld_2 and _can_batch_search_withheld_prices():
        _withheld_by_market.update(
            await _batch_search_withheld_prices(
                db, _missing_withheld_2, _withheld_shed
            )
        )
    for m in (*futures_markets, *nominee_fields.values()):
        if m.id not in _withheld_by_market:
            _withheld_by_market[m.id] = await _search_withheld_price_ids(
                db, m, _withheld_shed
            )
    if _withheld_shed:
        degraded.append("price_refusal")
    if nominee_fields:
        deduped_futures = [
            m for m in deduped_futures
            if not _futures_market_prices_all_withheld(m, _withheld_by_market[m.id])
        ]
    futures_markets = [
        m for m in futures_markets
        if not _futures_market_prices_all_withheld(m, _withheld_by_market[m.id])
        # #8852: a promoted contender that closed in April is not the headline.
        and not _search_market_is_past_and_frozen(m)
        # #8734: a promoted headline contender is asked too.
        and not _answers_a_served_game_card(m, _served_event_ids)
    ]
    # #12335: a title question's card prints the numbers the page it opens
    # prints — the verified-title blend, not the one venue this row came from.
    _verified_missed: list = []
    _verified_by_id = await _search_verified_titles(
        db, (*deduped_futures, *futures_markets), _deadline, missed=_verified_missed,
        started=_title_started,
    )
    if _verified_missed:
        # #12335 step 4: the card printed its own venue's prices because the
        # composition was still running. Say so, so this page is cached for the
        # short shed life (`SEARCH_CACHEABLE_SHED_STAGES`), not 180 s: the next
        # build finds the finished verdict and prints the page's blend.
        degraded.append("verified_title")
    deduped_futures = _dedup_verified_title_markets(deduped_futures, _verified_by_id)
    futures_markets = _dedup_verified_title_markets(futures_markets, _verified_by_id)
    from app.utils.container_member_rendered_percent import (
        apply_board_member_rendered_percents,
        load_board_member_rendered_percents,
    )

    _member_rps_by_market = await load_board_member_rendered_percents(
        db, (*deduped_futures, *futures_markets)
    )
    # #14073: which of the things tied to these cards' options the search names, so a
    # card can lead with the option meant when it is spelled another way.
    _named_entities = await _search_named_entities(
        db, q, expanded, (*deduped_futures, *futures_markets), _deadline
    )
    _mark("named_entities")
    _formatted_by_id = {
        m.id: _search_future_card(
            m, _withheld_by_market.get(m.id), query_terms=expanded,  # #8842
            verified=_verified_by_id.get(m.id),
            named_entities=_named_entities,
        )
        for m in (*deduped_futures, *futures_markets)
    }
    for m in (*deduped_futures, *futures_markets):
        _member_rps = _member_rps_by_market.get(m.id)
        if _member_rps:
            apply_board_member_rendered_percents(
                _formatted_by_id[m.id].get("top_outcomes") or [], _member_rps
            )
    # #10298: a Polymarket game listing whose game is on this page says so; the
    # families read the same dicts, so one stamp covers both reader lists.
    for m in (*deduped_futures, *futures_markets):
        _listing_game = _game_listing_event_id(m)
        if _listing_game is not None and _listing_game in _served_event_ids:
            _card = _formatted_by_id[m.id]
            _card["related_game_listing"] = _related_game_listing(
                _listing_game, _card["outcome_count"]
            )
    formatted_futures = [_formatted_by_id[m.id] for m in futures_markets]

    # #6447 RESIDUAL — THE RESULTS STOP NAMING A CLUB THAT DOES NOT EXIST.
    #
    # `Jets` returned a card titled `GB Packers vs NY Jets` whose two options
    # read `Green Bay` and `New York J`. The page repair merged hours earlier
    # could not reach this: it lives in `_build_game_markets` and rewrites a
    # different payload shape.
    #
    # Placed HERE, on `_formatted_by_id`, because it is the one place both
    # reader buckets meet — `formatted_futures` above and `futures_families`
    # below hold the SAME dicts, so repairing the map repairs both, and
    # repairing either list alone would repair one and not the other.
    _formatted_facts = [_market_facts(m) for m in (*deduped_futures, *futures_markets)]
    await _repair_search_card_club_names(
        db,
        list(_formatted_by_id.values()),
        _formatted_facts,
        card_fields=SEARCH_CARD_FIELDS,
    )
    # #8906: same map, same reason — both reader buckets hold these dicts.
    await _stamp_linked_event_kickoff(db, _formatted_by_id, _formatted_facts)

    # #993 L2-41: backend-composed topical families (additive; flat `futures`
    # above is unchanged for compatibility). Composed from the full deduped set,
    # which is WIDER than the ten rows shipped above and is meant to be — it is
    # how a family surfaces a market the flat slice had no room for.
    #
    # #2646: that width is also why the composer has to be told what the response
    # actually ships. `futures_markets` is exactly the list serialized as
    # `futures` (via `formatted_futures`), including any UX-P259 promoted row, so
    # it is the set `more_count` measures "below" against.
    # #6327: the families are a READER surface too, and they compose from the
    # wider deduped set — so a card withdrawn from the flat bucket above would
    # walk straight back in through a family. Same predicate, same reason; the
    # event concepts below still read the unfiltered `deduped_futures`.
    # #3412: same predicate still, now the wider one — a family is exactly the
    # back door a half-applied withdrawal leaves open.
    # #8375: and the container withdrawal too, or the family is its back door.
    # #9030: a long-suspended game is ordered last inside its family.
    _stale_game_ids = await _search_stale_game_market_ids(
        db, _formatted_facts, datetime.now(timezone.utc)
    )
    # A verified title may use a different venue row in the wide family pool
    # and the flat page. Count the destination actually serialized, then map
    # back to the family composer's row ids so its "more below" stays payable.
    _serialized_futures_ids = {card["id"] for card in formatted_futures}
    futures_families = _compose_futures_families(
        [
            m
            for m in deduped_futures
            if not _futures_card_has_no_answer(m, _withheld_by_market.get(m.id))
            and m.id not in _container_parent_ids
            and not _answers_a_served_game_card(m, _served_event_ids)  # #8734
            and m.id not in _same_question_folded_ids  # #8851
            and m.id not in _ladder_member_folded_ids  # #14658
        ],
        expanded,
        lambda m: _formatted_by_id[m.id],
        {
            m.id for m in deduped_futures
            if _formatted_by_id[m.id]["id"] in _serialized_futures_ids
        },
        stale_game_ids=_stale_game_ids,
        team_sport_categories=_team_sport_categories,  # #7355 r3
    )

    # #8750: the typed text already answered, so the correction is withdrawn.
    # The fuzzy arm above runs on "no GAMES matched" and before the futures
    # stage, so it cannot see that `Warsh`, `kevin warsh` and `taylor swift`
    # each matched ten markets. It answered them with `Ware FC`, `Kevin Walsh`
    # and `Taylor Sullivan`, and the page was headed "Showing results for
    # Taylor Sullivan" above ten Taylor Swift markets — plus an FA Cup game and
    # an "FA Cup" pill for `Warsh`. Every real misspelling measured on
    # production (`yankes`, `red socks`, `celtcs`, `lakrs`, `manchster united`,
    # `red sax`) serves 0 markets for the typed text, so this is decided on the
    # SERVED lists: a correction the page needs is never withdrawn. Withdrawn
    # whole — banner, the corrected query's games, and their pills and counts —
    # because a half-withdrawal would show games for a name nobody typed.
    if fuzzy_corrected and (formatted_futures or futures_families):
        fuzzy_corrected = None
        formatted_results = []
        sports_found = {}
        sport_facets = []
        total_count = 0
        total_pages = 0

    # L2-65 Item 1c: surface EVENT CONCEPTS (tournament pages) as first-class
    # results, above individual markets. Derived from the winner-field markets we
    # already matched, via the SAME adapter logic the frontend helper uses
    # (is_winner_market + clean_slug). Scoped to tennis, where the market-name →
    # event-key derivation is exact (the tennis adapter matches clean_slug(name)),
    # so no dead links; golf discovery is served by the golf page's tournament
    # cards. One concept per event key, richest-first (deduped_futures is
    # volume-reranked).
    from app.utils.event_awards import derive_awards_concept as _derive_awards_concept
    from app.utils.event_cycling import derive_cycling_concept as _derive_cycling_concept
    from app.utils.event_soccer import derive_soccer_concept as _derive_soccer_concept
    from app.utils.event_tennis import is_winner_market as _is_winner_field
    from app.utils.event_ufc import derive_ufc_concept as _derive_ufc_concept
    from app.utils.name_normalization import clean_slug as _event_clean_slug
    _EVENT_CONCEPT_DOMAINS = {"tennis"}
    event_concepts = []
    _seen_concept_keys: set[str] = set()
    for _m in deduped_futures:
        _cat = (_m.llm_sport_category or "").lower()
        # L2-88: awards ceremonies (Oscars/Emmys/Tonys/Grammys) are event concepts
        # too — surface a matched category/nomination market as its ceremony page
        # (event:awards:<slug>, bare → latest edition, never dead). Ticker-stem match
        # is category-agnostic (awards markets carry llm_sport_category=entertainment).
        _aw = _derive_awards_concept(_m.external_id, _m.name)
        if _aw is not None:
            # #1206: only surface the awards concept if the QUERY actually names the
            # ceremony — otherwise an incidental nominee-token FTS hit (an Emmys
            # "…Series" nominee matching "world series") wrongly ranks "The Emmys"
            # above the correct futures. A query that DOES name the ceremony is also
            # covered by the query-gated prepend below (dedup-safe).
            if not _query_names_concept(_q_identity, _aw):
                continue
            if _aw["key"] in _seen_concept_keys:
                continue
            _seen_concept_keys.add(_aw["key"])
            event_concepts.append({
                "key": _aw["key"],
                "name": _aw["name"],
                "domain": "awards",
                "market_id": _m.id,
            })
            if len(event_concepts) >= 5:
                break
            continue
        # #205: soccer tournaments (World Cup) are winner-field event concepts. A
        # matched trophy market surfaces the concept page; award/group/novelty
        # markets return None (they reach the sport page, not a dead concept link).
        _sc = _derive_soccer_concept(_m.external_id, _m.name, _m.llm_sport_category)
        if _sc is not None:
            if _sc["key"] in _seen_concept_keys:
                continue
            _seen_concept_keys.add(_sc["key"])
            event_concepts.append({
                "key": _sc["key"],
                "name": _sc["name"],
                "domain": "soccer",
                "market_id": _m.id,
            })
            if len(event_concepts) >= 5:
                break
            continue
        # Queue #223: cycling grand tours (Tour de France / Giro / Vuelta) are
        # winner-field concepts. A matched GC-winner market surfaces the concept page
        # (event:cycling:<slug>); stage/team markets return None (they reach the
        # market, not a dead concept link).
        _cyc = _derive_cycling_concept(_m.external_id, _m.name, _m.llm_sport_category)
        if _cyc is not None:
            if _cyc["key"] in _seen_concept_keys:
                continue
            _seen_concept_keys.add(_cyc["key"])
            event_concepts.append({
                "key": _cyc["key"],
                "name": _cyc["name"],
                "domain": "cycling",
                "market_id": _m.id,
            })
            if len(event_concepts) >= 5:
                break
            continue
        # L2-84: UFC cards have no winner-field market — derive the card concept
        # (event:ufc:<date-token>) from a matched FIGHT market via its Kalshi
        # ticker, the co-equal analogue of the tennis winner-field derivation.
        if _cat == "mma":
            _c = _derive_ufc_concept(_m.external_id, _m.name)
            if _c is None or _c["key"] in _seen_concept_keys:
                continue
            _seen_concept_keys.add(_c["key"])
            event_concepts.append({
                "key": _c["key"],
                "name": _c["name"],
                "domain": "ufc",
                "market_id": _m.id,
            })
            if len(event_concepts) >= 5:
                break
            continue
        if _cat not in _EVENT_CONCEPT_DOMAINS or not _is_winner_field(_m.name):
            continue
        _slug = _event_clean_slug(_m.name or "")
        if not _slug:
            continue
        _key = f"event:{_cat}:{_slug}"
        if _key in _seen_concept_keys:
            continue
        _seen_concept_keys.add(_key)
        _label = re.sub(
            r"\s*(winner|champion|champ|to win)\s*$", "", _m.name or "",
            flags=re.IGNORECASE,
        ).strip() or _m.name
        event_concepts.append({
            "key": _key,
            "name": _label,
            "domain": _cat,
            "market_id": _m.id,
        })
        if len(event_concepts) >= 5:
            break

    # --- provenance, before any query-derived upsert can clear it (LAT-P049) ---
    #
    # Ruling 041 makes derived-only evidence UNRANKABLE, so this flag decides
    # whether a concept survives the scorer at all. The ruling is about EVIDENCE
    # OWNERSHIP, not discovery path: a concept whose own name names the query owns
    # that evidence however we happened to reach it. `_query_names_concept` is
    # exactly that predicate, and it is already tested (#1206). Blanket-flagging
    # would drop `event:cycling:tour-de-france` on the query "tour de france" —
    # the #1839 shape, freshly minted on the surface LAT-P049 existed to protect.
    #
    # `/typeahead` DID blanket-flag, and the divergence was recorded here rather
    # than hidden while ruling 046 held its fix behind two unread deploys. Both
    # reads are now taken (v3806, v3807), so #1846 is fixed and the two surfaces
    # share `_query_names_concept_row` — one rule, one implementation, two shapes.
    for _c in event_concepts:
        _c["_derived"] = not _query_names_concept(_q_identity, _c)

    # #1063: prepend the golf-major concept when the QUERY names a major (by phrase
    # or current host-venue). Prepended so the major outranks a cross-sport "open"
    # winner-field market surfaced above (e.g. the tennis US Open, which matches
    # "open championship" via the championship→winner synonym) — the golf major is
    # the intended target for "the open"/"british open"/"royal birkdale". The
    # concept page is never-dead (resolves to the latest edition), so this is honest
    # even when no in-result market name contains the phrase.
    #
    # LAT-P049 / AC#1: routed through the shared upsert, NOT a `key not in seen`
    # skip. Golf was the one family typeahead's #1839 spared, and only by luck —
    # no market-derived path mints a golf key, so its query-derived concept hit
    # no collision. "The exemption worked exactly where it happened not to be
    # tested" is not a property to rely on twice.
    # The three query-derived concept detectors run on the SUBJECT (#5688). Each
    # is phrase- and word-boundary-anchored, so a trailing scaffold word does not
    # stop them firing today — but each is also the single reason its concept
    # reaches the page at all, and `masters today` is exactly the query a reader
    # types during a tournament. One rule for identity, not "the arms that
    # happened to survive the raw string keep it".
    _golf_major_concept = _detect_query_golf_major_concept(_q_identity)
    if _golf_major_concept:
        event_concepts = _upsert_search_query_derived_concept(
            event_concepts, _seen_concept_keys, _golf_major_concept,
        )

    # #205: prepend the World Cup concept when the QUERY names it ("world cup" /
    # "world cup final" / "fifa"). Prepended so it outranks the placeholder-riddled
    # Polymarket "World Cup Winner" market and any cross-sport noise — a fan
    # searching "world cup" must land on the concept FIRST (Lisa's acceptance test).
    _wc_concept = _detect_query_world_cup_concept(_q_identity)
    if _wc_concept:
        event_concepts = _upsert_search_query_derived_concept(
            event_concepts, _seen_concept_keys, _wc_concept,
        )

    # Queue #246 Item 1b: prepend the awards-ceremony concept when the QUERY names a
    # ceremony ("grammys" / "the oscars" / "academy awards"). The same never-dead
    # `event:awards:<slug>` the market-name loop emits above, but reachable even when
    # no in-result market carries the bare phrase (a bare "grammys" query returns 0
    # markets today). Prepended so it leads top-1.
    # This is the exact collision that produced #1839 on typeahead: a
    # "Grammy Winner: Best New Artist" market derives `event:awards:grammys`,
    # byte-identical to what `_detect_query_awards_concept("grammys")` returns.
    _awards_concept = _detect_query_awards_concept(_q_identity)
    if _awards_concept:
        event_concepts = _upsert_search_query_derived_concept(
            event_concepts, _seen_concept_keys, _awards_concept,
        )

    # #8923: prepend the live-or-next UFC card when the QUERY names the promotion.
    # The only prepend that reads the database, so it runs in its own savepoint
    # under the request deadline like the evidence stages above: a timeout sheds
    # the card (and marks the answer degraded so it is not cached), never the page.
    if (
        _detect_query_names_ufc(_q_identity)
        and (not sport or sport.startswith("mma"))
        and time.monotonic() <= _deadline
    ):
        from app.utils.event_ufc import list_ufc_card_concepts as _list_ufc_cards

        await _apply_search_statement_timeout(db, _deadline)
        _ufc_savepoint = await db.begin_nested()
        try:
            _ufc_cards = await _list_ufc_cards(db)
        except Exception as exc:  # noqa: BLE001
            await _ufc_savepoint.rollback()
            if _is_query_timeout(exc):
                degraded.append("ufc_card")
            else:
                logger.warning("search ufc card lister failed: %s", exc)
            await _apply_search_statement_timeout(db, _deadline)
            _ufc_cards = []
        else:
            await _ufc_savepoint.commit()
        _ufc_concept = _pick_ufc_card_concept(_q_identity, _ufc_cards)
        if _ufc_concept:
            event_concepts = _upsert_search_query_derived_concept(
                event_concepts, _seen_concept_keys, _ufc_concept,
            )

    _mark("futures_format_concepts")
    # Suppress individual-sport "teams" (tennis players, MMA fighters, golfers,
    # boxers) — artifacts of the Odds API modelling 1v1 sports as team-vs-team;
    # users still find these athletes via event and futures results. Then the
    # rank-first / marquee tie-break ordering, the same-name collapse (#4489) and
    # the match-class scorer over the WHOLE window, whose `[:5]` is the card's cap
    # (#8756). One definition, `_team_card_keyed`, which the games list's leader
    # key also reads (#8765) — so the games list cannot follow a club the card
    # does not lead with. Ranked HERE, before the World Cup check below, so that
    # check still reads the card a reader sees and not the whole window.
    matched_teams = _unify_school_st_spelling(
        [card for _key, card in _team_card_keyed(_team_result_rows, _q_identity)]
    )
    # #14073: a school whose name was typed is listed once per sport people follow it in
    # (football, men's basketball, women's basketball), not as its football row alone.
    # After the ranking and only on the list the reader is shown: which club the games
    # list follows (#8765) is still read off `_team_card_keyed`, one card per name.
    matched_teams = school_sport_cards(
        matched_teams,
        _team_result_rows or (),
        _q_identity,
        get_id=lambda row: row.id,
        get_name=lambda row: row.name,
        get_sport_key=lambda row: row.sport_key,
        card_fields=_school_sport_card_fields,
        cap=_SEARCH_TEAM_CARDS,
    )
    # A school's card says its sport in plain words ("Men's Basketball"), served so that
    # every client prints the same ones.
    matched_teams = label_school_cards(matched_teams)
    # The scorer's import lives here; `event_concepts` uses it below.
    from app.utils.search_match_class import rank as _search_rank_candidates

    # #206 Item 1b: positively surface the never-dead World Cup concept for a bare
    # WC-participant country query ("france") — the deriver guard above stops the
    # false Midterms mapping, and this raises the LIVE tournament to index 0 so the
    # fan lands on the sports context. Self-gating to the tournament: fires only when
    # the query matched a World Cup national team AND a WC game is in the results, so
    # the games aging out after the final naturally retires this (no hardcoded dates).
    if "soccer_fifa_world_cup" in sports_found and any(
        t.get("sport_key") == "soccer_fifa_world_cup" for t in matched_teams
    ):
        #
        # The FOURTH call site with the first-writer-wins shape. Alex's ruling
        # named three; this one is identical in mechanism and is routed with
        # them, because a guard fixed at three of four sites is a guard that
        # still decides provenance at the fourth.
        #
        # It also NEEDS the upsert more than the other three do, for a reason
        # specific to it: the query here ("france") does not name the concept
        # ("FIFA World Cup"), so under ruling 041 this row owns no evidence
        # against the query and would score UNRANKABLE — dropped, not demoted —
        # if it were left flagged derived. Its rankability comes from being
        # query-gated (a WC national team matched AND a WC game is in the
        # results), and the upsert is precisely how a row records that.
        _wc_team_concept = _wc_concept_dict()
        if _wc_team_concept:
            event_concepts = _upsert_search_query_derived_concept(
                event_concepts, _seen_concept_keys, _wc_team_concept,
            )

    # --- The scorer, WITHIN each unpaginated bucket (LAT-P049, ruling 041) ---
    #
    # THE DESIGN DECISION, recorded here and in `docs/search-scoring-spec.md` §3
    # because the spec required it be written down rather than inferred from the
    # diff: `/search` adopts the scorer as an ordering function INSIDE each
    # bucket. It does NOT impose a cross-bucket order. The bucket contract is
    # unchanged — same keys, same caps, same sections — so no frontend change is
    # implied and no consumer has to be migrated.
    #
    # Wired: `event_concepts` and `teams`. Both are unpaginated, both cap at 5,
    # and both are where ruling 041's two measured failure families live.
    #
    # NOT wired, named rather than omitted:
    #   * `results` — game events, ordered live -> upcoming -> completed. That
    #     order is a ruled product decision, not an unranked accident, and it is
    #     paginated.
    #   * `futures` / `futures_families` — paginated. Reordering the rows of page
    #     N by relevance yields an order that is correct within the page and
    #     incoherent across pages, which is worse than the honest FTS order it
    #     would replace. Ranking a paginated bucket means ranking it in the SQL,
    #     which is a different change with a different risk profile.
    #
    # `rank()` reorders and drops only UNRANKABLE rows, and only derived-only
    # evidence is UNRANKABLE — a non-derived row that matches nothing lands in
    # MC5 and still ships. Recall belongs to the SQL that built the candidate set.
    # (`_search_rank_candidates` is imported above, where `teams` is ranked.)

    # On the SUBJECT (#5688), and this is the site where the substitution matters
    # MOST rather than least. `rank()` does not merely order — it DROPS rows it
    # cannot rank, so a scaffold word in the string it scores against removes
    # answers from the page instead of demoting them. It is also the site
    # `/typeahead`'s comment means by "the more precisely the reader asked, the
    # fewer answers existed": `lazio` lands the club at MC0 on an owned alias,
    # `lazio today` lands it at MC3 on partial tokens, because no club owns a
    # name containing "today".
    event_concepts = _search_rank_candidates(
        _q_identity, [(_search_concept_evidence(c), c) for c in event_concepts]
    )[:5]
    # `teams` is ranked above (#8756), before the World Cup check reads it.
    # Private ranking evidence never reaches the wire. Typeahead learned this by
    # nearly shipping 40 outcome strings per keystroke; here it is two keys, and
    # the discipline is the same one either way.
    for _c in event_concepts:
        _c.pop("_derived", None)
    for _t in matched_teams:
        _t["query_names_team"] = _query_names_team_card(_t, q)
        _t.pop("_aliases", None)

    _payload = {
        "query": q,
        "teams": matched_teams,
        "event_concepts": event_concepts,
        "results": formatted_results,
        "futures": formatted_futures,
        "futures_families": futures_families,
        "pagination": {
            "page": page,
            "per_page": per_page,
            "total_results": total_count,
            "total_pages": total_pages,
            "has_next": page < total_pages,
            "has_prev": page > 1,
        },
        # #5514: on a paginated result set the pills are counted over the WHOLE
        # matched set by `_search_sport_facets`, not over this page's rows —
        # "MLB (24)" under "61 games" was `sports_found` reporting `per_page`.
        #
        # `sport_facets is None` means the page-local tally is the right answer,
        # and it is set that way in exactly two places: a single-page result set
        # (the page IS the set — see the pagination block) and a grouped count
        # that timed out (`degraded` carries "event_count", and an approximate
        # pill a reader can still tap beats an empty filter bar).
        "sports": sport_facets if sport_facets is not None else list(sports_found.values()),
        "filters": {
            "sport": sport,
            "days_back": days_back,
            "include_upcoming": include_upcoming,
        },
        **({"did_you_mean": fuzzy_corrected} if fuzzy_corrected else {}),
        # LAT-P002/#1494 (1e): ADDITIVE and present only when something was cut short.
        # A stage we could not complete must be distinguishable from a stage that
        # honestly found nothing — the same "missing evidence is not GREEN" grammar
        # the Flow and Grid Sentinels use. Absent key == complete answer.
        **({"degraded": degraded} if degraded else {}),
        # LAT-P038/#1769: ADDITIVE and present only on an observed collapse —
        # the futures bucket is shorter than the page while its candidate window
        # was saturated. Carries the counts, because "collapsed" without the
        # denominator is the same unfalsifiable claim the recall score makes.
        **({"futures_collapse": {
            "window": _SEARCH_FUTURES_WINDOW,
            "fetched": len(futures_markets_raw),
            "returned": len(futures_markets),
            "page": _SEARCH_FUTURES_PAGE,
        }} if _futures_collapsed else {}),
        # LAT-P002/#1494: opt-in only (?debug_timing=1); absent otherwise, so the
        # normal response shape is untouched.
        # LAT-P111: `futures_outcome_arm` rides the SAME opt-in block and sits
        # BESIDE `_stage_ms` rather than inside it — `total_ms` sums that dict's
        # values, so a string member there would be a TypeError on every timing
        # request and nowhere else.
        **({"debug_timing": {**_stage_ms,
                             "total_ms": sum(_stage_ms.values()),
                             "wall_ms": round((time.monotonic() - _search_wall_t0) * 1000),
                             "parallel_ms": _parallel_stage_ms,
                             "futures_outcome_arm": _futures_outcome_arm,
                             "futures_refill_source": _futures_refill_source,
                             "futures_sunk_slot_arm": _futures_sunk_slot_arm,
                             "futures_split_arm": _futures_split_report["state"],
                             # #1619: NOT inside `_stage_ms` — these ms are
                             # already inside `futures`, so summing them into
                             # `total_ms` would count them twice.
                             "futures_arm_ms": _futures_arm_ms}}
           if debug_timing else {}),
    }

    # #14073: the instant answer. A search that names a thing and what about it
    # ("stanford march madness") gets that thing's own numbers from the first cards of
    # this page, set side by side above them. Read off the cards just built: no
    # statement, no model, nothing to wait on. Page one of a plain search only, and
    # absent whenever there is none (`search_instant_answer`).
    if page == 1 and not sport and not tags and _number_intent is None:
        _instant_answer = instant_answer(
            formatted_futures,
            [t for t, _e in expanded],
            leads=_search_named_leaders(
                futures_markets, formatted_futures, expanded, _withheld_by_market, _named_entities
            ),
        )
        if _instant_answer is not None:
            _payload["instant_answer"] = _instant_answer

    #: How the corrected search came out, when one was asked (`_typo_page_health`).
    _typo_health: dict = {}
    # #14073/#1206: an empty page for a name one or two letters off. Only here, after
    # everything above came back with nothing, so a search that found anything pays
    # nothing. Before the cache write, so the corrected page is what is kept for these
    # words. Page one of a plain search only.
    if (
        page == 1
        and not sport
        and not tags
        and not debug_timing
        and _number_intent is None
        and _explicit_search is None
        and not _search_typo_retry.get()
        and time.monotonic() - _search_wall_t0 < _TYPO_RETRY_WITHIN_S
        # A search the curated maps already read ("niners", a club's own phrase) names
        # what it names: an empty page for it is the answer, never a look-alike (#5688).
        and not _event_nickname_arms
        and not _event_club_phrase_arms
        and not _resolved_teams
    ):
        _typo_fix = None
        if search_typo_fallback.is_blank_page(_payload):
            _typo_fix = await _search_typo_correction(
                db, _q_identity, _deadline, health=_typo_health
            )
        elif search_typo_fallback.is_blank_but_for_a_correction(_payload):
            # The older team rule found the club and had no game of it to show.
            _typo_fix = _payload["did_you_mean"]
        if _typo_fix:
            _payload = await _answer_corrected_search(
                _typo_fix,
                _payload,
                request=request,
                db=db,
                current_user=current_user,
                per_page=per_page,
                days_back=days_back,
                include_upcoming=include_upcoming,
                deadline=_deadline,
                health=_typo_health,
            )

    # LAT-P090/#2211: publish the answer, then count it. In that order.
    #
    # A DEGRADED ANSWER IS NEVER CACHED (LAT-P007's rule, on the endpoint with
    # the longest budget in the API). `/search` sheds stages when its 20,000 ms
    # deadline runs out and says so in `degraded`; caching one of those pins a
    # futures-less answer in front of every user asking that question for the
    # full TTL, so one slow moment becomes a sticky wrong answer. Caching an
    # answer you already know is incomplete is worse than not caching at all.
    #
    # NOR IS A DEBUG-TIMING ANSWER, and note this is the WRITE-side half of a
    # condition the read side does not share. The read excludes `debug_timing`
    # because a cached body carries no timing block and answering a timing
    # request with silence reads identically to a stage that cost nothing
    # (gotcha #53). The write additionally excludes `degraded`, which the read
    # cannot know about in advance. Two different conditions, deliberately, and
    # `test_a_degraded_answer_is_never_written_to_the_cache` pins the write one.
    # #14162: count every partial search response (degraded stage or shed /
    # budget_exceeded arm) with structured logs (no search text), and serve the
    # last COMPLETE answer on a partial post-restart build before falling back
    # to caching the short-lived partial response.
    for _deg_stage in degraded:
        _log_search_partial_part(
            part=_deg_stage,
            reason="degraded",
            elapsed_ms=_stage_ms.get(_deg_stage, _parallel_stage_ms.get(_deg_stage, 0)),
        )
    _partial_parts = _partial_search_parts(
        degraded=degraded,
        futures_outcome_arm=_futures_outcome_arm,
        futures_split_arm=_futures_split_report["state"],
        futures_sunk_slot_arm=_futures_sunk_slot_arm,
        super_bowl_arm=_sb_report_dict["state"],
    )
    # #14073: a page the typo retry had a hand in is kept by the SECOND answer's health,
    # not by the typed words' own (which found nothing and lost nothing). After the
    # counting above, which is of this lookup's own stages: the second answer counted
    # its own. From here down every decision reads the worse of the two.
    if _typo_health:
        degraded, _typo_arms = _typo_page_health(
            _typo_health,
            degraded=degraded,
            arms={
                "futures_outcome_arm": _futures_outcome_arm,
                "futures_split_arm": _futures_split_report["state"],
                "futures_sunk_slot_arm": _futures_sunk_slot_arm,
                "super_bowl_arm": _sb_report_dict["state"],
            },
        )
        _futures_outcome_arm = _typo_arms["futures_outcome_arm"]
        _futures_sunk_slot_arm = _typo_arms["futures_sunk_slot_arm"]
        _futures_split_report = {**_futures_split_report, "state": _typo_arms["futures_split_arm"]}
        _sb_report_dict = {**_sb_report_dict, "state": _typo_arms["super_bowl_arm"]}
        if degraded and not _payload.get("degraded") and not _typo_health.get("last_complete"):
            # An empty page the second answer could not fill is not known to be empty.
            # (Its last complete copy, served whole, is not a page that stopped early.)
            _payload = {**_payload, "degraded": degraded}
    _is_complete_answer = is_complete_search_answer(
        degraded=degraded,
        futures_outcome_arm=_futures_outcome_arm,
        futures_split_arm=_futures_split_report["state"],
        futures_sunk_slot_arm=_futures_sunk_slot_arm,
        super_bowl_arm=_sb_report_dict["state"],
    )
    # #14073: when this IS the second answer, say how it came out to the search that
    # asked it. Only here, where the answer was built: an answer read from the cache
    # returned long before this line, and says of itself only whether it is the last
    # complete copy.
    _retry_health = _search_typo_retry_health.get()
    if _retry_health is not None:
        _retry_health.update(
            degraded=list(degraded),
            futures_outcome_arm=_futures_outcome_arm,
            futures_split_arm=_futures_split_report["state"],
            futures_sunk_slot_arm=_futures_sunk_slot_arm,
            super_bowl_arm=_sb_report_dict["state"],
        )
    # #14073: the corrected search handed back its own last complete copy (read from
    # its cache, or served in its own restart window). These words' copy is never newer
    # than that one, so it is not put in its place.
    _typo_last_complete = bool(_typo_health.get("last_complete"))
    _served_payload = _payload
    _served_last_good = False
    if (
        not _is_complete_answer
        and not _typo_last_complete
        and not debug_timing
        and not _force_search_cache_rebuild.get()
        and _search_worker_age_seconds() <= _SEARCH_RESTART_WINDOW_SECONDS
    ):
        _last_good = _read_search_last_good_answer(_search_cache_key)
        if _last_good is not None:
            _served_last_good = True
            _served_payload, _live_refresh_status = await _refresh_live_search_results(
                db, _last_good
            )
            response.headers[SEARCH_CACHE_HEADER] = "stale-fallback"
            response.headers[LIVE_SEARCH_REFRESH_HEADER] = _live_refresh_status
    if _retry_health is not None and _served_last_good:
        # This IS the second answer, and what it serves is its last complete copy.
        _seconds_left = _last_complete_copy_seconds_left(_search_cache_key)
        if _seconds_left is not None:
            _retry_health["last_complete"] = True
            _retry_health["last_complete_seconds_left"] = _seconds_left

    if _partial_parts:
        _log_search_partial_response(
            parts=_partial_parts,
            elapsed_ms=round((time.monotonic() - _search_wall_t0) * 1000),
            served_last_good=_served_last_good,
        )

    if not degraded and not debug_timing:
        try:
            from app.tasks.redis_state import get_redis_client as _get_rc

            if search_response_cache_enabled():
                # #9947: a reader's answer whose futures outcome arm did not merge
                # carries the title matches ALONE — for a player, none of the
                # boards they are priced on. It lives SEARCH_THIN_RESPONSE_TTL_
                # SECONDS, not the SEARCH_RESPONSE_TTL_SECONDS ceiling, so a slow
                # moment cannot pin it for three minutes. When _served_last_good
                # is True inside the cold-restart window, cache the served
                # last-good body for that same thin TTL so repeat asks do not
                # re-run the slow build.
                _get_rc().setex(
                    _search_cache_key,
                    search_response_ttl_seconds(
                        _futures_outcome_arm,
                        warmer_rebuild=_force_search_cache_rebuild.get(),
                        # #10024: a team + competition answer is the split arm's.
                        futures_split_arm=_futures_split_report["state"],
                        futures_sunk_slot_arm=_futures_sunk_slot_arm,
                        super_bowl_arm=_sb_report_dict["state"],
                    ),
                    json.dumps(_served_payload, default=str),
                )
        except Exception:  # noqa: BLE001 — a cache write never breaks a response
            pass
        if _is_complete_answer and not _served_last_good:
            _write_search_last_good_answer(
                _search_cache_key,
                _payload,
                warmer_rebuild=_force_search_cache_rebuild.get(),
            )
    elif (_served_last_good or _typo_last_complete) and not debug_timing:
        _publish_last_good_fallback_answer(_search_cache_key, _served_payload)
    elif (
        _shed_ttl := shed_answer_ttl_seconds(degraded, _payload, debug_timing=debug_timing)
    ) is not None:
        # #4437 (b): the one exception to the rule above, and a short one — a
        # headline lane that sheds on EVERY build (`chi`) made its term
        # uncacheable. See `SEARCH_CACHEABLE_SHED_STAGES` for why only those stages.
        _publish_shed_search_answer(_search_cache_key, _payload, _shed_ttl)
    if _typo_last_complete and not _is_complete_answer and not debug_timing:
        # The page just served is the corrected search's last complete copy. It stands
        # as these words' copy too, for exactly as long as the corrected search keeps
        # its own: a later fallback for these words is then never an older page.
        _write_search_last_good_answer(
            _search_cache_key,
            _payload,
            seconds_left=_typo_health.get("last_complete_seconds_left"),
        )
    if _served_last_good:
        _payload = _served_payload

    # #239 Item 4 / LAT-P090: the SECOND of this function's two exits, and both
    # of them count. See `_record_search_query` for why the guard and the count
    # recovery live in there rather than at each call site (#2117 / #1866).
    _record_search_query(_payload, q=q, request=request, current_user=current_user)

    # #9653: AFTER the cache write above, so the cache never holds a collection
    # card and a withdrawn hub is gone from the next response. The warmer's
    # rebuild only refreshes the cache and discards this return, so it skips
    # the read.
    if _force_search_cache_rebuild.get():
        return _payload
    return await attach_search_collections(db, _payload)


def _read_search_last_good_answer(cache_key: str) -> dict | None:
    """Read the last complete ``/search`` answer from Redis when present (#14162)."""
    try:
        from app.tasks.redis_state import get_redis_client as _get_rc

        if not search_response_cache_enabled():
            return None
        raw = _get_rc().get(search_last_good_cache_key(cache_key))
        data = json.loads(raw) if raw else None
        return data if isinstance(data, dict) else None
    except Exception:  # noqa: BLE001 — fail open
        return None


def _same_answer_but_for_live_games(one: dict, other: dict) -> bool:
    """The same answer, apart from what a serve refreshes on its game cards (#13514)."""

    def rest(page: dict) -> dict:
        return {key: value for key, value in page.items() if key != "results"}

    def games(page: dict) -> list:
        rows = page.get("results")
        return [row.get("id") if isinstance(row, dict) else row for row in rows or []]

    return rest(one) == rest(other) and games(one) == games(other)


def _last_complete_copy_seconds_left(cache_key: str, page: dict | None = None) -> int | None:
    """How long the last complete answer for ``cache_key`` is still kept, or None (#14073).

    With ``page``: only when ``page`` is that copy. A page read from the answer cache is
    the last complete copy when it is a complete answer kept whole (both keys are
    written from one page) or the copy itself put back during a restart. A thin or shed
    page is neither, and gets None. None too when the copy is gone, has no end, or Redis
    cannot say: the caller then knows nothing, which is the careful answer.
    """
    try:
        from app.tasks.redis_state import get_redis_client as _get_rc

        if not search_response_cache_enabled():
            return None
        rc = _get_rc()
        copy_key = search_last_good_cache_key(cache_key)
        raw = rc.get(copy_key)
        copy = json.loads(raw) if raw else None
        if not isinstance(copy, dict):
            return None
        if page is not None and not _same_answer_but_for_live_games(page, copy):
            return None
        left = rc.ttl(copy_key)
        return int(left) if isinstance(left, int) and not isinstance(left, bool) and left > 0 else None
    except Exception:  # noqa: BLE001 - fail open: nothing is known
        return None


#: `_write_search_last_good_answer`'s default: the copy gets its usual life.
_USUAL_LIFE: Any = object()


def _write_search_last_good_answer(
    cache_key: str,
    payload: dict,
    *,
    warmer_rebuild: bool = False,
    seconds_left: Any = _USUAL_LIFE,
) -> None:
    """Persist the latest complete non-empty ``/search`` answer to a sibling key (#14162).

    ``seconds_left`` (#14073) is for a page that is ANOTHER search's last complete copy,
    served under these words: it is kept only as long as that copy has left, and not at
    all when that is not known. Left out, the copy gets its usual life.
    """
    try:
        from app.tasks.redis_state import get_redis_client as _get_rc

        if not search_response_cache_enabled():
            return
        if not any(payload.get(k) for k in ("results", "futures", "teams", "event_concepts")):
            return
        ttl = (
            SEARCH_HEAD_WARMER_TTL_SECONDS
            if warmer_rebuild
            else SEARCH_LAST_GOOD_TTL_SECONDS
        )
        if seconds_left is not _USUAL_LIFE:
            if not isinstance(seconds_left, int) or isinstance(seconds_left, bool) or seconds_left <= 0:
                return
            ttl = min(ttl, seconds_left)
        _get_rc().setex(
            search_last_good_cache_key(cache_key),
            ttl,
            json.dumps(payload, default=str),
        )
    except Exception:  # noqa: BLE001 — fail open
        pass


def _publish_last_good_fallback_answer(cache_key: str, payload: dict) -> None:
    """Publish a cold-restart last-good fallback onto the live key at thin TTL (#14162)."""
    _publish_shed_search_answer(cache_key, payload, SEARCH_THIN_RESPONSE_TTL_SECONDS)


def _publish_shed_search_answer(key: str, payload: dict, ttl: int) -> None:
    """#4437 (b): write a degraded answer `shed_answer_ttl_seconds` admitted.

    Its own function, so `search_events` keeps exactly ONE cache write — the
    complete answer's, whose TTL `test_search_thin_answer_ttl_9947` pins to
    `search_response_ttl_seconds`. This write never takes that helper's life.
    """
    try:
        from app.tasks.redis_state import get_redis_client as _get_rc

        if search_response_cache_enabled():
            _get_rc().setex(key, ttl, json.dumps(payload, default=str))
    except Exception:  # noqa: BLE001 — a cache write never breaks a response
        pass


def _search_hit_live_event_ids(results: list, now: datetime) -> list[int]:
    """Return deduped event IDs in cached search results needing live refresh."""
    live_ids: list[int] = []
    seen_ids: set[int] = set()
    for card in results:
        if not isinstance(card, dict):
            continue
        eid = card.get("id")
        if not isinstance(eid, int) or isinstance(eid, bool) or eid in seen_ids:
            continue
        status = str(card.get("status") or "").lower()
        needs_refresh = status == "live"
        if not needs_refresh and status == "scheduled":
            raw_commence = card.get("commence_time")
            if isinstance(raw_commence, str) and raw_commence:
                try:
                    commence = datetime.fromisoformat(raw_commence.replace("Z", "+00:00"))
                    if commence.tzinfo is None:
                        commence = commence.replace(tzinfo=timezone.utc)
                    if commence <= now:
                        needs_refresh = True
                except ValueError:
                    continue
        if needs_refresh:
            seen_ids.add(eid)
            live_ids.append(eid)
    return live_ids


async def _run_live_search_refresh(
    db: AsyncSession,
    payload: dict,
    results: list,
    live_ids: list[int],
    now: datetime,
) -> dict:
    live_rows = (
        await db.execute(
            select(Event)
            .options(selectinload(Event.sport))
            .where(Event.id.in_(live_ids))
        )
    ).scalars().all()
    if not live_rows:
        return payload

    from app.utils.unified_game_read import load_unified_game_reads

    unified_live = await load_unified_game_reads(
        db,
        live_rows,
        collapse_in_page=False,
        include_same_league_external=True,
        include_odds=True,
        include_live_projections=True,
        include_recent_projections=True,
        fold_fn=fold_twin_events,
        fold_card_fn=folded_card_numbers_batch,
        odds_query_fn=latest_odds_per_bookmaker_query,
        fault_tolerant_external=True,
        fault_tolerant_odds=True,
        now=now,
    )
    gei_percentiles = await _load_gei_percentiles(db)
    refreshed_events = unified_live.events
    refreshed_cards: list[dict] = []
    for ev in refreshed_events:
        read = unified_live.by_id.get(ev.id)
        card = _format_event_with_aggregated_odds(
            ev,
            read.odds_data if read is not None else None,
            gei_percentiles,
            folded_sources=read.folded_sources if read is not None else None,
            folded_opening=read.folded_opening if read is not None else None,
            three_way_books=read.three_way_books if read is not None else None,
        )
        odds_entry = unified_live.odds_map.get(ev.id)
        if odds_entry and isinstance(card.get("current_odds"), dict):
            _live_blend_view = (
                FoldedBlendView(ev, read.folded_sources)
                if read is not None and read.folded_sources is not None
                else ev
            )
            try:
                attach_card_projected_pair(
                    card["current_odds"],
                    {
                        LIVE_PROJECTION_KEY: event_live_projection(
                            odds_entry["all_snapshots"],
                            ev,
                            served_status=card.get("status"),
                            sport_key=loaded_sport_key(ev),
                            blend_view=_live_blend_view,
                        )
                    },
                )
            except Exception:  # noqa: BLE001 — gotcha #42: one row, not the page
                logger.exception("live search hit projection failed for event %s", ev.id)
        refreshed_cards.append(card)

    try:
        await attach_venue_settlement(db, refreshed_events, refreshed_cards, now)
    except Exception:  # noqa: BLE001
        logger.warning("live search hit venue settlement attach failed", exc_info=True)

    if any(is_finished_status(c.get("status")) for c in refreshed_cards):
        try:
            absorbed_ids = {
                eid: list(read.absorbed_ids)
                for eid, read in unified_live.by_id.items()
                if read.absorbed_ids
            }
            await attach_settled_prematch_odds(
                db,
                refreshed_events,
                refreshed_cards,
                unified_live.folded_card_map,
                absorbed_ids=absorbed_ids,
                timeout_ms=card_projection_read_timeout_ms(None),
                surface="search live hit overlay",
            )
        except Exception:  # noqa: BLE001
            logger.warning("live search hit settled prematch attach failed", exc_info=True)

    refreshed_by_id = {
        c["id"]: c for c in refreshed_cards if isinstance(c.get("id"), int)
    }
    if not refreshed_by_id:
        return payload

    updated_results: list = []
    for orig in results:
        eid = orig.get("id") if isinstance(orig, dict) else None
        fresh_card = (
            refreshed_by_id.get(eid)
            if isinstance(eid, int) and not isinstance(eid, bool)
            else None
        )
        if fresh_card is None:
            updated_results.append(orig)
            continue
        merged_card = dict(fresh_card)
        for preserve_key in ("home_team_data", "away_team_data", "pregame_projection"):
            if preserve_key in orig and preserve_key not in merged_card:
                merged_card[preserve_key] = orig[preserve_key]
        updated_results.append(merged_card)
    return {**payload, "results": updated_results}


async def _refresh_live_search_results(
    db: Optional[AsyncSession],
    payload: dict,
    *,
    timeout_s: Optional[float] = None,
) -> tuple[dict, str]:
    """Refresh live (or past-kickoff scheduled) event cards inside a search hit.

    Bounded by ``timeout_s`` starting before connection acquire; when the limit
    elapses or DB fails, falls back to the cached payload and reports status
    for ``X-Live-Search-Refresh``.
    """
    import asyncio as _live_freshness_asyncio

    effective_timeout = (
        _SEARCH_LIVE_REFRESH_TIMEOUT_S if timeout_s is None else timeout_s
    )
    if db is None or not isinstance(payload, dict):
        return payload, "skipped-no-live"
    results = payload.get("results")
    if not isinstance(results, list) or not results:
        return payload, "skipped-no-live"

    now = datetime.now(timezone.utc)
    live_ids = _search_hit_live_event_ids(results, now)
    if not live_ids:
        return payload, "skipped-no-live"

    try:
        refreshed = await _live_freshness_asyncio.wait_for(
            _run_live_search_refresh(db, payload, results, live_ids, now),
            timeout=effective_timeout,
        )
        return refreshed, "ran"
    except _live_freshness_asyncio.TimeoutError:
        logger.warning(
            "live search hit overlay timed out after %.0fms for %d live ids; serving cached payload",
            effective_timeout * 1000,
            len(live_ids),
        )
        try:
            if hasattr(db, "rollback"):
                await _live_freshness_asyncio.wait_for(db.rollback(), timeout=0.05)
        except Exception:  # noqa: BLE001
            logger.debug("live search hit rollback skipped after timeout", exc_info=True)
        return payload, "timeout"
    except Exception:  # noqa: BLE001 — gotcha #42: a cache overlay never drops a hit
        logger.warning("live search hit overlay failed; serving cached payload", exc_info=True)
        return payload, "error"


# L2-88: extra query synonyms per hub slug so "ufc"→mma, "pga"→golf, etc. resolve
# to the hub row even though the word isn't in the hub label. Kept tiny and specific
# to avoid stealing the slot from a better result.
_HUB_QUERY_SYNONYMS: dict[str, tuple[str, ...]] = {
    "mma": ("ufc", "mixed martial arts", "fight", "fights"),
    "boxing": ("box", "boxer"),
    "golf": ("pga", "golfer"),
    "tennis": ("atp", "wta"),
    "esports": (
        "esport", "gaming", "lol", "league of legends", "cs2", "counter-strike",
        "counter strike", "valorant", "dota", "worlds", "msi",
    ),
}


def _match_hub_suggestions(q: str) -> list[dict]:
    """Match a typeahead query against the built competition hubs (HUB_CONFIGS).

    Returns hub suggestion rows ({type:"hub", text, competition, href, emoji}) for
    hubs whose slug/label/synonym the query is a prefix of (or vice-versa) — so
    "golf", "pga", "mma", "ufc", "boxing", "tennis" surface the /hub/<slug> landing
    as a first-class row. Config-imported lazily to avoid a route↔route import cycle."""
    ql = (q or "").strip().lower()
    if len(ql) < 2:
        return []
    try:
        from app.routes.hub import HUB_CONFIGS
    except Exception:
        return []
    rows: list[dict] = []
    for cfg in HUB_CONFIGS.values():
        terms = {cfg.slug.lower(), cfg.label.lower()} | {
            s.lower() for s in _HUB_QUERY_SYNONYMS.get(cfg.slug, ())
        }
        # Match when the query is a prefix of a hub term (keystroke-friendly) or a
        # term is contained in the query ("ufc fight night" still finds the mma hub).
        if any(t.startswith(ql) or ql in t for t in terms):
            rows.append({
                "type": "hub",
                "text": f"{cfg.title} hub",
                "competition": cfg.slug,
                "href": f"/hub/{cfg.slug}",
                "emoji": cfg.emoji,
            })
    return rows


# LAT-P029 Item 2 (#1494): why this is 200 and not 50.
#
# It was 50, and `/api/events/search` has NO cap at all, so the two surfaces
# disagreed and nothing recorded that as intentional. MEASURED 2026-08-10 on
# deployed master: the gold-set query *"Where will Taylor Swift and Travis Kelce's
# Wedding occur?"* (57 chars) returned **HTTP 422 string_too_long**, boundary exact
# at 50 -> 200 / 51 -> 422. That is a real query from Alex's own search history,
# 422'd on the Instant Answers surface.
#
# What was the cap defending? Not cost. A long `q` feeds `ILIKE '%q%'`, and pg_trgm's
# rule is 3+ consecutive ALPHANUMERICS, not length — a LONGER query is strictly more
# selective and CHEAPER. The measured danger is the opposite end: LAT-P010 clocked the
# 2-char `%re%` at 6,830ms against a seq scan, which is why `min_length=2` plus
# `_has_extractable_trigram` exist. Length was never the risk it was written against.
#
# So the cap is raised, not removed: `q` still becomes a Redis cache key
# (`bainluck:typeahead:{q}`) and an ILIKE pattern, and neither should be unbounded.
# 200 gives ~3.5x headroom over the longest real query measured while keeping both
# bounded. A 200+ character string is not somebody typing in a dropdown.
#
# RESIDUAL, stated rather than left silent: `/search` remains uncapped, so the two
# surfaces still diverge above 200 chars. Bounding `/search` would turn a currently
# working request into a 422, which is a regression this queue is not chartered to
# make — it is carried forward in the report with a recommendation, not fixed here.
_TYPEAHEAD_MAX_QUERY_CHARS = 200

#: How many team rows the typeahead pool query FETCHES, and how many survive into
#: the candidate pool the scorer sees. These are deliberately different numbers.
#: The pool has always been 3; the fetch was also 3, which meant name-duplicates
#: (one school with a row per sport) and individual-sport rows consumed slots and
#: were discarded AFTER the limit, so the effective pool could be 1. Widening only
#: the fetch is free — measured — and leaves the scorer's input size unchanged.
_TEAM_POOL_SIZE = 3
_TEAM_POOL_FETCH_LIMIT = 8

#: The sport keys the scorer counts as prominent (`rank_key`'s third term).
#: Imported rather than re-listed: two copies of this set is one copy that drifts,
#: and the pool would then order by a definition of "prominent" the scorer no
#: longer shares.
_POOL_PROMINENT_SPORT_KEYS = tuple(sorted(_SEARCH_PROMINENT_SPORT_KEYS))


#: When true, `/typeahead` does NOT record the query in `search:trending:24h`
#: (LAT-P078/#1866 — see the suppression site for the measurement).
#:
#: A ContextVar rather than a function parameter ON PURPOSE. FastAPI turns any
#: plain-defaulted parameter in a route signature into a QUERY PARAMETER, so a
#: `suppress_trending: bool = False` argument would let any caller on the public
#: internet opt their own searches out of the trending count — a
#: self-service way to poison, or to hide from, the distribution the warmer
#: heads from. A ContextVar is reachable from the in-process warmer and from
#: nowhere else.
#:
#: `asyncio.gather`/`create_task` copy the current context per task, so the
#: warmer's `width` concurrent `_warm_one` coroutines each get their own value
#: and cannot leak the flag into a real user's request. The failure mode if that
#: were ever wrong is one uncounted user query, never a wrong answer served.
_suppress_trending_write: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "bainluck_typeahead_suppress_trending_write", default=False
)

#: #10225: where the route says what its cache write actually DID, for the one
#: caller that has to report it — the warmer. A dict the CALLER installs and the
#: route fills in, never a value the route sets, because `_warm_one` wraps the
#: route in `asyncio.wait_for`: the route runs in a task holding a COPY of the
#: context, so a `.set()` in there would never reach the warmer, while a mutation
#: of the shared dict does. `None` (every reader request) means nobody is asking.
#:
#: Keys: `"write"` → one of `_TA_CACHE_WRITTEN` / `_TA_CACHE_RETAINED` /
#: `_TA_CACHE_SUPERSEDED`. Absent when the route never reached a write at all
#: (degraded, debug, Redis down) — which the warmer's TTL re-read already grades.
_typeahead_cache_receipt: contextvars.ContextVar[dict | None] = contextvars.ContextVar(
    "bainluck_typeahead_cache_receipt", default=None
)

#: This build's body is now the entry.
_TA_CACHE_WRITTEN = "written"
#: A COMPLETE answer was already the entry, so this outcome-arm-shed build was not
#: stored. The entry keeps its own bytes and its own TTL; nothing was refreshed.
_TA_CACHE_RETAINED = "retained"
#: The entry changed between the read and the conditional write (another writer
#: landed, or it expired), so this build was not stored either.
_TA_CACHE_SUPERSEDED = "superseded"


def _typeahead_cached_body_is_complete(raw) -> bool:
    """Does a stored `/typeahead` entry hold a COMPLETE answer?

    Read from the completeness metadata the body already carries (#1740), not a
    new field: `degraded` is absent or empty exactly when nothing shed. A
    futures-stage loss is never written (LAT-P007), so a stored `degraded` can
    only be the outcome-arm shed. Anything unreadable is NOT complete — the safe
    direction, since the alternative is protecting bytes that are not an answer.
    An absent or empty entry is that case too: `json.loads` refuses both.
    """
    try:
        body = json.loads(raw)
    except Exception:  # noqa: BLE001
        return False
    return (
        isinstance(body, dict)
        and isinstance(body.get("suggestions"), list)
        and not body.get("degraded")
    )


def _typeahead_publish_thinner(rc, key: str, ttl: int, body: str) -> str:
    """Write an outcome-arm-shed `/typeahead` body unless a complete one is there.

    #10225 / LAT-P241's stated residual. A shed build must stay cacheable — a
    term that sheds on every request has no fuller answer to wait for (#3399) —
    but a term that normally completes and sheds ONCE must not replace its own
    complete entry with the thinner one for a whole TTL.

    The judgement and the write are anchored to ONE read. The write goes through
    `setex_if_unchanged` on the exact bytes judged, so a complete answer that
    lands in between survives, a newer thin one is not clobbered, and an entry
    that expired in between is not refilled on a stale reading. A retained entry
    is left exactly as it is: no rewrite, so its TTL is not extended and it does
    not look newly computed — it expires on its own clock, after which the next
    shed build fills the empty slot.

    Raises only what `rc.get` raises; the caller's `try` already owns that.
    """
    from app.utils.event_concept_cache import setex_if_unchanged

    raw = rc.get(key)
    if _typeahead_cached_body_is_complete(raw):
        return _TA_CACHE_RETAINED
    if setex_if_unchanged(rc, key, raw, ttl, body):
        return _TA_CACHE_WRITTEN
    return _TA_CACHE_SUPERSEDED


def _record_trending(q: str) -> None:
    """Count one `/typeahead` query, from EITHER of the route's two exits (#2117).

    🔴 THE HELPER EXISTS BECAUSE THE FUNCTION HAS TWO EXITS AND THE WRITE HAD
    ONE HOME. `typeahead_search` returns early on a cache hit, hundreds of lines
    above the full build's return, and the trending write was the build's LAST
    statement. So the counter that decides what the warmer warms was conditioned
    on whether we had already warmed it: **a warmed term could never be
    re-elected, only displaced by something not yet warmed.** Measured on
    production 2026-08-23 with a paired control — `stanley cup` (warmed, HIT)
    recorded NOTHING while two never-warmed probes each recorded 1.

    THE MIRROR OF #1866, which is why it survived that fix. #1866 stopped the
    warmer voting FOR its own head. Nobody then asked whether a REAL user's vote
    for a warmed term could still land. It could not, so between the two fixes
    the head could only drain — production reads `{"trending": []}` and
    `resolve_head` falls through to `db:search_query_logs:30d` on 40/40 slots.

    ⚠️ **THE GUARD LIVES HERE, INSIDE, and that is the load-bearing detail.**
    Two call sites each carrying their own `if not _suppress_trending_write` is
    gotcha #128 — a rule in two consumers has two verdicts, and the repaired
    copy hides the broken one. It also matters WHICH copy would rot: the warmer
    warms by calling this route, and on a warm pass the entry it is refreshing
    is frequently still live, so **the warmer's own calls are
    disproportionately cache hits**. A hit path that counted without the guard
    would re-open #1866's closed loop on precisely the traffic that closed it,
    and more efficiently than the original bug.

    Fire-and-forget in both directions: a trending counter never fails a user's
    request, and `record_query` swallows its own Redis errors too.
    """
    if _suppress_trending_write.get():
        return
    try:
        from app.tasks.redis_state import get_redis_client
        from app.utils.search_trending import record_query

        record_query(get_redis_client(), q)
    except Exception:
        pass


def _typeahead_shed_stages(futures_shed: bool, outcome_arm_shed: bool) -> list[str]:
    """The stage names `/typeahead` declares in `degraded` (#1740).

    Pure, and module-level rather than inline in the route, for the reason
    `lib/searchAnswerState.ts` gives about its own half of this contract: a
    decision buried in a 2,000-line request handler cannot be tested, and this
    one decides whether a client says "nothing matches that" or "we could not
    finish looking".

    Order is fixed and severity-descending — `futures` loses the whole futures
    stage, `outcome_names` loses only the bonus outcome-name lane — so a reader
    diffing two payloads compares lists, not sets. The names are machine-facing:
    both clients read only the length and neither renders one (notice 34).

    Returns `[]` when nothing shed, which the caller turns into an ABSENT key —
    absent and empty both mean the answer was complete, matching `/search`.
    """
    return [
        stage
        for stage, shed in (
            ("futures", futures_shed),
            ("outcome_names", outcome_arm_shed),
        )
        if shed
    ]


@router.get("/typeahead")
async def typeahead_search(
    q: str = Query(
        ...,
        min_length=2,
        max_length=_TYPEAHEAD_MAX_QUERY_CHARS,
        description="Search query",
    ),
    debug_evidence: bool = Query(
        False,
        description=(
            "Eval-only. Echo the Evidence each suggestion was RANKED on under "
            "`_evidence`. Never cached, in either direction. Adds no field to "
            "the default response and changes no ordering."
        ),
    ),
    debug_timing: bool = Query(False, description="Return per-stage timings in ms"),
    db: AsyncSession = Depends(get_db),
    # LAT-P118: injected by FastAPI from the annotation, with a default of None
    # ONLY so the three in-process callers (`typeahead_warmer` and two suites)
    # keep working unchanged. `None` reads as a person — see
    # `_request_is_automation` — which is the pre-LAT-P118 behaviour, and the
    # warmer is covered by its ContextVar regardless.
    #
    # 🔴 THE ANNOTATION MUST BE BARE `Request`, NOT `Optional[Request]`. FastAPI
    # special-cases the Request type by `lenient_issubclass`, which a `Union`
    # fails, so `Optional[Request]` is routed to the pydantic field builder
    # instead and the app dies at IMPORT time with "Invalid args for response
    # field". Written down because the safer-looking annotation is the broken
    # one. `test_fastapi_really_injects_the_request_despite_the_default` pins the
    # injection itself: the whole channel is silently dead without it, and a dead
    # suppression looks exactly like a clean table.
    request: Request = None,
):
    """
    Lightweight typeahead search for the search bar.

    Returns up to 8 suggestions: matching teams, upcoming events, and futures.
    Much faster than the full search endpoint — no aggregation or pagination.

    `debug_evidence=1` additionally returns `_evidence`: the exact `Evidence`
    tuples the scorer ranked on, positionally aligned with `suggestions`.

    WHY THE ECHO EXISTS. The offline harness
    (`scripts/evals/search_offline_rerank.py`) projects a ranking change by
    re-ranking a captured production response. But this endpoint STRIPS its
    ranking inputs before responding — `_derived`, `_aliases` and
    `_outcome_names` are evidence, not payload, and shipping 40 outcome strings
    per keystroke is the reason they go. So a response capture could never
    reconstruct what was ranked, and the harness silently substituted
    `name` + `kind` and called the result a floor. Measured on v3804 it was not
    a floor: it re-ranked production's own output DOWN from 35/44 to 30/44,
    losing five team probes whose MC0 lived in the stripped aliases.

    An eval flag is the honest fix. The alternative — the harness inferring
    evidence from display text — is a second implementation of
    `_typeahead_evidence` that drifts, which is the defect one layer up.
    """
    import json as _json
    from app.tasks.redis_state import get_redis_client

    # LAT-P098/#1866: AN EVAL CALL IS NOT A USER'S INTENT, AND MUST NOT VOTE.
    #
    # The debug flags already mean "this answer is not interchangeable with a
    # user's" on BOTH cache directions (read and write, below). The trending
    # zset is the third direction and it was missed, so every measurement probe
    # cast a real vote into the distribution that decides what the warmer warms.
    #
    # MEASURED 2026-08-27, LAT-P098, `GET /api/events/search/trending`:
    #
    #     celtics         62   <- the only real user traffic in the top five
    #     emmy             9   <- LAT-P097 done-bar probe
    #     wimbledon        8   <- LAT-P097 done-bar probe
    #     hurricane        8   <- LAT-P097 done-bar probe
    #     tour de france   6   <- LAT-P097 done-bar probe
    #
    # Four of the top five were one lane's own cold probes, and `emmy` was still
    # being served warm FIVE HOURS after its last touch against a 65 s TTL —
    # i.e. it had been elected into the warmer's 40-term head and was being
    # rebuilt every ~37 s. The head is a fixed 40 slots, so those are slots a
    # real user's term is not holding, and the displaced term pays ~4 s.
    #
    # 🔴 THIS IS #1866's CLOSED LOOP THROUGH AN UNGUARDED DOOR, and it had
    # already been SEEN: `test_typeahead_trending_cache_hit_2117.py`'s header
    # records `zzq obscure probe lat82` and `qqx another probe` doing the same
    # thing on 2026-08-23 — "THEY ARE THE DISTRIBUTION and the warmer will spend
    # 2 of 40 slots on them" — and it was written down as a transient footnote
    # rather than fixed. It recurred four days later and took ranks 2-5.
    #
    # WHY THE INSTRUMENTS' OWN ARITHMETIC DID NOT CATCH IT: they priced the
    # contamination against `search_query_logs`' 30-day head (a cut near 65
    # votes) while writing to the `search:trending:24h` zset, whose rank 2 sits
    # at 9. `resolve_head` blends BOTH sources, ~20 slots each, so a probe needs
    # single-digit votes to buy a warm slot, not 65. A contamination budget
    # priced against the wrong distribution is not a budget.
    #
    # ⚠️ SET-ONLY, NEVER AN `else`. `typeahead_warmer` sets this same ContextVar
    # to True before calling this route in-process; assigning `bool(debug_*)`
    # here would clobber the warmer's own suppression and re-open #1866 proper.
    # `test_the_warmer_suppression_is_never_clobbered_by_a_non_debug_call` pins
    # exactly that, and it is the load-bearing half of this fix.
    #
    # LAT-P118: `_request_is_automation` joins the condition so the ORIGIN CHANNEL
    # is ONE rule with TWO consumers rather than a rule that happens to be honoured
    # on `/search`. Gotcha #128 is exactly this shape and it has already cost this
    # surface once: `search_head_warmer` filtered its head for attested traffic
    # while `typeahead_warmer` read the same table whole, and the repaired copy hid
    # the broken one for weeks. A caller declaring itself machine traffic must stop
    # voting in BOTH sinks or it has not stopped voting.
    if debug_evidence or debug_timing or _request_is_automation(request):
        _suppress_trending_write.set(True)

    _cache_key = f"bainluck:typeahead:{q.lower().strip()}"
    # A debug-evidence answer NEVER touches the cache, in either direction. It
    # must not read a normal entry (it would return without `_evidence` and the
    # harness would silently capture a low-fidelity row), and it must not write
    # one (a user typing that prefix would be served the eval payload for the
    # full 45s TTL). Same reasoning as LAT-P007's degraded-answer rule: an
    # answer produced under different rules is never interchangeable in a cache.
    #
    # LAT-P054: `debug_timing` joins it on the READ side for a reason specific to
    # what it measures. A cached entry carries no `debug_timing` key, so serving
    # one would answer a timing request with SILENCE — indistinguishable from a
    # stage that cost nothing (gotcha #53: an absent field and a zero field must
    # never read the same). The instrument would then under-report exactly the
    # path #1866 is about, which is the miss.
    #
    # LAT-P134: `_force_cache_rebuild` joins the READ condition and ONLY the read
    # condition. It is the warmer saying "do not answer me from the entry I am
    # here to replace" — the write below must still fire, or the warmer warms
    # nothing. See the ContextVar's own comment for why the hole it removes was
    # mispriced by two orders of magnitude.
    if not debug_evidence and not debug_timing and not _force_cache_rebuild.get():
        try:
            _rc = get_redis_client()
            _cached = _rc.get(_cache_key)
            _hit = _json.loads(_cached) if _cached else None
        except Exception:
            # Redis down, or a corrupt entry: fall through and rebuild. Both
            # were already this block's behaviour and both must stay.
            _hit = None
        if _hit is not None:
            # #2117: COUNT BEFORE RETURNING. This is the exit the trending write
            # could not see, and the reason a warmed term became uncountable.
            #
            # OUTSIDE the try above, on purpose. Inside it, an exception from
            # this call would skip the `return` and silently convert a cache HIT
            # into a full cold build — a counter defect traded for a latency
            # one, on the hottest path in the API. `_record_trending` swallows
            # its own errors, so this is belt and braces; the ordering is what
            # makes that claim structural instead of a promise about a callee.
            #
            # Only on the HIT branch: a miss falls through and is counted at the
            # other exit, so counting here as well would double every query.
            _record_trending(q)
            _hit = await attach_typeahead_collections(db, _hit)
            return _hit

    # LAT-P007: start the request budget AFTER the cache read — a cache hit has
    # already returned above and never touches the database.
    _ta_deadline = time.monotonic() + (_TYPEAHEAD_DEADLINE_MS / 1000.0)

    # LAT-P054/#1866: per-stage attribution, opt-in only (`?debug_timing=1`), so
    # the normal response shape is untouched. Same shape as `/search`'s at the
    # top of `search_events`.
    #
    # WHY THIS EXISTS. #1866 measured a 1.16-2.29s p50 on the cache-MISS path
    # against a `<150ms p50` budget this file states twice — but there was no
    # way to say WHICH stage spent it, so every causal claim about the miss was
    # an inference. The one hypothesis that could be tested from outside has
    # been REFUTED (LAT-P054, n=16): zero-result queries, which do no per-result
    # assembly at all, are 1.37x SLOWER than result-bearing ones (p50 1.778s vs
    # 1.297s), so the cost is in the match/scan phase, not in assembly. That
    # narrows it to these query stages and is exactly why they are marked
    # separately.
    #
    # NOTE the interaction with `debug_evidence`: that flag bypasses the cache
    # in BOTH directions, so `?debug_evidence=1&debug_timing=1` is a guaranteed
    # miss-path timing and needs no TTL wrangling to reproduce one.
    _ta_stage_ms: dict[str, int] = {}
    _ta_t0 = time.perf_counter()

    def _ta_mark(label: str) -> None:
        nonlocal _ta_t0
        _ta_stage_ms[label] = round((time.perf_counter() - _ta_t0) * 1000)
        _ta_t0 = time.perf_counter()

    now = datetime.now(timezone.utc)

    # T2-3 (#5060): the reader's explicit question, and the SUBJECT it was asked
    # of. `None` for every generic query, which is the overwhelmingly common case
    # and leaves everything below exactly as it was.
    #
    # RESOLVED FIRST, before `pattern`, because `_q_identity` is the string every
    # IDENTITY-resolving step below must read. The rule for the rest of this
    # function is one line long: **`_q_identity` identifies, `q` echoes.** A site
    # that decides WHICH rows exist or WHICH entity the reader means takes the
    # subject; a site that logs, or that echoes the query back to the client,
    # takes what the reader actually typed. Substituting at some identity sites
    # and not others is the two-rules trap this file keeps naming — it leaves the
    # same defect alive on whichever arm was missed, which is exactly how the
    # outcome arm below was found still dark on `patriots playoffs`.
    #
    # WHY IDENTITY MUST RESOLVE ON THE SUBJECT, measured on this tree: the
    # multi-word arm below builds `team_filter` as an AND over every term, so
    # `patriots playoffs` requires one team row matching BOTH "patriots" and
    # "playoffs". No team owns a name containing "playoffs", so the team pool
    # comes back EMPTY and no ranking change downstream can promote a row the
    # query never returned. The more precisely the reader asked, the fewer
    # answers existed. `_strip_search_scaffolding` does not save it: it is a
    # no-op under three terms, and none of the seven scaffold words are in
    # `_SEARCH_SCAFFOLDING` anyway (checked, not assumed).
    #
    # This is the ruling-041 amendment and its exact limit. Identity is still
    # resolved on OWNED EVIDENCE by the same filters and the same scorer — the
    # only change is WHICH STRING is handed to them. Nothing here classifies who
    # the reader means; it removes a question the reader asked from the string
    # used to find the thing they asked it about.
    _ta_intent = parse_intent(q)
    _q_identity = _ta_intent.subject if _ta_intent else q
    # #9834: club short forms (`man utd`, `bvb`) name the club — the same
    # rewrite, at the same identity site, as `/search`.
    _q_identity = expand_club_short_forms(_q_identity)
    # #11617: and a person's reviewed initials name the person, as `/search`.
    _person_alias = resolve_reviewed_person_alias(q)
    if _person_alias is not None:
        _q_identity = _person_alias.canonical_name
    # #9527: the same subject with a matchup connector dropped, for the sites
    # that ask whether the reader named the teams and for the ranker. Read
    # `_matchup_subject` for why those, and only those.
    _q_matchup = _matchup_subject(_q_identity)

    # The recall pattern for the futures OUTCOME arm
    # (`FuturesOutcome.name ILIKE pattern`). On the subject, because it is a
    # recall filter and not an ordering key: no outcome on earth is named
    # "patriots playoffs", so on the raw query this arm matched nothing and the
    # dropdown silently lost every market a reader reaches through an outcome
    # name. Same class as the team filter, one arm further out.
    pattern = f"%{_q_identity}%"
    suggestions = []

    terms = _strip_search_scaffolding(_q_identity.strip().split())  # #993 Slice C
    terms = _strip_search_scaffolding(_clean_search_terms(terms))
    is_multi_word = len(terms) > 1
    ta_expanded = _apply_search_synonyms(expand_search_terms(terms))  # #993 Slice C

    # Collect sport alias keys from any term. #4126: the SAME resolver /search
    # uses, so tournament names reach the dropdown too. This file's own comments
    # record that /search and /typeahead drifted for three cycles by keeping two
    # copies of one rule; there is one copy now.
    sport_alias_keys, _ = _resolve_sport_aliases(ta_expanded)

    # FTS query with expansions
    ta_fts_q = " ".join(exp if exp else term for term, exp in ta_expanded)
    # The participant-name arms never read a person-name award's singular, and
    # skip their FTS half for one (`_names_person_name_award`): `oscars` reached
    # a tennis match through `%oscar%` inside "Boscardin".
    ta_event_expanded = _event_arm_expanded(ta_expanded)
    ta_event_fts_ok = not _names_person_name_award(ta_expanded)

    if is_multi_word:
        event_term_conditions = []
        team_term_conditions = []
        futures_term_conditions = []
        for (term, exp), (_, ev_exp) in zip(ta_expanded, ta_event_expanded):
            # #9306: `_build_round_word_ilike` is `_build_expanded_ilike` for
            # every term but the four round words, which must be whole words.
            event_term_conditions.append(or_(
                _build_round_word_ilike(Event.home_team_name, term, ev_exp),
                _build_round_word_ilike(Event.away_team_name, term, ev_exp),
            ))
            # #7381: word-START, not anywhere. See `_build_word_start_ilike` for
            # the measurement and for why the dropdown takes a weaker rule than
            # `/search`'s whole-word one. Both branches of this `if` carry it —
            # `nba champion` is a head query and lands HERE, not in the else.
            team_term_conditions.append(or_(
                _build_word_start_ilike(Team.name, term, exp),
                _build_word_start_ilike(Team.abbreviation, term, exp),
                _build_word_start_ilike(cast(Team.alternate_names, String), term, exp),
            ))
            futures_term_conditions.append(
                _build_round_word_ilike(FuturesMarket.name, term, exp)
            )
        ilike_event_names = and_(*event_term_conditions)
        ilike_event_filter = ilike_event_names
        team_filter = and_(*team_term_conditions)
        ilike_futures_filter = and_(*futures_term_conditions)
    else:
        term, exp = ta_expanded[0]
        ev_exp = ta_event_expanded[0][1]
        ilike_event_names = or_(
            _build_round_word_ilike(Event.home_team_name, term, ev_exp),
            _build_round_word_ilike(Event.away_team_name, term, ev_exp),
        )
        ilike_event_filter = ilike_event_names
        if sport_alias_keys:
            ilike_event_filter = or_(ilike_event_names, Sport.key.in_(sport_alias_keys))

        # #7381: word-START, not anywhere — `nba` must stop offering "Tornado
        # Pekanbaru". Same rule as the multi-word branch above.
        team_filter = or_(
            _build_word_start_ilike(Team.name, term, exp),
            _build_word_start_ilike(Team.abbreviation, term, exp),
            _build_word_start_ilike(cast(Team.alternate_names, String), term, exp),
        )
        ilike_futures_filter = _build_round_word_ilike(FuturesMarket.name, term, exp)

    # Combine FTS + ILIKE for events and futures
    fts_event_names = or_(
        _fts_filter(Event.home_team_name, ta_fts_q),
        _fts_filter(Event.away_team_name, ta_fts_q),
    ) if ta_event_fts_ok else false()
    fts_event_f = fts_event_names
    if sport_alias_keys:
        fts_event_f = or_(fts_event_names, Sport.key.in_(sport_alias_keys))
    event_team_filter = or_(fts_event_f, ilike_event_filter)

    # The broadcast slot, as on /search (`_BROADCAST_SLOT_ALIASES`). It REPLACES
    # the arm above rather than widening it: `monday night football` reached the
    # dropdown only through `football`'s bare league arm, which offered Thursday's
    # NFL game and two college games under tonight's, and `mnf` offered nothing.
    _ta_slot, _ta_slot_consumed = _resolve_broadcast_slot(ta_expanded)
    if _ta_slot:
        _ta_slot_rest = [
            (t, e) for t, e in ta_event_expanded if t.lower() not in _ta_slot_consumed
        ]
        _, _ta_slot_league_words = _resolve_sport_aliases(_ta_slot_rest)
        event_team_filter = and_(
            _broadcast_slot_scope(_ta_slot),
            *[
                or_(
                    _build_expanded_ilike(Event.home_team_name, t, e),
                    _build_expanded_ilike(Event.away_team_name, t, e),
                )
                for t, e in _ta_slot_rest
                if t.lower() not in _ta_slot_league_words
            ],
        )
    # #4411's or-last arm recalls on PARTICIPANT NAMES ONLY — the sport-alias
    # arm is deliberately left out. With it in, `us open` (an alias, naming no
    # participant) would drag every finished match of the tournament into a
    # second query on most keystrokes, all of it then thrown away by the
    # promotion test. Excluding it makes the wasted work not happen rather than
    # happen and be discarded, and it is the same predicate the admission test
    # below applies in Python, so the two cannot disagree about what "the query
    # named this row" means.
    event_name_filter = or_(fts_event_names, ilike_event_names)

    # #4847: the game-card half of #4728/#4809 arriving on the DROPDOWN. `pats`
    # and `niners` resolved the team row and five markets here and offered zero
    # of the reader's games, because this rail matches the denormalised
    # `Event.home_team_name`/`away_team_name` and never joins `teams`, so an
    # alias on `teams.alternate_names` is invisible to it — the same hole #4809
    # closed one surface over. Measured on production 2026-09-10 20:1xZ:
    #
    #     q         team   futures   EVENT
    #     pats      1      5         0
    #     niners    1      5         0
    #     patriots  3      3         1  <- and it is the CRICKET side
    #
    # The arms go into BOTH filters, and both are load-bearing — this was
    # measured, not assumed, and the two acceptance queries are answered by
    # DIFFERENT halves:
    #
    #   * `niners` by the upcoming pool. `San Francisco 49ers @ Los Angeles
    #     Rams` is 2026-09-11 00:35Z, inside this pool's now+7d window.
    #   * `pats` by the or-LAST arm ONLY. The Patriots' next game is 2026-09-20,
    #     NINE DAYS OUT and outside that window, so `event_team_filter` alone
    #     leaves the reported symptom exactly as it is. What answers the query
    #     is last night's `New England Patriots @ Seattle Seahawks`
    #     (2026-09-10 00:20Z, completed) through `_last_match_query` — which is
    #     #4411's "next-or-last" rule doing precisely what it was written for.
    #
    # Kept out of the branches above so the no-nickname path — every query but a
    # curated handful — compiles byte-identical SQL and pays nothing on a
    # per-keystroke endpoint. Unlike the sport-alias arm excluded from
    # `event_name_filter` just above, a nickname NAMES A PARTICIPANT, so it
    # belongs in the or-last recall by that clause's own rule rather than in
    # spite of it.
    #
    # Additive by construction: OR arms can only ADD rows, and `patriots` is not
    # a curated key at all (`team_nickname_event_expansions()` has six entries,
    # all colloquial), so the cricket control above cannot move.
    # The arms come from `_team_nickname_event_arms` — the SAME builder `/search`
    # uses, not a second copy of the rule — and the Python admission test below
    # reads the same rewrites through `_team_nickname_event_rewrites`.
    _ta_nickname_arms = _team_nickname_event_arms(terms)
    if _ta_nickname_arms:
        event_team_filter = or_(event_team_filter, *_ta_nickname_arms)
        event_name_filter = or_(event_name_filter, *_ta_nickname_arms)
    _ta_club_phrase_arms = _club_phrase_event_arms(terms)
    if _ta_club_phrase_arms:
        event_team_filter = or_(event_team_filter, *_ta_club_phrase_arms)
        event_name_filter = or_(event_name_filter, *_ta_club_phrase_arms)

    # #9333: the round's games, from the same builder `/search` uses. Upcoming
    # pool only: a round names no participant, so the or-last arm's admission
    # test would discard them anyway.
    # #9578: and every round in progress for `playoffs` / `mlb playoffs`.
    _ta_rounds, _ta_round_consumed = _resolve_postseason_games(terms)
    if _ta_rounds:
        _ta_round_rest = [
            (t, e) for t, e in ta_event_expanded if t.lower() not in _ta_round_consumed
        ]
        _, _ta_round_league_words = _resolve_sport_aliases(_ta_round_rest)
        event_team_filter = or_(
            event_team_filter,
            and_(
                or_(*[_postseason_round_event_scope(r) for r in _ta_rounds]),
                *[
                    or_(
                        _build_expanded_ilike(Event.home_team_name, t, e),
                        _build_expanded_ilike(Event.away_team_name, t, e),
                    )
                    for t, e in _ta_round_rest
                    if t.lower() not in _ta_round_league_words
                ],
            ),
        )

    # LAT-P140: the two halves go in as SEPARATE arms of the UNION built below,
    # not as one OR'd arm. `_futures_name_arms` carries the measurement; the short
    # version is that after `ix_futures_name_fts_open` landed, the OR still made
    # the planner abandon both GINs on common prefixes (`chi` 1,250 ms) and the
    # split costs each half on its own selectivity (`chi` 22.9 ms, same rows).
    futures_name_arms = _futures_name_arms(ilike_futures_filter, ta_fts_q)

    # --- Collect candidates into separate pools (all 3 queries run) ---
    _TIER_LABELS = {1: "Championship", 2: "Conference", 3: "Award", 4: "Division", 5: "Prop"}

    # 1. Teams
    #
    # Ruling 041: `alternate_names` is SELECTED now, not only filtered on. The
    # recall arms above have always matched it (`_build_expanded_ilike` over
    # `Team.alternate_names`), but the column never reached the scorer, and the
    # short name is the whole reason a team can win at all. "Boston Red Sox" is
    # only an MC1 token match for `red sox`, which loses the within-class kind
    # tie to any market that also mentions the Red Sox — while the alias
    # "Red Sox" is an MC0 exact match, which loses to nothing. That is what the
    # ruling means by "team floor": teams sit at the bottom of kind order and
    # win by matching BETTER, so withholding the evidence they'd win on turns
    # the floor into a ceiling. Measured: `red sox` and `yankees` both regressed
    # to a player-props market without this.
    # The ORDER BY is a RECALL decision, not a ranking one, and the distinction
    # is what makes it safe to differ from ruling 041's tier-lexicographic order:
    # `_s_rank` re-ranks whatever lands here, so this clause cannot decide the
    # final order — it can only decide who gets to be a candidate at all.
    #
    # It used to be `ORDER BY Team.name LIMIT 3`, and alphabetical order spent
    # the three slots before reaching the team anyone meant. Measured on
    # production 2026-08-13 — `bruins` matches 9 rows, and the first three
    # alphabetically are three sport-variants of ONE school:
    #
    #     1 Belmont Bruins   basketball_ncaab  |  4 Boston Bruins  icehockey_nhl
    #     2 Belmont Bruins   basketball_wncaab |  5 Providence Bruins
    #     3 Belmont Bruins   baseball_ncaa     |  6-9 UCLA Bruins x4
    #
    # so Boston was never FETCHED, and the name-dedup below then collapsed the
    # three Belmont rows into one — a pool of 3 slots yielding ONE candidate.
    # `patriots` is the same shape (New England is 7th of 9). No ranking change
    # can promote a row the query never returned.
    #
    # Prominence is the discriminator because match CLASS does not discriminate
    # here: "Bruins" is an owned alias of Belmont, Boston AND UCLA, so all three
    # are MC0 and the scorer itself separates them on `prominence` (rank_key's
    # third term). Ordering the pool by the same signal puts the row the scorer
    # would pick INTO the pool.
    #
    # Priced before it was chosen (EXPLAIN ANALYZE on production, n=7, median
    # server-side execution): `bruins` 11.20ms -> 12.27ms, and the broadest
    # 2-char query `an` (355 matched rows) 11.29ms -> 14.19ms. Against a warm
    # endpoint at ~230-300ms that is under 1%. Two cheaper-than-expected
    # findings drove the shape: raising the LIMIT is FREE (17.62ms at LIMIT 3 vs
    # 16.00ms at LIMIT 10 — the sort input is the whole match set either way, so
    # the limit only trims output), while an alias-exact CASE arm costs +5ms
    # because it re-casts `alternate_names` to text per row. So the limit rises
    # and the alias arm stays out.
    team_prominence_order = case(
        (Sport.key.in_(_POOL_PROMINENT_SPORT_KEYS), 0),
        else_=1,
    )
    # Same substitution, same reason (T2-3): this orders the team fetch by exact
    # name then prefix, and on `patriots playoffs` the unsubstituted string
    # matches neither arm, so the row the scorer needs is not in the LIMIT.
    _q_norm = _q_identity.strip()
    team_name_order = case(
        (func.lower(Team.name) == _q_norm.lower(), 0),
        (Team.name.ilike(f"{_escape_like(_q_norm)}%", escape="\\"), 1),
        else_=2,
    )
    # #9272: a curated nickname recalls its own row — see the helper. #9842:
    # the words as typed, as at `/search`.
    _ta_team_nickname_rows = _team_nickname_team_arms(_q_identity.split())
    if _ta_team_nickname_rows:
        team_filter = or_(team_filter, *_ta_team_nickname_rows)
    team_query = (
        select(Team.id, Team.name, Team.slug, Team.abbreviation, Team.sport_id, Team.logo_url_small, Team.alternate_names, Sport.key.label("sport_key"), Team.standings_updated_at)
        .join(Sport, Team.sport_id == Sport.id, isouter=True)
        .where(team_filter)
        .order_by(
            *_team_nickname_team_order(_ta_team_nickname_rows),
            team_prominence_order, team_name_order, Team.name,
        )
        .limit(_TEAM_POOL_FETCH_LIMIT)
    )
    # LAT-P007/#1494: the outcome-name arm is NON-CORRELATED, and it is SKIPPED
    # for a sub-3-character query. Both measured in production 2026-08-08.
    #
    # (1) The correlated form. `FuturesMarket.outcomes.any(...)` compiles to an
    # EXISTS re-probed per candidate row of `futures_markets` (730K rows) against
    # `futures_outcomes` (3.2M rows / 3 GB). /search replaced exactly this with a
    # non-correlated IN in #993's Slice-Speed; /typeahead never got the change.
    # For `%rec%`: correlated 3,468ms -> non-correlated 66.8ms, **52x, on
    # IDENTICAL results** (n=254 either way). It is set-identical, so there is no
    # recall or precision consequence — only the plan changes.
    #
    # (2) The sub-3-char skip. `min_length=2`, so the endpoint's MINIMUM allowed
    # query is also its worst case, and it is the first thing every user fires.
    # A 2-char infix pattern is unservable by a pg_trgm GIN (no complete trigram
    # is extractable), so `%re%` seq-scans 3 GB: that arm ALONE measured 8,633ms,
    # and the endpoint measured **12.06s** for `q=re`. The cliff is at exactly the
    # trigram boundary, across six independent stems — 2-char 4.4-12.1s vs 3-char
    # 1.85-2.67s — so it is pattern length, not query popularity.
    #
    # This is NOT a recall trade, and that was checked by LOOKING rather than
    # assuming. For `re`, 17 of the 20 visible rows came from this arm alone, and
    # all 17 were substring accidents: "3M Open Winner" (golfer Lamp-re-cht),
    # "Pro Baseball Champion" (Baltimo-re), "Nobel Peace Prize Winner 2026"
    # (Gute-rre-s), "Champions League Winner" (Villar-re-al). Not one is a
    # plausible answer to "re". At two characters an outcome substring matches
    # inside almost any name, so the arm is a noise generator that costs 8.6s.
    #
    # The market NAME arm still runs at 2 chars — a title match at least describes
    # the thing being suggested. Scoped to the WHOLE query, not to individual
    # terms: LAT-P006 pins that a short term still FILTERS inside a multi-term AND
    # (`us recession` must not admit "Euro area growth"), and this must not
    # contradict that guard.
    #
    # LAT-P013 widened the predicate here in lockstep with /search. The two
    # surfaces sharing a CONSTANT was not enough to keep them in agreement — they
    # have to share the RULE. `d'or` is 4 characters, so the old length test
    # admitted it on both paths while pg_trgm could serve neither.
    #
    # LAT-P143: HELD BACK rather than appended. This is the one arm measured to
    # cost 6-14 s, so it does not join the union until it has proved it can be
    # served inside its own budget — see `_resolve_typeahead_outcome_arm` below.
    # The subject, because this gates the recall `pattern` two lines down and
    # the two must agree: testing the raw query for an extractable trigram while
    # filtering on the subject would shed the arm on exactly the queries the
    # subject was computed to rescue.
    _ta_q_compact = _q_identity.strip()

    # #9306: a round word matches an outcome only as a whole word, as on
    # /search — `alds` put "Florida Governor winner?" (Byron Donalds) in the
    # dropdown. The condition is also the probe's, so the two cannot disagree.
    _ta_outcome_arm = None
    _ta_outcome_cond = None
    if _has_extractable_trigram(_ta_q_compact):
        _ta_outcome_cond = (
            _outcome_whole_word(_ta_q_compact)
            if _ta_q_compact.lower() in _TEAM_PREFIX_REFUSED_TOKENS
            else FuturesOutcome.name.ilike(pattern)
        )
        _ta_outcome_arm = FuturesMarket.id.in_(
            _outcome_market_ids(_ta_outcome_cond)  # #4437 (Decide 89-A)
        )

    _ta_open_now = (
        # #10769: the same inline constant as `_futures_open_now`.
        FuturesMarket.status == _FUTURES_OPEN_STATUS_SQL,
        or_(
            FuturesMarket.resolution_date.is_(None),
            FuturesMarket.resolution_date >= now,
        ),
        # #4914: and the game itself is not already over — the dropdown stops
        # offering a decided question at 100%. Same helper as /search's
        # `_futures_open_now`, deliberately: one predicate, both surfaces.
        _futures_game_already_played(),
    )
    # #4437: the outcome arm needs nothing the teams and games lookups produce,
    # so a reader's request starts it here, on a session of its own, and collects
    # it where it has always joined the futures stage. Its own bound and shed
    # rules are unchanged; only the wait overlaps. `None` = it runs in place, on
    # `db`, exactly as before (see the helper for when).
    _ta_outcome_beside = _typeahead_start_outcome_arm_beside(
        db, _ta_outcome_arm, _ta_open_now, _ta_deadline, pattern, _ta_outcome_cond
    )
    _ta_mark("setup")
    team_result = await db.execute(team_query)
    _ta_mark("teams_query")
    team_pool = []
    teams_seen = set()
    _ta_team_rows = team_result.all()
    # #8523 — no club by NAME: is the query a rostered player's full name?
    # `patrick mahomes` offered five novelty markets that list him as an
    # outcome and no Kansas City Chiefs. His club, fetched by id with the same
    # columns, goes through the SAME loop below (individual-sport skip, #4489
    # collapse, cap), and carries his name as a private alias: that is what the
    # scorer reads (`query_is_entity_name` -> the entity-team kind), exactly as a
    # club's own `alternate_names` would. As `team_pool[0]` it is also the lead
    # team, so the #5201 arm below fetches its next game with no new code.
    #
    # The index, not `_roster_player_team_query`: this runs on every keystroke,
    # and every `patrick m`, `patrick ma`, ... is a two-word miss.
    _ta_roster_alias = None
    if not any(not _is_individual_sport(r.sport_key) for r in _ta_team_rows):
        _ta_roster_key = _roster_player_name_key(_q_identity)
        if _ta_roster_key is not None:
            try:
                _ta_roster_ids = await _roster_player_team_ids(db, _ta_roster_key)
                if _ta_roster_ids:
                    _ta_team_rows = (
                        await db.execute(
                            select(
                                Team.id, Team.name, Team.slug, Team.abbreviation,
                                Team.sport_id, Team.logo_url_small,
                                Team.alternate_names, Sport.key.label("sport_key"),
                            )
                            .join(Sport, Team.sport_id == Sport.id, isouter=True)
                            .where(Team.id.in_(_ta_roster_ids))
                            .order_by(Team.name, Team.id)
                        )
                    ).all()
                    _ta_roster_alias = _ta_roster_key
            except Exception as exc:  # noqa: BLE001 — a rescue, never load-bearing
                # `q` withheld from the log (CodeQL: user text reaching a log).
                logger.warning("typeahead roster rescue failed: %s", exc)
                await _recover_search_session(db, _ta_deadline)
        _ta_mark("roster_rescue")
    # #4489: collapse same-name rows BEFORE the pool cap, choosing the club's own
    # competition — `ajax` led the dropdown with the women's Champions League row
    # because the fetch order decided it. The cap and the individual-sport skip
    # keep their old meaning: the pool the scorer sees is still 3, and a name
    # group still takes the slot its first member would have taken.
    for row in _pick_team_row_per_name([
        row
        # #14073: a catch-all copy of a college row of this list is not a second team.
        for row in drop_generic_copies_of_college_rows(
            _ta_team_rows,
            get_name=lambda row: row.name,
            get_sport_key=lambda row: row.sport_key,
        )
        # Skip individual-sport "teams" (tennis/MMA/golf/boxing players)
        if not _is_individual_sport(row.sport_key)
    ]):
        if len(team_pool) >= _TEAM_POOL_SIZE:
            # The pool the scorer sees is unchanged at 3. Only the FETCH widened,
            # so name-duplicates and individual-sport rows are absorbed before
            # they can eat a slot instead of after.
            break
        teams_seen.add(row.name)
        team_pool.append({
            "type": "team",
            "text": row.name,
            "abbreviation": row.abbreviation,
            "logo": row.logo_url_small,
            "team_id": row.id,
            "team_slug": row.slug,
            "sport_key": _normalize_team_sport_key(row.sport_key),
            # Private: scorer evidence only, popped before the response.
            "_aliases": _team_row_aliases(row)
            + ([_ta_roster_alias] if _ta_roster_alias else []),
        })

    # 2. Events (live/upcoming) — with team logos
    event_query = (
        select(Event)
        .join(Sport, Event.sport_id == Sport.id)
        .options(
            selectinload(Event.sport),
            selectinload(Event.home_team),
            selectinload(Event.away_team),
        )
        .where(
            event_team_filter,
            # #9493: live/scheduled on #5030's floor, plus a match that started
            # today and is `suspended` (`/search` has always admitted it).
            _typeahead_event_pool_window(now),
            Event.commence_time <= now + timedelta(days=7),
            # #2263 / CERT-439: the dropdown is the FIRST search surface a person
            # touches, and it takes four slots. Two of them spent on one game is
            # the whole complaint, arriving a keystroke earlier than `/search`.
            not_a_proven_duplicate(),
        )
        .order_by(
            # #9493: first, so a suspended row only fills slots nothing else took.
            _typeahead_suspended_last(),
            # Q438: live-AND-started. This pool serves its status through
            # `served_event_status`, so ordering on the raw column would sort a
            # row above the field that the same payload prints as `scheduled`.
            live_first_order(now),
            Event.commence_time.asc(),
        )
        .limit(_EVENT_POOL_FETCH_LIMIT)
    )
    _ta_mark("teams_assemble")
    event_result = await db.execute(event_query)
    _ta_mark("events_query")
    _ta_rows = event_result.scalars().all()

    # #4411, the "or-LAST" half of Alex's rule ("the player's next-or-last
    # match"). The query above is upcoming-only, so a player between fixtures
    # contributes NO event candidate at all and the dropdown fills with his
    # props — which is the reported bug in its worst form: `alcaraz` returned
    # five props and no match, his most recent being `completed` hours earlier.
    # Promoting the entity cannot help a candidate that was never built, so the
    # ranking half of #4411 is inert without this.
    #
    # Deliberately a SECOND query, never a widening of the first: a row that has
    # already started is what a reader wants LEAST while an upcoming one exists,
    # and merging the two windows would let a finished match outrank tonight's.
    #
    # The trigger is the ABSENCE OF A NAMED PARTICIPANT, not the emptiness of
    # the pool (CERT-2392). Emptiness was the wrong test and production proved
    # it: `sinner` fills the upcoming pool with two live Counter-Strike fixtures
    # whose roster is called "Sinners", so `if not _ta_rows` never fired and the
    # player's own match could not be reached no matter how the pool was ranked.
    # A pool that is full of somebody else is exactly as empty, for this
    # purpose, as a pool with nothing in it.
    #
    # Only rows the query NAMES are admitted from the second query, which is
    # what keeps this from becoming "show finished matches whenever nothing is
    # on". `us open` names no participant, so it admits nothing and the arm is
    # inert for every tournament, league and sport query.
    # #4847: a curated nickname NAMES the participant as surely as the canonical
    # token does — `pats` is what a Patriots fan types — so the test reads the
    # same rewrites the recall arms were built from. Without this half the arm
    # above is inert code on a per-keystroke path in BOTH directions: the
    # or-last query would fetch `New England Patriots @ Seattle Seahawks` and
    # this predicate would immediately discard it, and the primary pool's own
    # Patriots rows would fail the `if not any(...)` gate below and fire a second
    # query that was not needed.
    #
    # The SPORT SCOPE travels with the rewrite, exactly as it does in SQL
    # (`Sport.key == sport_key`). Dropping it here would admit `St Kitts & Nevis
    # Patriots` — a real Caribbean Premier League side and a genuine whole-word
    # match for the rewritten token — as an answer to `pats`, which is the
    # precise wrong answer `team_nickname_event_expansions` scopes itself to
    # avoid. A Python test looser than the arm that fetched the row is how a
    # promotion test stops meaning what the recall predicate meant.
    _ta_nickname_admissions = _team_nickname_event_admissions(terms)
    _ta_club_phrase_admissions = _club_phrase_event_admissions(terms)

    def _ta_names_participant(ev) -> bool:
        names = (ev.home_team_name, ev.away_team_name)
        # The SUBJECT (T2-3): this asks whether the reader NAMED a participant,
        # which is an identity question. "red sox tonight" names the Red Sox.
        if query_names_participant(_q_matchup, names):
            return True
        if _ta_club_phrase_admissions and any(
            query_names_participant(rewritten, names)
            for rewritten in _ta_club_phrase_admissions
        ):
            return True
        return _nickname_names_participant(
            _ta_nickname_admissions,
            ev.sport.key if ev.sport else None,
            names,
        )

    # `None` = the arm never ran, which is a THIRD state and not the same fact as
    # "ran and was not armed" (#4506). A probe that cannot tell those apart reads
    # every fast keystroke as a success.
    _ta_last_match_plan: dict | None = None
    if not any(_ta_names_participant(ev) for ev in _ta_rows):
        # #4506: the generic plan Postgres caches for this arm after five
        # executions costs 86% of an `nfl` keystroke on production. The context
        # manager says why, and restores `auto` before the futures stages run.
        #
        # T2-2 (#5059): both fallback arms run inside ONE guard. They are the
        # same query shape — a parameterised text predicate with an abort-early
        # `ORDER BY commence_time LIMIT n` — so the or-NEXT arm is exposed to
        # exactly the plan-cache pathology #4506 measured at 618ms median, and a
        # second `async with` would pay two more GUC round-trips on the hottest
        # path to buy nothing.
        async with _forced_custom_plan(db, read_back=debug_timing) as _ta_plan:
            # NEXT BEFORE LAST, because Alex's rule is "the live game, else the
            # next, else the last finished" and this is where the middle term
            # lives (#5059). Only the rows that NAME the participant count as
            # having answered — the same test the pool above was gated on, so a
            # namesake in another league cannot suppress the or-LAST arm.
            _ta_next = (
                await db.execute(_next_match_query(event_name_filter, now))
            ).scalars().all()
            _ta_next = [ev for ev in _ta_next if _ta_names_participant(ev)]
            _ta_mark("next_match_query")
            # SHORT-CIRCUITED, not merged. If the team has a real next fixture
            # there is nothing for a finished game to answer, and skipping the
            # second query keeps the common repaired case at the one-query cost
            # this branch has always paid. A team with no future fixture at all
            # (an eliminated club, a dissolved side) pays both and still gets
            # #4411's answer.
            #
            # #8428: EXCEPT FOR A MATCHUP. `dallas washington` names both sides
            # of the next fixture, and a reader who types two teams is asking
            # about the pairing — the Jan 10 rematch AND the Sep 20 game they
            # just played. The short-circuit above used to drop the played one
            # while the full results page (30-day `days_back`) showed both.
            # Only a query that names EACH side separately re-opens the arm
            # (`query_names_both_sides`), so `cowboys` still pays one query.
            _ta_matchups = [
                ev for ev in _ta_next
                if query_names_both_sides(
                    _q_matchup, ev.home_team_name, ev.away_team_name
                )
            ]
            _ta_last = []
            if not _ta_next or _ta_matchups:
                _ta_last = (
                    await db.execute(_last_match_query(event_name_filter, now))
                ).scalars().all()
                _ta_last = [ev for ev in _ta_last if _ta_names_participant(ev)]
                if _ta_next:
                    # The PREVIOUS MEETING of a pairing already on the page,
                    # and only one: not either club's last game against anybody
                    # else, and not the same two cities in another sport
                    # (Wings v Mystics answers `dallas washington` too).
                    _ta_last = [
                        ev for ev in _ta_last
                        if any(_same_pairing(ev, nx) for nx in _ta_matchups)
                    ][:_MATCHUP_LAST_MEETING_LIMIT]
        _ta_last_match_plan = _ta_plan
        # STAMPED ONLY WHEN IT RAN. An unconditional mark writes
        # `last_match_query: 0` for an arm that was short-circuited, and "cost
        # nothing" is a different claim from "never executed" — the same third
        # state `_ta_last_match_plan`'s `None` is documented to preserve above.
        # A probe that cannot tell them apart reads the repaired path as an
        # or-LAST arm that got suspiciously fast.
        if not _ta_next or _ta_matchups:
            _ta_mark("last_match_query")
        # PREPENDED, not appended. `_ta_events[:_EVENT_POOL_SIZE]` truncates the
        # pool BEFORE anything is scored, so a Jannik match sitting behind four
        # esports fixtures would be cut on its way to the scorer and the ship
        # would fail in a way that looks like a ranking bug and is not one.
        # #8428: a matchup's last meeting sits directly behind the NEXT one,
        # not behind every later fixture of the pairing — an MLB series ten
        # days out is four rows, and the pool keeps four.
        _ta_rows = [*_ta_next[:1], *_ta_last, *_ta_next[1:], *_ta_rows]

    # #5201: the arm above admits only rows the query NAMES — and a NAMESAKE
    # names it. `bruins` resolves Boston Bruins into slot 0 while the pool holds
    # *San Diego State Aztecs at UCLA Bruins*, so `_ta_names_participant` is True,
    # the gate never opens, and the reader is shown one club's card above another
    # club's fixture. Boston's own next game (2026-09-30, three of them inside
    # the horizon) was unreachable by any path. Re-measured on production at
    # 12:49Z on the day this shipped, screenshot in `artifacts-lane1-246/`.
    #
    # 🔴 `celtics` USED TO BE THE SECOND SPECIMEN AND IS NOT ANY MORE. #5201 filed
    # it as the same shape (Boston's card above Celtic FC's fixture); at 13:37Z,
    # after #5059's window half went live, `celtics` served four Boston games and
    # no Celtic FC one. `celtic` singular resolves CELTIC into slot 0 — its own
    # fixtures are in the pool, so this arm never fires there. The specimen was a
    # measurement with a timestamp, not a property, and a comment that keeps
    # quoting a repaired case teaches the next reader the wrong mechanism.
    #
    # 🔴 ADDITIVE, AND THAT IS THE DESIGN. Nothing above is re-gated: every query
    # that worked this morning fetches exactly the rows it fetched then, in the
    # same order, and CERT-2392's meaning ("a pool full of somebody else is as
    # empty as an empty pool") is untouched. This arm can only ADD the resolved
    # team's own fixture when the pool has none — which is why it is safe to key
    # it on a team the scorer has not ranked yet.
    #
    # WHICH QUERIES NEWLY MATCH (the question `_next_match_query`'s docstring
    # tells every future edit here to ask): exactly those that resolve a team
    # into the pool AND hold no fixture of that team. A query with no team at all
    # — `sinner`, `alcaraz`, `us open`, every individual sport, which
    # `_is_individual_sport` keeps out of the pool by design — leaves
    # `_ta_lead_team` None and never reaches the arm. A team already answered by
    # its own fixture short-circuits on the `any(...)` below at zero query cost.
    #
    # THE LEAD ROW IS `team_pool[0]`, not a fresh notion of "what the reader
    # meant". The pool is ordered by prominence and then exactness precisely so
    # that "the row the scorer would pick" is IN it (see the fetch above), and
    # prominence is `rank_key`'s third term — the same signal the scorer uses to
    # separate namesakes that are all MC0. Deriving a second answer here is how
    # the card in slot 0 and the game beneath it would come to disagree again,
    # which is the whole bug.
    #
    # Priced before it was chosen: EXPLAIN ANALYZE on production 2026-09-11 for
    # Boston Bruins, 2.07ms execution / 4.03ms planning, every one of the four
    # predicate arms an index scan (`ix_events_home_team_id`, `..._away_team_id`,
    # `..._home_team_name`, `..._away_team_name` under one BitmapOr). It is NOT
    # wrapped in `_forced_custom_plan` for the reason the arm above gives for not
    # opening a second one: two more GUC round-trips on the hottest path. #4506's
    # pathology is a generic plan chosen for a parameterised TEXT predicate; this
    # arm has no text predicate, and its planning cost is already measured.
    _ta_lead_team = team_pool[0] if team_pool else None

    def _ta_is_lead_team_fixture(ev) -> bool:
        """Does this row belong to the team the reader resolved?

        The same disjunction the query uses, so the gate and the arm cannot
        disagree about what counts as the team's own fixture — a gate looser
        than its query fires forever, a gate tighter than its query never fires.
        """
        if _ta_lead_team is None:
            return False
        return (
            ev.home_team_id == _ta_lead_team["team_id"]
            or ev.away_team_id == _ta_lead_team["team_id"]
            or ev.home_team_name == _ta_lead_team["text"]
            or ev.away_team_name == _ta_lead_team["text"]
        )

    # `None` = the arm never ran, the third state `_ta_last_match_plan` above is
    # documented to preserve (#4506): "ran and found nothing" is a different fact
    # from "was never armed", and a probe that cannot tell them apart reads a
    # team with no fixture at all as a repair that fired.
    _ta_lead_team_row_ids: set[int] = set()
    if _ta_lead_team is not None and not any(
        _ta_is_lead_team_fixture(ev) for ev in _ta_rows
    ):
        _ta_lead_rows = (
            await db.execute(
                _lead_team_next_match_query(
                    _ta_lead_team["team_id"], _ta_lead_team["text"], now
                )
            )
        ).scalars().all()
        _ta_mark("lead_team_next_match_query")
        _ta_lead_team_row_ids = {ev.id for ev in _ta_lead_rows}
        # PREPENDED, for the same reason the arm above prepends: the pool is
        # truncated to `_EVENT_POOL_SIZE` before anything is scored, and this row
        # exists only because four namesake fixtures were already ahead of it.
        _ta_rows = [*_ta_lead_rows, *_ta_rows]
    # #4615: the lead team's own fixtures ALREADY in the pool are its games too.
    # The arm above marks only rows it fetched itself, so a fixture the pool
    # already held was scored as a plain `event` and served under its own props:
    # `dodg` on production 2026-09-25 gave Dodgers, four "Nth Inning Winner"
    # markets, then tonight's game. Gated on the team being the entity the query
    # names (`query_resolves_team`), so `angel`/`new` keep ruling 041.
    if _ta_lead_team is not None and query_resolves_team(
        _q_matchup, _typeahead_evidence(_ta_lead_team, _q_matchup)
    ):
        _ta_lead_team_row_ids |= {
            ev.id for ev in _ta_rows if _ta_is_lead_team_fixture(ev)
        }
        # #9211: the game this team finished TODAY, right behind its live or next
        # game (the query's docstring has the specimen). Same gate as the line
        # above, so only a query that IS the team pays the extra ~2 ms, and it is
        # skipped when an arm above already fetched today's result.
        _ta_day_start = _recent_final_window_start(now)  # #10186: same window
        if not any(
            ev.status in ("completed", "closed")
            and ev.commence_time is not None
            and ev.commence_time >= _ta_day_start
            and _ta_is_lead_team_fixture(ev)
            for ev in _ta_rows
        ):
            _ta_finals = await _lead_team_finals_with_latest_fallback(
                db, _ta_lead_team["team_id"], _ta_lead_team["text"], now
            )
            _ta_mark("lead_team_todays_final_query")
            if _ta_finals:
                _ta_lead_team_row_ids |= {ev.id for ev in _ta_finals}
                _ta_rows = _place_todays_finals(
                    _ta_rows,
                    _ta_finals,
                    lambda ev: (
                        ev.status in ("live", "scheduled")
                        and _ta_is_lead_team_fixture(ev)
                    ),
                )

    event_pool = []
    # #9550: the facts of the row behind each event suggestion, by id, so the
    # settled verdict is gated on the row's own score rather than the
    # suggestion's (which carries a score only once the row is finished).
    # PLAIN DATA, never the ORM row: the futures-timeout recovery below rolls
    # the session back after this loop, which expires every live row (gotcha #6).
    _ta_event_rows: dict[int, object] = {}
    # #2580 is #2623 seen through this dropdown: typing "Alcaraz" offered the
    # same first-round match twice, "Alcaraz at Faria 5:00 PM" beside "Carlos
    # Alcaraz at Jaime Faria 5:10 PM". Same collapse, same helper.
    _ta_events, _ = collapse_duplicate_fixtures(_ta_rows)
    # #9102: and the same twin fold /search runs, before the pool cut, so a
    # twin cannot spend one of the four slots.
    _ta_events = _typeahead_fold_twins(_ta_events, _ta_lead_team_row_ids)
    # #16536: nor a coming game that cannot be played any more.
    _ta_events = await without_unplayable(db, _ta_events)
    # #8488: a team query drops the fixtures only the stemmer admitted (`angels`
    # -> "Los Angeles Sparks"). Before the pool cut, so the slot goes to a row
    # that names the team; the helper says why substring and nickname rows stay.
    # #5082: and the substring rows only an infix admitted (`pats` -> "Tamara
    # Korpatsch"), the event twin of #7381's word-start team arm.
    if _ta_lead_team is not None:
        _ta_events = [
            ev for ev in _ta_events
            if not _typeahead_stem_only_event(
                (ev.home_team_name, ev.away_team_name),
                ta_expanded,
                _ta_lead_team["text"],
                _ta_names_participant(ev) or ev.id in _ta_lead_team_row_ids,
            )
            and not _typeahead_infix_only_event(
                (ev.home_team_name, ev.away_team_name),
                ta_expanded,
                _ta_names_participant(ev) or ev.id in _ta_lead_team_row_ids,
            )
        ]
    # #9435: and the lead team's own fixtures go first, so the cut below
    # cannot drop a game that was fetched and marked as the team's.
    _ta_events = _typeahead_lead_fixtures_first(_ta_events, _ta_lead_team_row_ids)
    for event in _ta_events[:_EVENT_POOL_SIZE]:
        _ta_event_rows[event.id] = _typeahead_settlement_facts(event)  # #9550
        home = event.home_team
        away = event.away_team
        _ta_served_status = served_event_status(
            event.status, event.commence_time, datetime.now(timezone.utc)
        )
        event_pool.append({
            "type": "event",
            "text": _typeahead_event_text(
                event.away_team_name,
                event.home_team_name,
                event.sport.key if event.sport else None,
            ),
            "event_id": event.id,
            "status": _ta_served_status,
            # #9226: a finished row carries its result. This pool is the only
            # one that can hold a finished row (the fuzzy pool below selects
            # live/scheduled only). `getattr`: the route's session-double
            # rigs build rows without score columns.
            **_typeahead_final_score(
                _ta_served_status,
                getattr(event, "home_score", None),
                getattr(event, "away_score", None),
            ),
            # #9208: a called-off row carries ESPN's word, as the team brief does.
            **_typeahead_stoppage(_ta_served_status, getattr(event, "period", None)),
            "sport_key": event.sport.key if event.sport else None,
            "commence_time": event.commence_time.isoformat() if event.commence_time else None,
            "home_logo": home.logo_url_small if home else None,
            "away_logo": away.logo_url_small if away else None,
            # Private: scorer evidence only, popped before the response. The
            # PARTICIPANT fields, not `text` — `text` is the assembled matchup
            # ("X at Y") and a query matching it proves only that the words are
            # on the row somewhere. #4411 promotes on what the row IS.
            "_participants": [event.home_team_name, event.away_team_name],
            # #4986: the ROUTE's own verdict on the #4411 question, carried to
            # the scorer instead of left to be recomputed there from a weaker
            # input. `_participants` holds the two DISPLAY names, so a scorer
            # reading only that can never learn that `niners` names the 49ers —
            # the nickname is in the curated table, not in the name. The recall
            # arm already knows (it is why the row is here at all), and until
            # #4847 shipped, the question could not arise: no nickname query
            # returned a game to mis-rank.
            #
            # 🔴 This must be `_ta_names_participant` and not a fresh test. The
            # sport scope lives inside it, and a promotion test looser than the
            # recall arm that fetched the row is exactly how `pats` would come
            # to promote `St Kitts & Nevis Patriots` — see
            # `_nickname_names_participant`, which says the same thing about
            # its own half and is the reason that helper takes a `sport_key`.
            #
            # #5201: OR the row was fetched BY THE READER'S OWN TEAM. The rule
            # above is that a promotion test must never be LOOSER than the recall
            # arm that fetched the row; `_lead_team_next_match_query` selects on
            # `team_id` (or the team's exact full name) and nothing else, which
            # is strictly TIGHTER than any name test — so this row is the
            # participant's by construction and the flag follows from the FETCH,
            # not from a second opinion about the text.
            #
            # It is not decoration. The arm fires precisely when the pool is full
            # of somebody else's fixtures, so a row it adds that does not carry
            # the flag ranks behind them and is cut by `_EVENT_POOL_SIZE` — the
            # ship would fetch the right game and still not show it. Any query
            # that resolves its team through an alias or a curated nickname the
            # row's own display names do not contain is in that state; the id is
            # what fetched it, so the id is what should promote it.
            "_names_participant": (
                _ta_names_participant(event) or event.id in _ta_lead_team_row_ids
            ),
            # #8523: the player's name, on his club's own fixture, as the same
            # private alias his club carries. The flag above promotes the KIND;
            # it cannot lift the CLASS, and the class comes first: "Kansas City
            # Chiefs at Miami Dolphins" holds no word of `patrick mahomes`, so
            # the game scored MC5 and served LAST, under five novelties that
            # list him as an outcome (MC4) — production 2026-09-25 05:5xZ. With
            # the alias it is MC0, directly under the club. Lead-team fixtures
            # only: that is the team the name resolved to.
            #
            # #5082: and the club's own aliases, for the same reason. `niners`
            # is an alias of San Francisco, not a word of "Denver Broncos at San
            # Francisco 49ers", so the 49ers' game ranked under "Niners Chemnitz
            # at Tofas SK Bursa", whose NAME carries the word (production
            # 2026-09-28 21:4xZ). Rows the route marked as the resolved team's
            # (`_ta_lead_team_row_ids`) only, so `angel`/`new` keep ruling 041;
            # and only an alias the query IS, whole (`query_is_entity_name`, the
            # test that makes the club the entity). A partly typed alias stays
            # off the game: `dodg` against "Dodgers" would tie the game with the
            # club on class and lift it above the club (#4615).
            "_aliases": [
                *(
                    [_ta_roster_alias]
                    if _ta_roster_alias and _ta_is_lead_team_fixture(event)
                    else []
                ),
                *(
                    a
                    for a in (
                        (_ta_lead_team or {}).get("_aliases") or []
                        if event.id in _ta_lead_team_row_ids
                        else []
                    )
                    if query_is_entity_name(_q_identity, (a,))
                ),
            ],
        })

    # 3. Futures (sports + non-sports, deduplicated)
    # selectinload outcomes so the typeahead can carry the ANSWER (top_outcomes)
    # — the projection is built before the Redis cache write below, so this DB
    # cost is cache-miss-only (protects the <150ms p50 budget). #993 Slice A.
    # #993 L2-45: league-token recall — SAME clause /search uses, so the dropdown
    # fetches the correct-league market ("nba mvp" → NBA "MVP Winner", ticker
    # kxnba%, no "nba" in the name) that the shared reranker then surfaces over the
    # WNBA substring-cousin. Prefix LIKE (index-friendly) — keystroke-budget-safe.
    ta_futures_where = [*futures_name_arms]


    ta_league_ticker_match = _build_league_ticker_match(ta_expanded)
    if ta_league_ticker_match is not None:
        ta_futures_where.append(ta_league_ticker_match)

    # LAT-P029 Item 1 (#1494): the SAME alias arms as /search. Both surfaces were
    # measured missing this class together, and events.py's own comment at the
    # `_build_league_ticker_match` helper records that /search and /typeahead
    # "had drifted, which is how /search kept the defect for three cycles after
    # /typeahead's twin was fixed". One helper, both callers, no second copy.
    ta_futures_where.extend(_alias_futures_arms(terms))
    # #14073: which of those rows is the board of the whole question, for "super bowl
    # ads" and "super bowl halftime". A subset of the arms above: no row is added.
    _ta_alias_lead_arms = _alias_lead_futures_arms(terms)

    # #4728: nicknames, same helper both surfaces — the drift this file's own
    # `_build_league_ticker_match` comment warns about is how /search kept a defect
    # for three cycles after /typeahead's twin was fixed.
    ta_futures_where.extend(_team_nickname_futures_arms(terms))

    _ta_reader_override_arms = _reader_name_override_futures_arms(
        ta_expanded, allow_prefix=True
    )
    _ta_reader_override_arms += _plain_total_title_futures_arms(q)  # #14642
    ta_futures_where.extend(_ta_reader_override_arms)
    # #11617: recall only. The arms above also lead the dropdown's order, and a
    # title that merely holds the initials must not pass the person's own markets.
    ta_futures_where.extend(_person_alias_literal_futures_arms(q, _person_alias))
    _ta_topic_arms = _topic_category_futures_arms(ta_expanded)
    ta_futures_where.extend(_ta_topic_arms)
    # #14073: a winner question leads with the board that says who wins, here as on
    # /search: the same arms, recalled and (below) first into the pool. Only once
    # every word of the event is long enough for the name index to serve, so a
    # keystroke in the middle of a word ("who will win the su") costs nothing.
    _ta_winner_arms = (
        _winner_question_futures_arms(ta_expanded, q)
        if all(
            _has_extractable_trigram(t)
            for t, _e in ta_expanded
            if t.lower() not in WINNER_WORDS
        )
        else []
    )
    ta_futures_where.extend(_ta_winner_arms)

    # LAT-P007: UNION, not OR — the LAT-P006 treatment, same reasoning, same
    # measurement rail. A top-level OR blocks the hash-semi-join transformation,
    # so the arms degrade to subplans probed against a seq scan of
    # `futures_markets`. Measured on `rec`: OR 9,682ms -> UNION 2,414ms, same 990
    # rows. UNION and OR are set-identical, so recall and precision are preserved
    # by construction. Filters pushed into each arm (AND distributes over UNION);
    # kept on the outer query as deliberate redundancy.
    # `_ta_open_now` is defined above the teams lookup (#4437): the outcome arm
    # starts there, beside it.
    # #4437: the arms carry only the two CHEAP open-now filters. The third,
    # `_futures_game_already_played()` (correlated NOT EXISTS over events, twins
    # and group siblings), is applied once, to a bounded ordered slice, below —
    # measured on "we" (Nov 7) it cost 280 ms proving 1,627 candidates open
    # before the `LIMIT 20` kept 20 of them.
    _ta_cheap_open_now = _ta_open_now[:2]
    # LAT-P143: resolve the held-back outcome arm FIRST, under its own bound, and
    # fold it in as a plain id list. `[]` is a real answer (the arm matched no open
    # market) and contributes nothing; `None` means it could not be served in time
    # and the request answers without it — with every other arm intact, which is
    # what it used to lose.
    # LAT-P241/#3399: TWO shed states, not one, because they lose different
    # amounts and only one of them is the sticky-wrong-answer LAT-P007 was
    # written about. `_ta_degraded` means the FUTURES STAGE itself was lost;
    # `_ta_outcome_arm_shed` means only the bonus outcome-NAME lane was. The
    # cache write below is gated on the first alone — see the block there for
    # the measurement that separates them.
    _ta_degraded = False
    _ta_outcome_arm_shed = False
    _ta_mark("events_assemble")
    if _ta_outcome_arm is not None:
        _ta_outcome_ids = await (
            _ta_outcome_beside
            if _ta_outcome_beside is not None
            else _resolve_typeahead_outcome_arm(
                db, _ta_outcome_arm, _ta_open_now, _ta_deadline, pattern=pattern,
                outcome_cond=_ta_outcome_cond,
            )
        )
        # ONE mark, labelled by outcome — the same grammar as
        # `futures_query` / `futures_query_TIMED_OUT` below, and for the same
        # reason: a second mark straight after the first would record ~0 ms and
        # attribute the arm's whole cost to the label that says it SUCCEEDED.
        if _ta_outcome_ids is None:
            _ta_mark("futures_outcome_arm_SHED")
            _log_search_partial_part(
                part="outcome_names",
                reason="shed",
                elapsed_ms=_typeahead_outcome_arm_budget_ms(),
                endpoint="typeahead",
            )
            logger.error(
                "typeahead outcome arm SHED for %r after %dms — the dropdown is "
                "answering without its outcome-name matches, but WITH its market "
                "name, ticker and alias matches",
                _log_safe(q),
                # #10225: the bound that applied, not the reader's constant.
                _typeahead_outcome_arm_budget_ms(),
            )
            # LAT-P241/#3399: the BONUS-lane flag, not the futures-stage one.
            # This branch loses outcome-NAME matches and keeps market name,
            # ticker and alias matches — the log line one line up says exactly
            # that. It does not make the answer uncacheable.
            _ta_outcome_arm_shed = True
        else:
            _ta_mark("futures_outcome_arm")
            if _ta_outcome_ids:
                ta_futures_where.append(FuturesMarket.id.in_(_ta_outcome_ids))

    _ta_arm_selects = [
        select(FuturesMarket.id).where(arm, *_ta_cheap_open_now)
        for arm in ta_futures_where
    ]
    if len(_ta_arm_selects) > 1:
        _ta_candidates = union(*_ta_arm_selects).subquery()
        _ta_candidate_filter = FuturesMarket.id.in_(select(_ta_candidates.c.id))
    else:
        _ta_candidate_filter = FuturesMarket.id.in_(_ta_arm_selects[0])

    # #4723: the dropdown's candidate pool gets the two QUERY-RELEVANCE keys it
    # has never had. Until now this ORDER BY was `market_tier`, `volume` — a
    # market-QUALITY prior and a popularity prior, neither of which is about what
    # the user typed — so the pool that reaches `_rerank_search_futures` was
    # chosen by trading volume, and the reranker can only reorder the twenty rows
    # SQL already picked. That is LAT-P033's page-boundary argument (`fed`: 7 of
    # 20 junk, 300+ name matches below the cut) applied to the surface that never
    # got the fix.
    #
    # MEASURED on production 2026-09-10, the served dropdown:
    #
    #   q=nfl   1 NFL market + 4 i-NFL-ation      q=nba   1 NBA + WNBA/Caribbea-n
    #   q=ipo   pool led by Vuelta a Espana         (Tri-nba-go), Vuelta a Espana
    #
    # 🔴 ORDERING ONLY, and the same reasoning as #4572 one surface over: neither
    # key enters a WHERE clause. `ta_futures_where`, the UNION arms and
    # `_ta_candidate_filter` above are byte-identical, so recall cannot move and
    # LAT-P037's refusal of prefix MATCHING is untouched — see the block at
    # `_futures_prefix_order_keys` in `search_events` for the full argument.
    #
    # TWO KEYS, WHOLE-LEXEME FIRST, and the order between them is the measurement
    # rather than a preference. #4723 proposed the prefix key alone; measured on
    # production it is WORSE THAN LIVE on `fed` (73 log hits), because `fed:*`
    # prefixes `feder` and hands slots 0-3 to "Next German federal election
    # winner?", "Brazil Federal District Governor winner?" — the exact
    # Con-fed-eration/Fed-erico class `_expanded_tsquery` documents. The
    # whole-lexeme key sits above it and answers 5/5 Federal Reserve markets.
    # Same on `nfl`: prefix-alone trades i-NFL-ation for Netflix (NFLX), which
    # genuinely IS a prefix; the word key puts the five real NFL markets first.
    #
    # This is the cheap analogue of `search_events`'s `_futures_name_tier` +
    # `futures_search_rank` pair. A boolean `@@` rather than a `ts_rank_cd`
    # because this surface is on a keystroke budget (LAT-P007/LAT-P143 bound this
    # exact stage) and the pool only needs the name matches SEPARATED from the
    # substring collisions, not ordered among themselves — `market_tier` and
    # `volume` below still do that, and the reranker sorts the survivors by
    # volume anyway.
    #
    # `_expanded_tsquery`, not the `ta_fts_q` string beside it: that string is
    # `exp if exp else term`, so an expansion REPLACES its term, which is #1732
    # verbatim and would zero this key for every expanded query.
    #
    # 🔴 BOTH KEYS SIT BEHIND ONE BOUNDARY, AND IT IS A LATENCY GATE, not tidiness.
    #
    # MEASURED on production 2026-09-10, `%re%` over open futures, INTERLEAVED
    # across four rounds because a paired run reads as signal when it is ordering
    # bias (the trap #4572 fell into and had to re-measure):
    #
    #     baseline   899 / 465 / 524 / 397 ms
    #     + word key 1875 / 2189 / 1248 / 1077 ms
    #
    # 2-4x, every round. A sub-trigram query matches most of the table, so the
    # keys are computed per candidate row over a huge candidate set — and this is
    # the surface that fires on every keystroke, where LAT-P010/LAT-P013 already
    # measured 12.06s for `q=re` and the stage sheds rather than waits. Paying
    # that to reorder a query with no word to be right about is the wrong trade
    # twice over.
    #
    # So the boundary is `_last_token_prefix_tsquery`'s own None contract — the
    # `_has_extractable_trigram` cliff this surface already treats as its ONE
    # boundary (LAT-P013/LAT-P037 replaced `len(term)` with the alnum-run rule so
    # a second copy could not drift). Below it NOTHING is appended and the
    # compiled SQL is byte-identical to before #4723, so `re`, `la` and `ai`
    # cannot have regressed in ordering OR in latency: there is nothing to
    # regress. Above it the same measurement shows no cost — `fed` 35.6 -> 35.9ms.
    _ta_futures_name_vector = func.to_tsvector(
        _SEARCH_TS_CONFIG_SQL, func.coalesce(FuturesMarket.name, "")
    )
    # Unweighted, unlike `search_events`'s `_futures_name_vector`: `setweight`
    # exists to feed `ts_rank_cd`, and these keys only TEST with `@@`, where the
    # weight cannot change the answer. This is the exact vector `_fts_filter`
    # builds for the recall arms, so the keys order on the same text the
    # candidate set was matched on.
    # T2-3 — the ONE identity-adjacent site on this path that deliberately keeps
    # the RAW query, so the next reader does not "fix" it. This is an ORDER key,
    # not a filter, and what it orders is which markets survive
    # `_TYPEAHEAD_FUTURES_POOL`. The reader's question word is the best available
    # signal for WHICH market answers them: on `patriots playoffs` the raw query
    # floats "…make the Playoffs" up the pool, and on the subject alone that
    # market would compete on "patriots" against every other Patriots market and
    # could be cut by the LIMIT. The promotion downstream cannot rescue it —
    # `promote_answering_rows` orders a page, it can never admit a row the query
    # did not return. Recall is unaffected either way: `_ta_candidate_filter` is
    # built from `terms`, which is already the subject.
    _ta_futures_prefix_tsquery = _last_token_prefix_tsquery(q)
    _ta_futures_relevance_order_keys = (
        []
        if _ta_futures_prefix_tsquery is None
        else [
            # WHOLE-LEXEME FIRST — see the measurement above.
            _ta_futures_name_vector.op("@@")(_expanded_tsquery(ta_expanded)).desc(),
            # Then the prefix, by the SAME helper /search and the teams surface
            # call — never a second copy of the rule.
            _ta_futures_name_vector.op("@@")(_ta_futures_prefix_tsquery).desc(),
        ]
    )

    _ta_futures_postseason_key = _futures_postseason_now_order_key(
        terms, datetime.now(timezone.utc)
    )
    _ta_futures_postseason_order = (
        [] if _ta_futures_postseason_key is None else [_ta_futures_postseason_key.asc()]
    )
    # #9333: a round name fetches the round's series markets before the name
    # collisions that would otherwise fill the window.
    _ta_futures_round_key = _futures_postseason_round_order_key(terms)
    if _ta_futures_round_key is not None:
        _ta_futures_postseason_order.append(_ta_futures_round_key.asc())

    _ta_reader_override_order = (
        [case((or_(*_ta_reader_override_arms), 0), else_=1).asc()]
        if _ta_reader_override_arms
        else []
    )
    _ta_topic_core_arms = _topic_core_futures_arms(ta_expanded)
    _ta_topic_order = (
        [
            case(
                (or_(*_ta_topic_core_arms), 0),
                (or_(*_ta_topic_arms), 1),
                else_=2,
            ).asc()
        ]
        if (_ta_topic_arms and _ta_topic_core_arms)
        else [case((or_(*_ta_topic_arms), 0), else_=1).asc()]
        if _ta_topic_arms
        else []
    )
    # #14073: the winner boards of a winner question enter the pool first, the
    # shortest title ahead (the event's own board, as on /search). [] otherwise.
    _ta_winner_order = (
        [
            case((or_(*_ta_winner_arms), 0), else_=1).asc(),
            case(
                (or_(*_ta_winner_arms), func.char_length(FuturesMarket.name)),
                else_=0,
            ).asc(),
        ]
        if _ta_winner_arms
        else []
    )
    # #14073: the board of a side-market search enters the pool ahead of its dozens of
    # yes-or-no slices, as it leads the window on /search. [] otherwise.
    _ta_alias_lead_order = (
        [case((or_(*_ta_alias_lead_arms), 0), else_=1).asc()] if _ta_alias_lead_arms else []
    )
    _ta_futures_order = (
        # #9340: the same postseason-in-progress key /search orders by.
        *_ta_futures_postseason_order,
        *_ta_winner_order,
        *_ta_alias_lead_order,
        *_ta_topic_order,
        *_ta_reader_override_order,
        *_ta_futures_relevance_order_keys,
        FuturesMarket.market_tier.asc().nulls_last(),
        FuturesMarket.volume.desc().nulls_last(),
    )
    # #4437: the same rows, cheaper. Order the candidates under the cheap
    # filters and keep the first `_TYPEAHEAD_OPEN_NOW_SLICE`; run the full
    # statement (every filter, same order, same LIMIT) on that slice alone.
    # Exact, not approximate: if the slice yields the whole pool it is the same
    # top 20, because a row outside the slice ranks below all of them; if it
    # yields fewer and the slice was full, the full statement runs as before.
    _ta_slice_query = (
        select(FuturesMarket.id)
        .where(_ta_candidate_filter, *_ta_cheap_open_now)
        .order_by(*_ta_futures_order, FuturesMarket.id)
        .limit(_TYPEAHEAD_OPEN_NOW_SLICE)
    )
    futures_query = (
        select(FuturesMarket)
        .options(selectinload(FuturesMarket.outcomes))
        .where(
            _ta_candidate_filter,
            *_ta_open_now,
        )
        .order_by(*_ta_futures_order)
        # LAT-P143: ONE constant with the outcome arm's own limit. The two being
        # equal is the whole proof that splitting the arm out is set-identical.
        .limit(_TYPEAHEAD_FUTURES_POOL)
    )
    # LAT-P007: bound the one expensive stage, and NEVER cache a degraded answer.
    #
    # The futures stage is the only one that has ever been slow here (teams 42ms,
    # events 105ms, futures up to 8.6s pre-fix). On a timeout the transaction is
    # aborted, so recovery is mandatory rather than optional: two fuzzy-fallback
    # queries still run after this point and would fail on the poisoned session.
    # The three suggestion pools are already plain dicts by now, so the rollback
    # cannot expire anything (gotcha #6).
    #
    # LAT-P143: `_ta_degraded` is initialised and `events_assemble` is marked
    # further up, BEFORE the outcome arm resolves — the arm issues a query, and
    # leaving the mark here would bury its whole duration inside `events_assemble`.
    # That is the same mis-attribution the `futures_query_TIMED_OUT` label below
    # exists to prevent, one stage earlier.
    await _apply_search_statement_timeout(db, _ta_deadline)
    try:
        futures_result = await _typeahead_sliced_futures(db, _ta_slice_query, futures_query)
        _ta_mark("futures_query")
    except Exception as exc:  # noqa: BLE001
        if not _is_query_timeout(exc):
            raise
        # Attribute the time the timeout ITSELF burned, under a distinct label.
        # Without this the elapsed time silently lands in the next stage's mark
        # and `futures_assemble` would appear to cost seconds on precisely the
        # requests where the futures stage is the known problem.
        _ta_mark("futures_query_TIMED_OUT")
        logger.error(
            "typeahead futures TIMED OUT for %r — the dropdown is answering "
            "without its futures suggestions", _log_safe(q)
        )
        await _recover_search_session(db, _ta_deadline)
        futures_result = None
        _ta_degraded = True
    # #993 typeahead parity: the SAME reranker /search uses (name-match priority +
    # volume + narrower-scope + wrong-league demotion) — so the dropdown surfaces
    # the entity's real correct-league market instead of a cross-category novelty
    # or a substring-cousin league before the 5-item cut. Shared helpers end-to-end
    # (query recall + rerank) → the two paths agree (L2-45).
    #
    # THE SPORT SIGNAL HERE COMES FROM THE TEAM POOL, NOT THE FACET TALLY (#5082,
    # reversing #7259's "pass nothing" after the twin was re-measured). /search's
    # `_resolved_sport_category` is `_search_sport_facets`' grouped tally over the
    # matched EVENT set, which this endpoint never runs. #7259 left this call
    # without a category because (1) that signal is absent and (2) the defect
    # did not manifest: `astros` kept its LNBP cousin below a tier-1 MLB row.
    # (2) stopped holding: production 2026-09-25, `dodg` resolved only the Los
    # Angeles Dodgers and served a tier-5 `auto` market, "Will Dodge release a
    # new Challenger Hellcat before 2027?", in row 2 above the Dodgers' own
    # markets. The team pool already answers "what sport is this query" when the
    # resolved teams agree, and `_typeahead_team_sport_category` puts each key
    # through the SAME translation as /search's facet, so the two surfaces share
    # one map. `giants` (MLB and NFL) and every team-less query pass None, and
    # the call is then byte-for-byte the old one.
    _ta_futures_rows = (
        list(futures_result.scalars().unique().all())
        if futures_result is not None
        else []
    )
    # #10024: `dodgers world series` / `chiefs super bowl` — the board's name holds
    # half the query and one of its options the rest, which no arm above accepts.
    # The split arms are read only when the dropdown has NO futures row at all:
    # this runs per keystroke, and on /search `red sox` / `new york` measured
    # 1.5-3.4 s for them with nothing gained. A timed-out futures stage is not
    # empty-by-answer, so it is not retried here.
    _ta_split_arms = _split_futures_arms(ta_expanded)
    _ta_split_market_ids: set = set()
    if _ta_split_arms and futures_result is not None and not _ta_futures_rows:
        _split_selects = [
            select(FuturesMarket.id).where(arm, *_ta_open_now)
            for arm in _ta_split_arms
        ]
        # The dropdown's own statement with ONLY its candidate filter swapped, so
        # the ORDER BY and pool limit are the ones above by construction.
        _ta_split_filter = FuturesMarket.id.in_(
            select(union(*_split_selects).subquery().c.id)
        )
        _ta_futures_rows, _ta_split_state = await _typeahead_split_rows(
            db,
            replacement_traverse(
                futures_query,
                {},
                lambda el: _ta_split_filter if el is _ta_candidate_filter else None,
            ),
            _ta_deadline,
        )
        _ta_mark(f"futures_split_arms_{_ta_split_state}")
        _ta_split_market_ids = {m.id for m in _ta_futures_rows}
    # #14073: still no row, and the search says a competition by its nickname beside other
    # words (`stanford march madness`). Read as /search reads them and in its order, the
    # tournament's own boards first: the dropdown's order would list a school's forty
    # weekly-poll markets and cut the champion's board at the pool. Its own statement loads
    # them, so every rule on what the dropdown may show still decides.
    _ta_topic_order: list[int] = []
    if futures_result is not None and not _ta_futures_rows:
        _ta_topic_hits, _ta_topic_state = await _topic_word_hits(
            db, terms, _ta_deadline, endpoint="typeahead"
        )
        if _ta_topic_hits:
            _ta_topic_order = [
                hit.market_id for hit in rank_hits(q, _ta_topic_hits)[:_TYPEAHEAD_FUTURES_POOL]
            ]
            _ta_topic_filter = FuturesMarket.id.in_(_ta_topic_order)
            _ta_futures_rows, _ta_topic_state = await _typeahead_split_rows(
                db,
                replacement_traverse(
                    futures_query,
                    {},
                    lambda el: _ta_topic_filter if el is _ta_candidate_filter else None,
                ),
                _ta_deadline,
            )
            _ta_split_market_ids = {m.id for m in _ta_futures_rows}
        if _ta_topic_state != "absent":
            _ta_mark(f"futures_topic_words_{_ta_topic_state}")
    _ta_team_sport_category = _typeahead_team_sport_category(team_pool)
    ta_futures_ranked = _rerank_search_futures(
        _ta_futures_rows,
        ta_expanded,
        _ta_team_sport_category,
    )
    # #14073: a winner question leads with the winner board here too. Its own call,
    # before the exact-title rule as in the reranker: the call above takes the query's
    # sport and nothing else (#7259's guard).
    ta_futures_ranked = _winner_boards_first(ta_futures_ranked, ta_expanded, q)
    ta_futures_ranked = _exact_name_matches_first(ta_futures_ranked, q)
    if _ta_topic_order:
        ta_futures_ranked.sort(key=lambda m: _ta_topic_order.index(m.id))
    # #8447: a team query drops the rows only the stemmer admitted (`angels` ->
    # "Los Angeles Mayor"). This runs after the rerank, before the dropdown cut,
    # and only when the lead team's name carries every typed term; the helper
    # explains why `champions` and the substring rows are unaffected.
    if _ta_lead_team is not None:
        ta_futures_ranked = [
            m for m in ta_futures_ranked
            if not _typeahead_stem_only_futures(m, ta_expanded, _ta_lead_team["text"])
        ]

    # UX-P259/#2579, the dropdown seam. #2579 was REPORTED against the header
    # dropdown ("typed Alcaraz into the header search on /") and confirmed on
    # `/search`, so fixing one surface would leave the reported one broken —
    # the #2580/#2623 lesson, where the same defect had to be closed at both
    # seams or the user still saw it.
    #
    # The cause here is NOT this endpoint's ORDER BY, which already leads with
    # `market_tier` — it is `_rerank_search_futures`, shared with `/search` for
    # parity (L2-45), whose first rule is "name-match beats outcome-only-match".
    # Measured live 2026-09-01: the `Alcaraz` dropdown was five tier-5 name
    # matches, and the `Sabalenka` dropdown was four tier-1 SET-winner props.
    # Neither offered a US Open winner market.
    #
    # Same gate as `/search`: only when every suggestion the pool would keep is
    # a name match, which is exactly the state in which an outcome-only row
    # cannot have reached it. A query the dropdown already answers well pays
    # nothing.
    # Ids of the markets the promoter actually chose, carried to the far end of
    # this function. The global scorer below re-sorts every pool by match class
    # and would otherwise sink an outcome-only winner market beneath the props
    # that name the player — see `reserve_headline_slot`, which is where the
    # decision made here is honoured.
    _ta_headline_ids: set = set()
    _ta_headline_patterns = contender_patterns(ta_expanded)
    # Resolved ONCE and reused. Calling the helper in the condition and again for
    # the value would read the clock twice, and the two reads can disagree across
    # the stage floor — the gate passes, the value comes back `None`, and the
    # arming line raises `TypeError` on the rarest request in the system.
    _ta_headline_bound_ms = _typeahead_headline_bound_ms(_ta_deadline)
    # #10230: a traded contender counts as a name match for this gate. The
    # reranker now lifts one above thin name matches, so the winner market can be
    # INSIDE the five; without this the lane stops firing, nothing is reserved,
    # and the scorer sinks the winner (MC4) under the props (MC1) — `Alcaraz`
    # shipping its answer last instead of first.
    if (
        _ta_headline_patterns
        and ta_futures_ranked
        and all(
            _query_name_match(m, ta_expanded)
            or is_traded_contender_market(m, ta_expanded)
            for m in ta_futures_ranked[:5]
        )
        and _ta_headline_bound_ms is not None
    ):
        # THE LANE'S OWN BOUND, not the request's remainder — see
        # `_TYPEAHEAD_HEADLINE_ARM_TIMEOUT_MS` for the production plan that made
        # this necessary. Armed BEFORE the savepoint on purpose: `SET LOCAL`
        # issued inside a subtransaction is reverted by its rollback, so arming
        # it inside would leave the recovery path re-arming a timeout that had
        # already vanished.
        try:
            await db.execute(
                text(f"SET LOCAL statement_timeout = {int(_ta_headline_bound_ms)}")
            )
        except Exception as exc:  # noqa: BLE001 — never fail the dropdown on the guard
            logger.warning("typeahead headline bound not applied: %s", exc)
        # 🔴 A SAVEPOINT, AND THE SAVEPOINT IS THE FIX (LAT-P239/#3394).
        #
        # This lane is the only rollback-capable stage in this route that runs
        # while LIVE ORM ROWS are held: `ta_futures_ranked` was materialised
        # above and is read again below, at the `futures_pool` loop. Every other
        # stage assembles its rows into plain dicts before the next stage can
        # fail, which is why none of them hit this.
        #
        # The old recovery here was `_recover_search_session`, i.e. a session
        # `rollback()`. That call is correct for the stages that hold nothing and
        # CATASTROPHIC here: an async rollback EXPIRES every ORM object in the
        # session (gotcha #6 — `expire_on_commit=False` does not prevent it), so
        # the very next attribute read below — `_normalize_futures_dedup_key`
        # reading `market.name` — tried to lazy-refresh an expired row from
        # inside a sync greenlet context and raised `MissingGreenlet`. The user
        # got an HTTP 500.
        #
        # MEASURED, production 2026-09-06: `q=red sox` on the miss path, 2 of 3
        # requests 500 at ~10.3s; Sentry BAINLUCK-15H, frames
        # `events.py:typeahead_search` -> `_normalize_futures_dedup_key`. The
        # degradation path — the code whose whole comment says "the dropdown must
        # never be slower BECAUSE of a bonus lane" — was the outage.
        #
        # A SAVEPOINT rolls back only this statement. Nothing outside it was
        # modified (this lane is read-only), so SQLAlchemy expires nothing and
        # `ta_futures_ranked` survives intact. Same idiom, same reason, as
        # `calibration_main_build`'s soft stage: one failure must not poison the
        # transaction the remaining stages still have to run in.
        #
        # AWAITED, not `async with`. `AsyncSession.begin_nested()` supports both,
        # and only this form survives contact with the route's own test doubles:
        # a session mocked as `AsyncMock` returns a COROUTINE from every method,
        # and a coroutine is not an async context manager. Choosing `async with`
        # here broke 56 existing tests across the typeahead and search suites
        # while the production path stayed correct — the failure would have been
        # read as "the fix is wrong" rather than "the mock cannot spell it".
        # #10230 r2: the same read, minus its tier clause, when the window's cut
        # can have dropped a traded contender — see `_headline_contender_statement`.
        _ta_any_tier = _window_cut_contender_armed(
            ta_futures_ranked[:5], _ta_futures_rows, _TYPEAHEAD_FUTURES_POOL, ta_expanded
        )
        _ta_savepoint = await db.begin_nested()
        try:
            _ta_headline_result = await db.execute(
                _headline_contender_statement(
                    _ta_headline_patterns,
                    _ta_open_now,
                    limit=5,
                    options=(selectinload(FuturesMarket.outcomes),),
                    any_tier=_ta_any_tier,
                )
            )
            _ta_lane_rows = list(_ta_headline_result.scalars().unique().all())
            _ta_headline_rows = [
                m
                for m in _ta_lane_rows
                if not _query_name_match(m, ta_expanded)
                and (
                    not _ta_any_tier
                    or getattr(m, "market_tier", None) == HEADLINE_MARKET_TIER
                )
            ]
        except Exception as exc:  # noqa: BLE001
            # THE SAVEPOINT ROLLBACK, and it comes before the re-raise decision
            # on purpose: an unclassified exception leaves the request to fail,
            # but it must not also leave an open savepoint behind it.
            await _ta_savepoint.rollback()
            if not _is_query_timeout(exc):
                raise
            # The dropdown must never be slower BECAUSE of a bonus lane.
            _ta_mark("headline_contenders_TIMED_OUT")
            # #7397 RIDER: THE QUERY IS NOT SPENT HERE, and the length is not a
            # coy way of writing it. CodeQL grades a request value reaching a log
            # line `py/log-injection` at medium — alert #2065, open on master
            # since 2026-09-06 — because `q` is free text a reader controls, so a
            # query carrying a newline forges a whole log line downstream of us.
            # This repo's standing answer is to spend a value the reader does not
            # control (#5728, #5905, #6249, #6355, #6532 all made the same move),
            # and here there is no trusted re-source for free text: unlike
            # `/search`, this route never calls `_record_search_query`, so the
            # text has no second home to point at either. `len(q)` is an int and
            # it is the dimension this lane's cost actually tracks — the
            # contender patterns are built per token, which is what
            # `contender_patterns` fans out over.
            #
            # WHAT IS NOT LOST: the stage is already named by the
            # `headline_contenders_TIMED_OUT` mark one line up, and `debug_timing=1`
            # carries the marks back to a caller who needs the attribution.
            #
            # SCOPE, SAID PLAINLY: fifteen other logging calls in this file still
            # spend `q`, all of them `search_events`' diagnostics, and CodeQL has
            # two of those open (#2861, #2852). They are the same class and they
            # are not this ship's to rewrite — degrading another lane's timeout
            # diagnostics is its call, not mine. The guard beside this fix is
            # therefore scoped to this handler and says so in its docstring.
            logger.warning(
                "typeahead headline-contender lane timed out on a %d-character "
                "query — shipping the dropdown unchanged", len(q)
            )
            # NO `_recover_search_session` HERE — that is the 500 (see the block
            # comment above). The savepoint's own rollback has already restored
            # the transaction, so the session needs no rollback and the ORM rows
            # the loop below reads are still live. What DOES need restoring is
            # the statement timeout: the lane's bound was armed for this lane
            # only, and the stages after it must run against the request
            # deadline, not against a 2s budget left lying around.
            await _apply_search_statement_timeout(db, _ta_deadline)
            _ta_lane_rows = []
            _ta_headline_rows = []
        else:
            # RELEASE the savepoint on the happy path. Not cosmetic: an
            # unreleased savepoint is held for the rest of the transaction, and
            # this lane runs on every eligible keystroke.
            await _ta_savepoint.commit()
        if _ta_any_tier:
            ta_futures_ranked = _insert_window_cut_contender(
                ta_futures_ranked, _ta_lane_rows, ta_expanded,
                _normalize_futures_dedup_key,
            )
        ta_futures_ranked, _ta_headline_promoted = promote_headline_contenders(
            ta_futures_ranked,
            _filter_headline_contenders_against_subject_page(
                ta_futures_ranked[:5], _live_twin_first(_ta_headline_rows), ta_expanded
            ),  # #8417, #14522, as on /search
            dedup_key=_normalize_futures_dedup_key,
        )
        # Read off the FRONT of the returned list, which is that function's
        # documented contract, rather than re-deriving the choice from
        # `_ta_headline_rows` — a second derivation is a second rule, and two
        # rules that can disagree is the class of bug the evidence echo below
        # exists to eliminate one level up.
        _ta_headline_ids = {
            getattr(m, "id", None)
            for m in ta_futures_ranked[:_ta_headline_promoted]
        }
        _ta_headline_ids.discard(None)
        _ta_mark("headline_contenders")

    from app.utils.event_awards import grammy_nominee_fields, prefer_grammy_nominee_fields

    nominee_fields = await grammy_nominee_fields(
        db, ta_futures_ranked, available=ta_futures_ranked
    )
    ta_futures_ranked = prefer_grammy_nominee_fields(ta_futures_ranked, nominee_fields)

    # #10165: the search page's #8375/#8664 container withholding, which never
    # reached this loop. Production 2026-10-02 04:45Z, `yankees` at 390px: the
    # dropdown's sixth row read "New York Yankees vs. Tampa Bay Rays — O/U 6.5
    # 54% · New York Yankees 46%" — 63612402, the Polymarket EVENT row for ALDS
    # game 1, whose nine "outcomes" are the lead legs of its own nine sub-markets
    # (a runs total, a moneyline, NRFI, four spreads), each already its own row
    # on `polymarket:1113712`. `/search?q=yankees` withheld it the same minute.
    # Tapping it opened /futures/63612402 as a ranked field of unrelated
    # questions. Same helper, same fail-open: a spent deadline or a timed-out
    # read returns the empty set and the dropdown ships as before. Asked over
    # the whole ranked pool (≤ `_TYPEAHEAD_FUTURES_POOL` + contenders) because
    # the loop below skips rows, so which five it keeps is not known up front.
    _ta_container_ids = await _search_container_parent_ids(
        db, ta_futures_ranked, _ta_deadline
    )
    _ta_mark("futures_containers")

    futures_pool = []
    # #16893: the number of the reviewed title board, if this dropdown holds it and it
    # is still this season's. Asked of the row in the loop below, as the page asks.
    _ta_reviewed_board: int | None = None
    seen_futures_keys: set[str] = set()
    # #9404: the search page's per-row repeat decision, bookkeeping included.
    # See the call in the loop below.
    _ta_kept_sources_by_question: dict[str, set] = {}
    _ta_kept_boards: list = []
    # #9444: #8851's same-question fold, asked row by row. See the call below.
    _ta_kept_cards: list = []
    # #9340: the match-class scorer below reads the typed words, and the round's
    # own markets hold none of them ("MLB Playoffs: Team to advance to ALCS" for
    # `championship series`) while "NFL: … Season Series Winner" holds `series`
    # — so the NFL boards out-classed the round the partition put first. The
    # round's markets carry the round as a private alias, as #8523's lead-team
    # fixture carries the player's name. `None` for every other query.
    _ta_round_lead = _postseason_round_lead_predicate(terms)
    _ta_round_alias = " ".join(t.lower() for t in terms)
    #: `(market id, kalshi ticker, event id)` for every row that reaches the
    #: dropdown — plain scalars, read while the ORM row is live. #6447 residual.
    _ta_market_facts: list[tuple[int, Optional[str], Optional[int]]] = []
    ta_futures_ranked = await _route_super_bowl_search(
        db, ta_futures_ranked, q, _ta_deadline
    )
    ta_futures_ranked = _dedup_verified_title_markets(ta_futures_ranked, {})
    # #14073: the page's one order (`_salience_order`), here too, so the five market rows
    # the dropdown may show are the five the page would lead with. No read and no row
    # dropped from the candidates; the rows the headline step hoisted keep their places.
    # An answerless row stays an honest title here (#3412), so no row is sunk for its price.
    # The dropdown adds no tied rows; it does ask which of its own rows are tied in the title.
    _ta_title_ties = await _salience_title_ties(db, q, ta_futures_ranked, _ta_deadline)
    _ta_hoisted = 0
    for market in ta_futures_ranked:
        if getattr(market, "id", None) not in _ta_headline_ids:
            break
        _ta_hoisted += 1
    ta_futures_ranked = _salience_order(
        q, ta_futures_ranked, ta_expanded,
        matched=_ta_title_ties, window=_ta_futures_rows, floor=_ta_hoisted,
    )
    _ta_mark("futures_salience")
    for market in ta_futures_ranked:
        if len(futures_pool) >= 5:
            break
        # 🔴 #3412 DELIBERATELY STOPS AT /search AND DOES NOT FILTER HERE.
        #
        # An outcome-less market IS withdrawn from the search page, where it
        # draws a full-height card reading "No outcomes available" — prose where
        # a number belongs (notice 34 / D102). A DROPDOWN ROW WITHOUT AN ANSWER
        # IS JUST A TITLE, which is honest navigation, so the same population is
        # not a defect on this surface. That is the recorded discriminator, and
        # the two surfaces differ on purpose.
        #
        # This was tried and reverted on evidence. Filtering the pool here
        # reddens FOUR gates, and one of them exists precisely to catch it:
        # `_typeahead_pool_seeds`' Korpatsch row (#4723,
        # "Doubles: Huergo/Korpatsch vs Chan/Joint") is reachable by `pats` by
        # INTERIOR SUBSTRING ONLY and is documented as "exactly the row that
        # vanishes if the #4723 keys ever become a filter". It vanished. The
        # gate was right and the change was wrong.
        #
        # So the dropdown keeps name-reachability for outcome-less rows, and
        # `_futures_card_has_no_answer` is never asked on this path. If anyone
        # later wants consistency between the two surfaces, that is a product
        # decision about what a dropdown row is FOR — measure it, and expect to
        # argue with #4723's control row, not with this comment.
        #
        # #8852 is NOT that population and does filter here: a board whose
        # ticker date has passed and whose prices stopped still carries an
        # answer (`top_outcomes` below prints April's settled legs as `>99%`),
        # so its row is a stale claim, not an honest title. Asked before the
        # dedup key so a live row sharing the key can take it.
        if _search_market_is_past_and_frozen(market):
            continue
        # #14371: a board with one stored quote is not a suggestion. Asked before
        # the dedup key, so a priced sibling can take it.
        if withheld_team_market_price_ids(market, set()):
            continue
        # #10165: before the dedup key, for #8852's reason — the container must
        # not claim a key a real row would otherwise take.
        if market.id in _ta_container_ids:
            continue
        # #9404: the SAME per-row decision the search page makes, not the tiered
        # key alone. Production 2026-09-28 16:05Z, `world series` at 390px: the
        # dropdown printed `MLB World Series Champion  Dodgers 30%` and, two rows
        # down, `MLB World Series Winner  Dodgers 28%` — Polymarket 114584 (tier
        # 1) and odds_api 1 (tier 5), one question whose venues disagree on its
        # tier. /search dropped the second copy since #8378; this loop kept the
        # pre-#8378 rule, so every later fold (#8410 one race, #8628 one ladder,
        # #8843 paraphrase) stopped at the page too. One helper, two consumers:
        # the dropdown cannot drift into its own idea of what a repeat is. The
        # first row admitted is the reranked leader, as on /search.
        if not _admit_search_future(
            market, seen_futures_keys, _ta_kept_sources_by_question, _ta_kept_boards
        ):
            continue
        # #9444: the search page's #8851 fold, which runs there as a post-pass
        # and so never reached this loop. `oscars` (production 2026-09-28)
        # printed Polymarket's `Oscars 2027: Best Picture Winner` and Kalshi's
        # `Oscar Winner: Best Picture` on consecutive rows, both at 49%.
        _ta_withheld = await _search_withheld_price_ids(db, market)
        # #14371: the refusals above can also leave just one quote standing.
        if getattr(_ta_withheld, "lone_quote", False):
            continue
        if _search_same_question_as_a_kept_card(market, _ta_withheld, _ta_kept_cards):
            continue
        # #6447 residual: the two scalars the club-name repair needs, read HERE
        # while the row is certainly live and kept as plain data. The repair
        # itself runs 400 lines below, past an `attach_season_answers` and the
        # private-key strip, and gotcha #6 is explicit that a live ORM row may
        # not be carried across that distance — an expired attribute would be a
        # lazy refresh inside async on the hottest path in the API.
        _ta_market_facts.append(_market_facts(market))
        # #16893: the same row, the same reason: the reviewed board's own facts say
        # whether it is still the current title, and only its number is kept.
        if _is_the_reviewed_title_board(market):
            _ta_reviewed_board = market.id
        # #7369 — asked FIRST, because `_TIER_LABELS` covers all five tiers and
        # so the `not label` arm below is reachable only on a NULL tier: the
        # non-sport fallback written right there has never once fired for the
        # 13,542 open politics/economics/weather rows it was written for, and
        # they answer "Conference". The helper returns None for every other row,
        # so both arms below stay exactly as they were.
        label = non_sport_topic_label(
            market.market_tier, market.category, market.llm_sport_category
        )
        if not label:
            label = _TIER_LABELS.get(market.market_tier, None)
        if not label and market.sport_id is None:
            label = (market.llm_sport_category or market.category or "Market").replace("_", " ").title()
        futures_pool.append({
            "type": "futures",
            # #7397: same translation as the search card below it — the dropdown
            # is one tap above the page, so leaving it raw here would have the
            # reader meet `Pro Football` first and `NFL` second, for one market.
            # Display only; `_ta_market_facts` above still carries the raw name,
            # so ranking and the club-name repair are unaffected.
            "text": rewrite_venue_league_vocabulary(futures_reader_name(market)),
            "market_id": market.id,
            "market_tier": market.market_tier,
            "market_type_label": label or market.market_type or "Market",
            "sport_key": market.llm_sport_category,
            # #993 Slice A: carry the answer (top 3, #23-normalized) so the
            # dropdown shows "Lakers 62% · Cavs 18%", not just a title to click.
            # #6993: the dropdown is where a reader meets the refused price
            # FIRST — one tap above the page that renders the same leg as a
            # dash. `lean=True` carries no `id`, so the builder keys the
            # refusal on the ORM row; see the note beside the zip there.
            "top_outcomes": _build_search_top_outcomes(
                market,
                limit=3,
                lean=True,
                withheld=_ta_withheld,
                query_terms=ta_expanded,  # #8842
            ),
            # RANKING evidence, private and stripped before the response. The
            # three rows above are a DISPLAY cut; using them as the market's
            # owned-outcome evidence made display truncation silently truncate
            # ranking evidence. See `_search_owned_outcome_names`.
            "_outcome_names": _search_owned_outcome_names(market),
            "_aliases": (
                [_ta_round_alias]
                if _ta_round_lead is not None and _ta_round_lead(market)
                else []
            ),
            # #9415: the game this row is the WINNER market of, or None. Asked
            # here, while the ORM row is live, with the search page's own rule
            # (#8734) against the row's own game; whether that game is in the
            # dropdown is only known after the slice. Private, stripped below.
            "_answers_game": (
                getattr(market, "event_id", None)
                if _answers_a_served_game_card(
                    market, {getattr(market, "event_id", None)}
                )
                else None
            ),
            # #10298: the game this row is the Polymarket listing of, and its
            # question count. Turned into `related_game_listing` after the
            # slice, only when that game is among the rows the reader sees.
            "_listing_of_game": _game_listing_event_id(market),
            "_listing_questions": len(_search_surviving_legs(market)),
            # #14642: read while the row is live; the title is worded after the rank.
            "_total_sport": total_title_sport(market),
        })

    # L2-65 Item 1c: EVENT CONCEPT suggestions (tournament pages) from the same
    # ranked futures — tennis winner fields resolve to /event/[key] via the
    # adapter (exact clean_slug), so no dead links. First-class, above markets.
    from app.utils.event_awards import derive_awards_concept as _ta_derive_awards
    from app.utils.event_soccer import derive_soccer_concept as _ta_derive_soccer
    from app.utils.event_tennis import is_winner_market as _ta_is_winner_field
    from app.utils.event_ufc import derive_ufc_concept as _ta_derive_ufc_concept
    from app.utils.name_normalization import clean_slug as _ta_clean_slug
    event_concept_pool = []
    _ta_seen_concept_keys: set[str] = set()
    for market in ta_futures_ranked:
        if len(event_concept_pool) >= 3:
            break
        _ta_cat = (market.llm_sport_category or "").lower()
        # L2-88: awards ceremonies as first-class typeahead concepts (event:awards:<slug>).
        _ta_aw = _ta_derive_awards(market.external_id, market.name)
        if _ta_aw is not None:
            if _ta_aw["key"] in _ta_seen_concept_keys:
                continue
            _ta_seen_concept_keys.add(_ta_aw["key"])
            event_concept_pool.append({
                "type": "event_concept",
                "text": _ta_aw["name"],
                "event_key": _ta_aw["key"],
                "sport_key": "awards",
            })
            continue
        # #205: soccer tournaments (World Cup) — winner-field concept from a trophy market.
        _ta_sc = _ta_derive_soccer(market.external_id, market.name, market.llm_sport_category)
        if _ta_sc is not None:
            if _ta_sc["key"] in _ta_seen_concept_keys:
                continue
            _ta_seen_concept_keys.add(_ta_sc["key"])
            event_concept_pool.append({
                "type": "event_concept",
                "text": _ta_sc["name"],
                "event_key": _ta_sc["key"],
                "sport_key": "soccer",
            })
            continue
        # L2-84: UFC cards (co-equal) — derive event:ufc:<token> from a fight ticker.
        if _ta_cat == "mma":
            _ta_c = _ta_derive_ufc_concept(market.external_id, market.name)
            if _ta_c is None or _ta_c["key"] in _ta_seen_concept_keys:
                continue
            _ta_seen_concept_keys.add(_ta_c["key"])
            event_concept_pool.append({
                "type": "event_concept",
                "text": _ta_c["name"],
                "event_key": _ta_c["key"],
                "sport_key": "mma",
            })
            continue
        if _ta_cat != "tennis":
            continue
        if not _ta_is_winner_field(market.name):
            continue
        _ta_slug = _ta_clean_slug(market.name or "")
        if not _ta_slug:
            continue
        _ta_key = f"event:tennis:{_ta_slug}"
        if _ta_key in _ta_seen_concept_keys:
            continue
        _ta_seen_concept_keys.add(_ta_key)
        _ta_label = re.sub(
            r"\s*(winner|champion|champ|to win)\s*$", "", market.name or "",
            flags=re.IGNORECASE,
        ).strip() or market.name
        event_concept_pool.append({
            "type": "event_concept",
            "text": _ta_label,
            "event_key": _ta_key,
            "sport_key": "tennis",
        })

    # OWNED-EVIDENCE-ONLY (ruling 041, Q325). Every concept in the pool at THIS
    # point was reached from a member market's name/ticker — the loop above reads
    # `market.external_id` and `market.name`, never the concept's own identity.
    # That is how `super bowl`, `world series`, `wwe` and `stranger things` all
    # came back with `concept:event:awards:emmys` (measured 2026-08-12 21:48Z,
    # 4 of 14 gold failures), and those four must stay dead.
    #
    # But the flag is now PER ROW, not blanket (#1846). The discovery path does
    # not decide provenance; the evidence does. A concept whose own name names
    # the query OWNS that match however we happened to reach it, and blanket-
    # flagging deleted exactly those. Measured on the v3807 read: `us open` minted
    # `event:tennis:2026-women-s-us-open-winner-tennis` — the gold answer, byte
    # for byte — flagged it derived, dropped it, and answered with the market
    # underneath it.
    #
    # `/search` has had this rule since LAT-P049; the two surfaces now share one
    # implementation rather than one rule and one bug. The predicate is the same
    # `#1206` one that keeps the Emmys family dead, so nothing about the
    # over-match defence is relaxed to buy this.
    #
    # The `_detect_query_*` concepts inserted BELOW are query-derived: they
    # matched `q` itself, so the concept owns that evidence and stays rankable.
    # They carry no flag and default to not-derived, which is why this loop must
    # run before them and not after.
    for _ta_concept in event_concept_pool:
        # The subject (T2-3), and this one DROPS ROWS rather than ordering them:
        # a concept marked derived is discarded by the scorer, so on the raw
        # query every concept the reader's question touched died as "derived"
        # despite the reader having named it.
        _ta_concept["_derived"] = not _query_names_typeahead_concept(
            _q_identity, _ta_concept
        )

    # #1063: golf majors are query-derived concepts here too (same never-dead keys
    # as /search). Prepended so "the open"/"british open"/"royal birkdale" surface
    # the golf major rather than a cross-sport "open" tennis concept.
    #
    # THE PREPEND IS NOW LOAD-BEARING, where before #1846 it was belt-and-braces.
    # On `the open championship winner` the golf major and the tennis US Open
    # concepts all score MC3/kind-concept — an exact `rank_key` tie — and the
    # tennis rows used to lose by being dropped as derived, not by being ranked
    # below. They are rankable now, `rank()` is a stable sort, and so position in
    # THIS list is the only thing left deciding that probe. Reordering these
    # inserts below the loop, or making the sort unstable, silently flips it;
    # `TestGolfPrependProtectsTheTie` fails when either happens.
    _ta_golf_major = _detect_query_golf_major_concept(_q_identity)
    if _ta_golf_major:
        event_concept_pool = _upsert_query_derived_concept(
            event_concept_pool, _ta_seen_concept_keys,
            name=_ta_golf_major["name"], key=_ta_golf_major["key"],
            sport_key="golf",
        )

    # #205: World Cup is query-derived in typeahead too — "world cup"/"fifa" surfaces
    # the concept in the single event_concept slot the dropdown shows.
    _ta_wc = _detect_query_world_cup_concept(_q_identity)
    if _ta_wc:
        event_concept_pool = _upsert_query_derived_concept(
            event_concept_pool, _ta_seen_concept_keys,
            name=_ta_wc["name"], key=_ta_wc["key"],
            sport_key="soccer",
        )

    # Queue #246 Item 1b: awards ceremonies are query-derived in typeahead too —
    # "grammys"/"the oscars"/"academy awards" surfaces the ceremony concept in the
    # single event_concept slot the dropdown shows (sport_key "awards" matches the
    # market-name-derived awards path above).
    _ta_awards = _detect_query_awards_concept(_q_identity)
    if _ta_awards:
        event_concept_pool = _upsert_query_derived_concept(
            event_concept_pool, _ta_seen_concept_keys,
            name=_ta_awards["name"], key=_ta_awards["key"],
            sport_key="awards",
        )

    # --- Fuzzy fallback: trigram search when ILIKE finds too few results ---
    _ta_mark("futures_assemble")
    did_you_mean: str | None = None
    # #10024: a board the split arms found already read the query as team plus
    # competition. Spelling-guessing the whole phrase after that offered
    # "Chennai Super Kings" under the Super Bowl board for `chiefs super bowl`.
    _ta_split_answered = any(
        f["market_id"] in _ta_split_market_ids for f in futures_pool
    )
    if (
        not team_pool
        and not event_pool
        and len(futures_pool) < 2
        and not _ta_split_answered
    ):
        try:
            from sqlalchemy import text as sql_text
            # LAT-P135/#1866: the WHERE uses the `%` OPERATOR, which the
            # ix_teams_name_trgm GIN can serve; `similarity(a,b) > 0.25` is the
            # function form, cannot use the index at all, and was evaluated three
            # times per row (SELECT, WHERE, ORDER BY). Production EXPLAIN(ANALYZE)
            # over the 9,619-row table: Seq Scan 176.379ms / 9,617 rows removed by
            # filter -> Bitmap Index Scan 1.138ms. 155x, off an index that already
            # exists — no DDL, which is why this was reachable while the dominant
            # cost on this endpoint (`futures_query`, 87% of a ~3.6s cold build)
            # is not.
            #
            # THIS IS /search's FIX, ARRIVING 130 CYCLES LATE. LAT-P002/#1494 made
            # exactly this change to the twin fallback in `search_events` and the
            # two surfaces then sat in disagreement, unnoticed, because nothing
            # compared them. `test_typeahead_fuzzy_index_lat_p135.py` asserts every
            # property over BOTH functions for that reason.
            #
            # `%` tests `similarity >= pg_trgm.similarity_threshold`, which defaults
            # to 0.3 — STRICTER than the 0.25 this path has always used, so
            # switching naively would silently narrow "did you mean". Pin the
            # threshold for this transaction and keep the explicit `> 0.25` as the
            # exact boundary (`%` is `>=`, the contract is `>`). Recall is therefore
            # identical; only the access path changes.
            #
            # The band is occupied, not hypothetical: production `q="lakrs"` has a
            # best team similarity of 0.2667, and `/search` answers
            # `did_you_mean: "Växjö Lakers"` for it today — which is also the live
            # proof that `SET LOCAL` takes effect here rather than being a no-op.
            await db.execute(
                sql_text("SET LOCAL pg_trgm.similarity_threshold = 0.25")
            )
            # #8250 — the multi-term arm, the same ordering `/search` uses
            # (`_multi_term_team_correction_rank`). On plain `similarity` the
            # dropdown led with `Red Star` for `red socks` and said "Showing
            # results for Red Star". Unlike `/search`, the floor gates only the
            # CORRECTION below, not the rows: this is a list of candidates, and
            # `celtics roster` still offers the Celtics row (word_similarity
            # 0.533) — it just no longer asserts "Showing results for" it.
            _ta_word_sim, _ta_mt_order = _multi_term_team_correction_rank(q)
            _ta_fuzzy_order = (
                _ta_mt_order
                if is_multi_word
                else (func.similarity(Team.name, q).desc(),)
            )
            fuzzy_teams = await db.execute(
                select(
                    _ta_word_sim.label("word_sim"),
                    Team.id, Team.name, Team.slug, Team.abbreviation,
                    Team.logo_url_small, Sport.key.label("sport_key"),
                    # T2-3 (#5060) DELIBERATELY DOES NOT SUBSTITUTE THE SUBJECT
                    # HERE, and this is the second of two documented exceptions
                    # on this path. The subject would help — "lakrs today"
                    # currently asks pg_trgm for teams similar to the whole
                    # question — but this arm is one of TWIN fuzzy surfaces, and
                    # `test_typeahead_fuzzy_index_lat_p135.py` exists precisely
                    # because one twin was repaired and nothing compared them
                    # for 130 cycles. `search_events`' twin has no subject to
                    # substitute until `/search` gets this ship, so changing
                    # only this one would rebuild that arrangement facing the
                    # other way. Both move together, under the follow-up issue,
                    # or neither moves. (The arm is also the narrowest case
                    # reachable: it runs only when the subject itself resolved
                    # no team and no event.)
                    func.similarity(Team.name, q).label("sim"),
                )
                .join(Sport, Team.sport_id == Sport.id, isouter=True)
                .where(
                    Team.name.op("%")(q),
                    func.similarity(Team.name, q) > 0.25,
                )
                .order_by(*_ta_fuzzy_order)
                .limit(3)
            )
            _ta_correction_clears_floor = False
            for row in fuzzy_teams.all():
                if _is_individual_sport(row.sport_key):
                    continue
                if row.name not in teams_seen:
                    if not team_pool:
                        # This row becomes `team_pool[0]`, the correction.
                        _ta_correction_clears_floor = (
                            not is_multi_word
                            or row.word_sim > _SEARCH_MULTI_TERM_CORRECTION_FLOOR
                        )
                    teams_seen.add(row.name)
                    team_pool.append({
                        "type": "team",
                        "text": row.name,
                        "abbreviation": row.abbreviation,
                        "logo": row.logo_url_small,
                        "team_id": row.id,
                        "team_slug": row.slug,
                        "sport_key": row.sport_key,
                    })

            if team_pool and not event_pool:
                best_team = team_pool[0]["text"]
                best_pattern = f"%{best_team}%"
                fuzzy_events = await db.execute(
                    select(Event)
                    .join(Sport, Event.sport_id == Sport.id)
                    .options(
                        selectinload(Event.sport),
                        selectinload(Event.home_team),
                        selectinload(Event.away_team),
                    )
                    .where(
                        or_(
                            Event.home_team_name.ilike(best_pattern),
                            Event.away_team_name.ilike(best_pattern),
                        ),
                        Event.status.in_(["live", "scheduled"]),
                        _pool_start_floor(now),
                        Event.commence_time <= now + timedelta(days=7),
                        not_a_proven_duplicate(),  # #2263 / CERT-439, as above
                    )
                    .order_by(
                        # Q438: live-AND-started, matching the pool above.
                        live_first_order(now),
                        Event.commence_time.asc(),
                    )
                    .limit(3)
                )
                for event in fuzzy_events.scalars().all():
                    _ta_event_rows[event.id] = _typeahead_settlement_facts(event)  # #9550
                    home = event.home_team
                    away = event.away_team
                    event_pool.append({
                        "type": "event",
                        "text": _typeahead_event_text(
                            event.away_team_name,
                            event.home_team_name,
                            event.sport.key if event.sport else None,
                        ),
                        "event_id": event.id,
                        # Q438: typeahead's OTHER event pool (above) already went
                        # through the invariant; this fuzzy pool was left raw, so
                        # the same row could read `live` or `scheduled` depending
                        # on which arm matched the query.
                        "status": served_event_status(
                            event.status,
                            event.commence_time,
                            datetime.now(timezone.utc),
                        ),
                        "sport_key": event.sport.key if event.sport else None,
                        "commence_time": event.commence_time.isoformat() if event.commence_time else None,
                        "home_logo": home.logo_url_small if home else None,
                        "away_logo": away.logo_url_small if away else None,
                        # #4411, same evidence the primary pool carries. Withheld
                        # here, a fuzzy-matched fixture would be the one event in
                        # the dropdown that could never lead — the asymmetry this
                        # file's own history calls the withheld-evidence defect.
                        "_participants": [event.home_team_name, event.away_team_name],
                    })
                if _ta_correction_clears_floor:
                    did_you_mean = best_team
        except Exception:
            pass

    # L2-88: HUB rows — a competition-hub landing (/hub/mma|boxing|golf|tennis) is a
    # navigational shortcut, so surface it as a first-class typeahead row when the
    # query names a hub. Static match against HUB_CONFIGS (+ a few synonyms), so the
    # four built hubs are reachable from search, not only the Browse nav.
    # T2-3: the subject here too, and this one IS a measured defect rather than
    # a consistency tidy — a hub row is an identity row, so it resolves by the
    # same rule as the team and event rows above. Measured on this tree:
    #
    #     _match_hub_suggestions("tennis")        -> ['Tennis hub']
    #     _match_hub_suggestions("tennis today")  -> []
    #
    # The match is static against HUB_CONFIGS, so the question word does not
    # merely rank the hub lower — it removes the hub from the page entirely. The
    # question is not part of the hub's name.
    hub_pool = _match_hub_suggestions(_q_identity)

    # --- Tier-lexicographic assembly (ruling 041, Q325) ---
    #
    # This REPLACES a fixed-slot merge — 1 hub, 1 team, 2 events, 1 concept, 2
    # markets, extras by kind — which contained no relevance signal of any kind.
    # A team therefore held the top slot on every query that produced one,
    # whatever it had matched on, and that is the whole of the second measured
    # failure family: `ai` answered "1. FC Kaiserslautern" (k-a-i-s...**ai**...),
    # `ipo` answered "Asteras Tripolis" (tr-**ipo**-lis), `british open` answered
    # a team called "Brito". Each pool was internally well ordered; nothing ever
    # ordered them against each other.
    #
    # Now every candidate is scored by match class first and kind second, so the
    # slot guarantees are gone deliberately: a guaranteed slot is precisely a
    # promise to show something irrelevant when nothing relevant matched. Recall
    # is untouched — the pools are exactly as they were, and the scorer only
    # reorders and drops derived-only concepts (see `search_match_class`).
    from app.utils.search_match_class import (
        entity_prefix_len as _s_entity_prefix_len,
        rank_with_keys as _s_rank_with_keys,
    )

    _ta_mark("fuzzy_and_concepts")
    # T2-3: the scorer and the evidence read the SUBJECT, for the reason the
    # match-class module states in its own docstring — a team with its evidence
    # withheld drops MC0 -> MC1 and loses to a market on `KIND_ORDER`. Scoring
    # `patriots playoffs` against the team "New England Patriots" is that same
    # withheld-evidence shape wearing different clothes: the team owns every
    # token of the subject and none of the question, so it scores MC3 on the
    # full string and MC0 on the subject. Handing the two halves different
    # strings would be two rules, so both read `_q_identity` — connector
    # dropped (`_q_matchup`, #9527), else `red sox vs yankees` scores the game
    # below every market whose name says "vs.".
    # Ranking-only names: add them after fixture selection so identifying the
    # team card does not open the recent-final or next-game rescue arms.
    for item in team_pool:
        item["_aliases"] = [
            *(item.get("_aliases") or ()),
            *MAJOR_TEAM_QUERY_ALIASES.get((item.get("sport_key"), item.get("text")), ()),
        ]
    _ta_candidates = [
        (_typeahead_evidence(item, _q_matchup), item)
        for item in (*hub_pool, *team_pool, *event_pool,
                     *event_concept_pool, *futures_pool)
    ]
    # The reservation runs BETWEEN the scorer and the slice, never inside either.
    # Inside the scorer it would weaken MC1-before-MC4 for every query; after the
    # slice it would rescue a winner that ranked 6th and lose one that ranked 8th,
    # and the 8th is the reported bug. `reserve_headline_slot` is a no-op on the
    # empty id set, so a query that earned no contender pays nothing here.
    #
    # ...and it runs BENEATH the entity block rather than over it (#4614). The
    # keys come back from the scorer instead of being recomputed here: the full
    # key carries the plural-namesake penalty, which is a property of the whole
    # candidate set, so a second per-row derivation would be a second rule.
    _ta_keyed = _s_rank_with_keys(_q_matchup, _ta_candidates)
    # #9415: a game's own winner market leaves when its game is in the seven.
    suggestions = _typeahead_seven_without_served_game_winners(
        _ta_keyed, _ta_headline_ids
    )
    _ta_mark("rank")

    # T2-3: the requested answer LEADS (design decision B — "`Patriots playoffs`
    # opens playoff qualification; card identifies the team").
    #
    # This runs AFTER `reserve_headline_slot` and after the slice, and both are
    # deliberate. After the reservation, because the reservation exists to stop a
    # GENERIC headline contender jumping a resolved entity (#4614/#5059) — an
    # explicitly requested answer is the one thing that legitimately outranks the
    # entity block, and the design says so in the same breath that it says
    # `reserve_headline_slot` operates inside this policy. After the slice,
    # because promoting a row the reader was never going to see would change the
    # page rather than order it; if the answer did not make the visible seven,
    # the honest outcome is the page the scorer built.
    #
    # A STABLE PARTITION, not a sort: the promoted rows keep their relative order
    # and so does everything else, so this can only ever move the answering rows
    # up as a block. A comparison-based re-sort here would re-decide orderings the
    # scorer already settled, which is the second-rule trap this file keeps
    # naming.
    # The partition itself is a NAMED FUNCTION rather than inline logic here,
    # for the reason `test_route_typeahead_entity_floor_4614` states about its
    # own subject: a guard that hand-orders a list asserts the fixture. The
    # promotion is testable only if the test can drive the same code the route
    # runs.
    if _ta_intent is not None:
        suggestions = promote_answering_rows(suggestions, _ta_intent)
        _ta_mark("intent_promote")
    # #14073: a winner question's own board leads the market rows of the seven. Like
    # the promotion above: after the slice, a stable partition, a named function.
    # #16893: the reviewed title board is the event's own, whatever its league word,
    # while it is the current title: the page's own decision (`_winner_boards_first`).
    suggestions = winner_board_first_in_the_dropdown(
        suggestions, q, ta_expanded, reviewed_board=_ta_reviewed_board
    )
    # #14073: and the board of "super bowl ads" or "super bowl halftime" leads its
    # yes-or-no slices. The same kind of step: after the slice, a stable partition.
    suggestions = side_market_board_first_in_the_dropdown(suggestions, terms)

    _typeahead_stamp_related_game_listings(suggestions)  # #10298
    for _s in suggestions:
        if _s.get("type") == "team":
            _s["query_names_team"] = _query_names_team_card(_s, q)
        _s.pop("_derived", None)
        _s.pop("_aliases", None)
        # Ranking evidence, never a payload: a 40-outcome market would other-
        # wise ship 40 strings on every keystroke.
        _s.pop("_outcome_names", None)
        _s.pop("_answers_game", None)  # #9415
        # #4411: same rule — the participants are what the row was PROMOTED on,
        # and both names are already inside `text`.
        _s.pop("_participants", None)
        # #4986: the verdict computed from them, same rule again.
        _s.pop("_names_participant", None)
        # #10240: the one question-colon rule the /search card applies to its
        # name, so the dropdown stops asking "…extra innings?: Yankees vs. Rays"
        # one tap above a card and page that ask "…extra innings? — Yankees vs.
        # Rays". HERE, after the rank, not where `text` is built: the scorer reads
        # `text` as name evidence (MC0 exact key, MC5 trigram credit), so a
        # display rule applied there could reorder rows. Before the club-name
        # repair below, the same order /search runs them in.
        _total_sport = _s.pop("_total_sport", None)
        if _s.get("type") == "futures":
            # #14642: and "O/U 11.5" said in plain words, here for the same reason.
            _s["text"] = plain_total_title(
                rewrite_question_colon_display(_s.get("text")), _total_sport
            )

    # T2-1 (#5058): the team row answers the season question without being
    # opened — "10+ regular-season wins: 47% · Make Playoffs: 49%".
    #
    # AFTER the slice, deliberately. These two facts change no ranking and are
    # read by nothing upstream, so attaching them to the pool would pay for
    # every team the scorer considered instead of the at-most-three a reader
    # is shown, on the hottest path in the API. The reader is fail-open: a cold
    # or missing projection leaves the row exactly as it was before this
    # existed.
    try:
        from app.services.season_answers_reader import attach_season_answers
        attach_season_answers(get_redis_client(), suggestions)
    except Exception:
        logger.debug("Season answers attach skipped", exc_info=True)

    # The echo is taken from the SAME `Evidence` objects `_s_rank` just consumed,
    # keyed by payload identity — never rebuilt from the suggestion. A rebuild
    # would be a second construction path, and a second path that can disagree
    # with the first is the bug this echo exists to eliminate, one level up.
    #
    # It is built AFTER the strip deliberately. `Evidence` is frozen, so the pops
    # cannot reach it, and running in this order makes the provenance STRUCTURAL:
    # by now the suggestion no longer carries `_aliases`/`_derived`, so a rebuild
    # from `_s` cannot reproduce this and the difference is a failing test rather
    # than a matter of care. Placed before the strip, the two were byte-identical
    # and the mutation proving it mattered scored SURVIVED — which is how this
    # ordering was found.
    _evidence_echo: list[dict] | None = None
    if debug_evidence:
        from app.utils.search_match_class import evidence_to_wire as _ev_wire
        _by_payload = {id(_item): _ev for _ev, _item in _ta_candidates}
        _evidence_echo = [
            _ev_wire(_by_payload[id(_s)]) for _s in suggestions
        ]

    # #6447 RESIDUAL — THE DROPDOWN STOPS NAMING A CLUB THAT DOES NOT EXIST.
    #
    # Typing `Jets` offered a row reading `Green Bay 62% · New York J 37%`. This
    # is the first surface a reader reaches, so it is the first one that has to
    # spell the club.
    #
    # Placed AFTER the private-key strip and BEFORE `result` is assembled, which
    # is also before the Redis write below: the cached body then holds the
    # repaired text, so a warm keystroke is not a second, slower code path
    # serving the old string. Entries written before this shipped age out on the
    # 45-65s TTL rather than being invalidated — an hour's difference to nobody.
    await _repair_search_card_club_names(
        db,
        [_s for _s in suggestions if _s.get("type") == "futures"],
        _ta_market_facts,
        card_fields=TYPEAHEAD_CARD_FIELDS,
    )

    # #9550: a suspended row the venue already graded carries the verdict the
    # event page prints ("Settled · Pereira wins"), not "No result reported".
    # After the slice (only served rows are asked) and before the Redis write
    # (a warm keystroke serves the same body). The ordinary dropdown issues no
    # query: the gate refuses every row with a score or still ahead of kickoff.
    await _typeahead_attach_venue_settlement(
        db, suggestions, _ta_event_rows, datetime.now(timezone.utc)
    )
    _ta_mark("venue_settlement")

    result: dict = {"suggestions": suggestions, "query": q}

    # T2-3: the intent travels so that BOTH clients render one server-authored
    # order and can say which question they are answering. Additive and
    # absent-by-default — a generic query ships no new key at all, so no client
    # has to change to keep working, and `intent: null` never appears.
    #
    # The layouts that consume it are not lane1's to write (notice 41: the web
    # search page and `SearchView.swift` are ux's and native's). This is the
    # producer half of that pair; the consumer halves are their own issues.
    if _ta_intent is not None:
        result["intent"] = {
            "kind": _ta_intent.kind,
            "subject": _ta_intent.subject,
            "threshold": _ta_intent.threshold,
            "season": _ta_intent.season,
            "negated": _ta_intent.negated,
        }
    if _evidence_echo is not None:
        result["_evidence"] = _evidence_echo
    if did_you_mean:
        result["did_you_mean"] = did_you_mean

    # #1740: THE DROPDOWN DECLARES THE STAGES IT COULD NOT FINISH.
    #
    # Both shed flags were computed here and then dropped on the floor — the only
    # way out was `debug_shed`, inside the `debug_timing` branch below, which a
    # normal keystroke never sets. So the wire could not distinguish "this prefix
    # matches nothing" from "we ran out of time looking", and both clients printed
    # the first sentence for both. That is the claim about the world `/search`
    # stopped making in #2239, one surface earlier.
    #
    # SAME CONTRACT AS `/search`'s payload site, deliberately, because the clients
    # decide with one shared helper (`lib/searchAnswerState.ts` and its Swift
    # mirror): a list of stage names, ADDITIVE, absent when the answer is
    # complete. The names are machine-facing — the helpers read only the length,
    # content wins over `degraded` so a partial answer still renders what it has,
    # and neither client puts a stage name on screen (notice 34).
    #
    # BOTH flags are declared, not only the futures one, and the cache is why
    # that is safe to say. A `_ta_degraded` answer is never written below
    # (LAT-P007), so that label cannot outlive its own request. An outcome-arm
    # shed IS written — and the 35-trial measurement at that block records it as
    # bimodal, 5/5 or 0/5 per term, so the label a warm entry carries is the one
    # the rebuild would compute rather than a stale transient.
    _ta_shed_stages = _typeahead_shed_stages(_ta_degraded, _ta_outcome_arm_shed)
    if _ta_shed_stages:
        result["degraded"] = _ta_shed_stages

    if debug_timing:
        # Emitted BEFORE the cache write below, and the write is skipped for any
        # debug answer anyway — a timing echo must never be served to a normal
        # user from a warm entry, same rule as `_evidence` (LAT-P050).
        _ta_mark("echo")
        # LAT-P241/#3399: the two shed states are REPORTED, not inferred from the
        # presence of a stage label. Deciding "did the arm shed?" by scanning for
        # a `..._SHED` substring in the stage keys is the reader every probe of
        # this route has had to write, and it silently answers "no" the day a
        # label is renamed. Both flags are named so the question has an answer
        # that does not depend on spelling — and so the residual risk this change
        # accepts (a term that sheds INTERMITTENTLY) is measurable rather than
        # only loggable.
        #
        # 🔴 THEIR OWN KEY, NOT INSIDE `debug_timing`, and that is CERT-2032's
        # follow-up `TYPEAHEAD-DEBUG-STATE-OUTSIDE-TIMING-MAP`. The first cut of
        # this put both booleans into the timing map. Every other entry there is
        # a stage duration in milliseconds and `total_ms` is a SUM over that
        # map — and in Python `True` sums as 1 — so a mixed schema there is a
        # reader waiting to add a boolean to a millisecond total. Two facts of
        # different kinds do not share a dict just because one caller wants
        # both.
        result["debug_timing"] = {**_ta_stage_ms,
                                  "total_ms": sum(_ta_stage_ms.values())}
        result["debug_shed"] = {"outcome_arm_shed": _ta_outcome_arm_shed,
                                "degraded": _ta_degraded}
        # #4506, and its own key for the same reason `debug_shed` is: this is a
        # GUC name and two booleans, and `total_ms` is a SUM over the timing map.
        # `null` here means the or-LAST arm did not run at all — read it before
        # reading `last_match_query`, which is absent in that case too.
        result["debug_plan"] = {"last_match": _ta_last_match_plan}

    # Cache the assembled suggestions (incl. top_outcomes) per query. The read at
    # the top of this endpoint had no matching write — the cache never populated,
    # so every keystroke ran the full queries. Writing here makes the Slice-A
    # outcome projection cache-miss-only and holds the <150ms p50 budget. 45s TTL
    # keeps probabilities fresh without re-querying on every keystroke.
    #
    # LAT-P007: a DEGRADED answer is never cached. Without this a single slow
    # moment writes a futures-less dropdown into Redis and every user typing that
    # prefix gets the wrong answer for the full 45s TTL — a transient becomes a
    # sticky one. Caching an answer you know is incomplete is worse than not
    # caching at all.
    #
    # 🔴 LAT-P241/#3399: THE OUTCOME-ARM SHED IS NOT THAT CASE, AND CONFLATING
    # THE TWO MADE FOUR HEAD TERMS PERMANENTLY UNCACHEABLE.
    #
    # `_ta_degraded` used to be set by the bonus outcome-name lane too, so a term
    # whose arm sheds could never be written here. The warmer then rebuilt it on
    # every pass and reported it as a `no_write` — its own DEFECT category —
    # roughly 88 times an hour, and no user ever received a warm answer for it.
    # Not a transient: a closed loop, because the shed recurs on every request.
    #
    # LAT-P007's premise is that a fuller answer exists and a transient is
    # displacing it. MEASURED ON PRODUCTION, `debug_timing=1` so every probe is a
    # real miss-path build, 5 trials each — that premise does not hold here:
    #
    #     term           shed   arm ms                          total ms
    #     sta            5/5    2032 2038 2026 2014 2042        5034-7845
    #     stan           5/5    2054 5648 2034 2026 2034        4214-7860
    #     ben            5/5    2021 2045 2030 2032 2021        5133-6733
    #     red            5/5    2264 2007 2203 2120 2043        5931-7243
    #     stanley cup    0/5      71  134   96   71  102        1408-1741
    #     carlos         0/5     798  726 1154  519 1235        2196-3701
    #     alc            0/5    1286  755 1017  648  567        2264-3883
    #
    # **5/5 or 0/5, never in between, across 35 trials.** Shedders pin at the
    # 2,000 ms bound every time; non-shedders finish 15-28x inside it. So there
    # is no fuller answer for a shedding term to displace — the same request run
    # again sheds again — and the rule was buying nothing while costing those
    # terms 4-8 seconds on every keystroke, permanently.
    #
    # The reason is already in this file, one lane over: `red` costs 11,660 ms
    # against `sox`'s 39.6 ms because its trigrams are extractable but not
    # SELECTIVE. Selectivity lives in the data, not in the string, which is why
    # this is bimodal and why no static term rule can predict it.
    #
    # 🔴 WHAT THIS DOES NOT DO, because it is the half that must not drift: a
    # `futures_query_TIMED_OUT` still sets `_ta_degraded` and is still never
    # cached. That branch loses the whole futures stage and IS the sticky-wrong-
    # answer LAT-P007 describes. The rule is unchanged for the case it was
    # written for; only the bonus lane is let out from under it.
    #
    # 🔴 THE RESIDUAL COST, STATED RATHER THAN WAVED AWAY. If a term that
    # normally completes ever sheds once, its thinner body is now pinned until
    # the next request that completes overwrites it — bounded by the warmer's own
    # pass for a head term (~40 s) and by the 65 s TTL otherwise. Zero such
    # transients were observed in 35 trials, but "not observed" is not "cannot
    # happen", and a term that starts shedding intermittently is the state that
    # would make this trade a bad one. `futures_outcome_arm_SHED` is already a
    # `logger.error` with the term in it, so the evidence is on the record.
    #
    # #10225 CLOSES THE HALF OF THAT RESIDUAL WHERE A COMPLETE ENTRY IS LIVE. It
    # did happen: the warmer shed under the reader's 2 s bound and wrote over the
    # complete answer. A shed body now goes through `_typeahead_publish_thinner`,
    # which leaves a live complete entry alone (bytes AND TTL) and writes only
    # into an empty, expired or already-thin slot — so the #3399 permanent
    # shedders stay cached exactly as before. What remains is the half no cache
    # can fix: after a complete entry EXPIRES, a shed build is the best answer
    # there is and is stored. A complete build still writes unconditionally,
    # which is the partial→complete direction.
    #
    # LAT-P050: nor is a debug-evidence answer, for the mirror-image reason. It
    # is not incomplete, it is EXTRA — and writing it here would serve
    # `_evidence` to every normal user typing that prefix for the full TTL.
    #
    # LAT-P054: nor is a debug-timing answer, for exactly that reason — the
    # payload carries a `debug_timing` block, and caching it would ship per-stage
    # server timings to every normal user typing that prefix for the full TTL.
    if not _ta_degraded and not debug_evidence and not debug_timing:
        try:
            from app.tasks.redis_state import get_redis_client as _get_rc
            # 45 -> 65, LAT-P075, on Fable's ratification (GO ruling 4, 2026-08-19).
            # Mirrored by `typeahead_beat_budget.RESPONSE_CACHE_TTL_S`; a drift
            # between the two is a RED TEST, never a silently wrong derivation.
            _ta_body = _json.dumps(result, default=str)
            if _ta_outcome_arm_shed:
                # #10225: never over a live complete entry — see the block above.
                _ta_write = _typeahead_publish_thinner(
                    _get_rc(), _cache_key, 65, _ta_body
                )
            else:
                _get_rc().setex(_cache_key, 65, _ta_body)
                _ta_write = _TA_CACHE_WRITTEN
            _ta_receipt = _typeahead_cache_receipt.get()
            if _ta_receipt is not None:
                _ta_receipt["write"] = _ta_write
        except Exception:
            pass

    # Track query for trending searches (fire-and-forget, no PII).
    #
    # LAT-P078/#1866: SUPPRESSED for the warmer's own calls, and that suppression
    # is the fix for a closed feedback loop, not a tidiness. `typeahead_warmer`
    # reads the top-40 of this very zset to decide what to warm, and warms by
    # calling this route — so before this guard every pass incremented all 40 of
    # its own head terms by 1. At a ~50s pass that is ~1,700/day per head term
    # against ~3/day for a real query, so the head was self-sustaining and CLOSED:
    # once a term was in, it could not fall out, and no organic query could ever
    # break in. Measured on production 2026-08-21 — the top five scored 5414,
    # 5411, 5403, 5400, 5399, a spread of 15 across five terms, which is a
    # round-robin machine and not a human distribution. The result was that the
    # actual top of real search traffic (`masters winner`, `stanley cup`,
    # `nba champion` — ranks 1, 2 and 4 in `search_query_logs`) was never warmed
    # and cost users 4.0-5.2s against a <150ms budget, while the warmer reported
    # `warmed: 40/40` every pass. A "measured, never guessed" head that measures
    # the warmer is a guess with an instrument bolted to it.
    #
    # LAT-P080B/#2072: and the window is now a window. The write used to be a
    # bare `zincrby` + `expire(86400)` on ONE key, with the `expire` re-issued
    # on every write — so the TTL was reset thousands of times a day, the key
    # never reached it, and the "24h" counter was an all-time leaderboard.
    # `record_query` writes an hour-scoped bucket instead. The two fixes are
    # halves of one head: #1866 stops NEW pollution, #2072 drains the OLD, and
    # either one alone leaves the warmer heading from a frozen top-40.
    # LAT-P083/#2117: and the write now lives in `_record_trending`, called from
    # BOTH of this function's exits. It had one home and the function had two
    # ways out, so a term served from cache — i.e. a term we had successfully
    # warmed — was never counted. See `_record_trending` for the measurement.
    _record_trending(q)

    if _force_cache_rebuild.get():
        return result
    return await attach_typeahead_collections(db, result)


_TRENDING_REFRESH_LOCKS: dict[int, asyncio.Lock] = {}


def _get_trending_refresh_lock() -> asyncio.Lock:
    loop_id = id(asyncio.get_running_loop())
    lock = _TRENDING_REFRESH_LOCKS.get(loop_id)
    if lock is None:
        lock = asyncio.Lock()
        _TRENDING_REFRESH_LOCKS[loop_id] = lock
    return lock


@router.get("/search/trending")
async def get_trending_searches(db: AsyncSession = Depends(get_db)):
    """Return the top 5 held-entity search queries from the last 24 hours.

    #2072: sums rolling 24h hour-buckets via `read_window`.
    #3123: collapses per-keystroke `/typeahead` fragments via
    `collapse_typing_fragments` without changing what `typeahead_warmer` sees.
    #14324: resolves candidates strictly against held leagues, teams, and
    `entities`/`entity_aliases` (no `futures_markets`/`futures_outcomes` scans),
    caches the resolved five in Redis for 10 minutes with single-flight locking,
    and serves the last-good list on any error while logging one warning line.
    """
    rc = None
    try:
        from app.tasks.redis_state import get_redis_client
        from app.utils.search_trending import (
            FRAGMENT_SCAN_MULTIPLIER,
            collapse_typing_fragments,
            read_cached_trending,
            read_last_good_trending,
            read_window,
            release_trending_refresh_lock,
            try_acquire_trending_refresh_lock,
            write_cached_trending,
        )
        from app.utils.search_trending_resolver import resolve_trending_rows

        rc = get_redis_client()
        cached = read_cached_trending(rc)
        if cached is not None:
            return {"trending": cached}

        async with _get_trending_refresh_lock():
            cached = read_cached_trending(rc)
            if cached is not None:
                return {"trending": cached}

            acquired = try_acquire_trending_refresh_lock(rc)
            if not acquired:
                last_good = read_last_good_trending(rc)
                if last_good is not None:
                    return {"trending": last_good}
                return {"trending": []}

            try:
                served = 5
                rows = read_window(rc, served * FRAGMENT_SCAN_MULTIPLIER)
                collapsed = collapse_typing_fragments(rows)
                resolved = await resolve_trending_rows(db, collapsed, limit=served)
                items = [
                    {"query": query, "count": int(count)}
                    for query, count in resolved
                ]
                write_cached_trending(rc, items)
                return {"trending": items}
            finally:
                release_trending_refresh_lock(rc)
    except Exception:
        logger.warning(
            "search_trending: failed to resolve trending searches; serving last good list",
            exc_info=True,
        )
        try:
            from app.utils.search_trending import read_last_good_trending

            last_good = read_last_good_trending(rc)
            if last_good is not None:
                return {"trending": last_good}
        except Exception:
            pass
        return {"trending": []}


_SEARCH_COMPLETIONS_STAGE_BUDGET_MS = 1200
_SEARCH_COMPLETIONS_MIN_STAGE_TIMEOUT_MS = 50


async def _run_completion_stage(
    db: AsyncSession,
    stage_name: str,
    deadline: float,
    query_len: int,
    stmt,
) -> list:
    """Run one completions stage inside a savepoint so a timeout only drops that stage.

    Uses ``min(1200, ms_left)`` so all stages fit within the 1.5 s request deadline,
    and sheds without querying when less than 50 ms remains. ``_SEARCH_MIN_STAGE_TIMEOUT_MS``
    (2,000 ms) is deliberately not applied here because this route's per-stage budget
    is 1,200 ms, same principle as :func:`_search_outcome_arm_bound_ms`.
    """
    remaining_ms = int((deadline - time.monotonic()) * 1000)
    bound_ms = min(_SEARCH_COMPLETIONS_STAGE_BUDGET_MS, remaining_ms)
    if bound_ms < _SEARCH_COMPLETIONS_MIN_STAGE_TIMEOUT_MS:
        _log_search_partial_part(
            part=f"completions_{stage_name}",
            reason="shed",
            elapsed_ms=0,
            endpoint="search_completions",
        )
        return []

    await _apply_search_statement_timeout(db, deadline, bound_ms=bound_ms)
    nested = await db.begin_nested()
    try:
        rows = list((await db.execute(stmt)).all())
    except Exception as exc:  # noqa: BLE001 — savepoint rollback keeps outer txn alive
        await nested.rollback()
        if not _is_query_timeout(exc):
            raise
        logger.warning(
            "search completions %s stage timed out on len=%d", stage_name, query_len
        )
        return []
    await nested.commit()
    return rows


@router.get("/search/completions")
async def get_search_completions(
    q: str = Query(
        ...,
        min_length=2,
        max_length=_TYPEAHEAD_MAX_QUERY_CHARS,
        description="Partial search query (minimum 2 characters)",
    ),
    limit: int = Query(8, ge=1, le=12),
    db: AsyncSession = Depends(get_db),
):
    """Lightweight read-only catalog title completions while typing (840: D).

    Matches active catalog titles (teams, open futures markets, active/recent
    events) from two characters without calling any model or writing any
    search-log row or trending counter per keystroke.
    """
    from app.utils.search_completions import (
        ACTIVE_COMPLETION_EVENT_STATUSES,
        CompletionCandidate,
        rank_catalog_completions,
    )
    from app.utils.tennis_player_identity import not_a_tennis_player_row

    q_clean = " ".join(q.strip().split())
    if len(q_clean) < 2:
        return {"query": q_clean, "completions": []}

    escaped = _escape_like(q_clean)
    prefix_pat = f"{escaped}%"
    word_pat = f"% {escaped}%"
    now = datetime.now(timezone.utc)
    deadline = time.monotonic() + 1.5
    candidates: list[CompletionCandidate] = []

    team_stmt = (
        select(
            Team.name,
            Team.slug,
            Sport.key.label("sport_key"),
        )
        .join(Sport, Team.sport_id == Sport.id, isouter=True)
        .where(
            or_(
                Team.name.ilike(prefix_pat, escape="\\"),
                Team.name.ilike(word_pat, escape="\\"),
            ),
            # #11556: this list calls every row a team. A tour player is not one.
            not_a_tennis_player_row(),
        )
        .order_by(
            case(
                (Team.name.ilike(prefix_pat, escape="\\"), 0),
                else_=1,
            ),
            Team.name,
            # #14073: a school's same-name rows in a fixed order, so the 20 kept are the
            # same 20 on every request.
            Team.id,
        )
        .limit(20)
    )
    # #14073: a catch-all copy of a college row ("X (W)" under `basketball_other`) would
    # be offered as a second title to complete to.
    for row in drop_generic_copies_of_college_rows(
        await _run_completion_stage(db, "team", deadline, len(q_clean), team_stmt),
        get_name=lambda row: row.name,
        get_sport_key=lambda row: row.sport_key,
    ):
        if row.name:
            candidates.append(
                CompletionCandidate(
                    text=row.name,
                    kind="team",
                    sport_key=row.sport_key,
                    team_slug=row.slug,
                )
            )

    futures_stmt = (
        select(FuturesMarket.id, FuturesMarket.name)
        .where(
            FuturesMarket.status == "open",
            or_(
                FuturesMarket.resolution_date.is_(None),
                FuturesMarket.resolution_date >= now - timedelta(hours=6),
            ),
            or_(
                FuturesMarket.name.ilike(prefix_pat, escape="\\"),
                FuturesMarket.name.ilike(word_pat, escape="\\"),
            ),
        )
        .order_by(
            case(
                (FuturesMarket.name.ilike(prefix_pat, escape="\\"), 0),
                else_=1,
            ),
            FuturesMarket.name,
        )
        .limit(20)
    )
    for row in await _run_completion_stage(db, "futures", deadline, len(q_clean), futures_stmt):
        if row.name:
            candidates.append(
                CompletionCandidate(
                    text=row.name,
                    kind="futures",
                    market_id=row.id,
                )
            )

    event_stmt = (
        select(
            Event.id,
            Event.away_team_name,
            Event.home_team_name,
            Sport.key.label("sport_key"),
        )
        .join(Sport, Event.sport_id == Sport.id, isouter=True)
        .where(
            Event.status.in_(ACTIVE_COMPLETION_EVENT_STATUSES),
            Event.commence_time >= now - timedelta(days=3),
            Event.commence_time <= now + timedelta(days=30),
            or_(
                Event.away_team_name.ilike(prefix_pat, escape="\\"),
                Event.away_team_name.ilike(word_pat, escape="\\"),
                Event.home_team_name.ilike(prefix_pat, escape="\\"),
                Event.home_team_name.ilike(word_pat, escape="\\"),
            ),
        )
        .order_by(Event.commence_time.asc())
        .limit(20)
    )
    for row in await _run_completion_stage(db, "events", deadline, len(q_clean), event_stmt):
        title = _typeahead_event_text(
            row.away_team_name,
            row.home_team_name,
            row.sport_key,
        )
        if title:
            candidates.append(
                CompletionCandidate(
                    text=title,
                    kind="event",
                    sport_key=row.sport_key,
                    event_id=row.id,
                )
            )

    return {
        "query": q_clean,
        "completions": rank_catalog_completions(q_clean, candidates, limit=limit),
    }


#: The size of the zero-state suggestion window on `/search`.
#:
#: LAT-P124: this was three separate `8` literals — the slice that builds the
#: response and the `break` in every section's loop. They were already the same
#: number by coincidence of authorship; the skip added in `search_suggestions`
#: makes them the same number by REQUIREMENT, because a section is skipped
#: exactly when its loop would have broken on its first iteration. Naming the
#: constant is what stops a later edit moving one of them and turning a
#: provable no-op into silent truncation.
_MAX_SUGGESTIONS = 8


#: How many "biggest mover" chips section 3 may contribute. Unchanged from the
#: `.limit(5)` literal it replaces; named because the pool below is sized
#: against it.
_SUGGESTION_MOVERS_LIMIT = 5


#: 🔴 #3685: HOW MANY OF THE EIGHT CHIPS ONE SECTION MAY OWN.
#:
#: Production, 2026-09-06 20:50Z, the first row of `/search`: all eight chips
#: came from section 1 — four AAA baseball games, an English NINTH-TIER
#: non-league match, and three others — on a Saturday with the US Open and a
#: full college-football slate. Section 5, which #2286 had just brought back
#: from the dead and which orders by real `volume_24h` (`Presidential Election
#: Winner 2028`, `US Open Men's Singles Winner`, `College Football National
#: Championship`), could not reach the row AT ALL: section 1 runs first, filled
#: the window, and `_section_full` skipped every later section. #2286 shipped
#: and half of it was invisible.
#:
#: Two things fix that and they are not alternatives. The tier gate (below, in
#: the sections themselves) stops minor-league rows being candidates; this table
#: stops any ONE section owning the row even when every candidate is legitimate.
#: #3675 gave section 3 a per-MARKET cap for the same reason one section over.
#:
#: Section 5 is deliberately ABSENT, i.e. uncapped: it is the backfill. On a
#: quiet Tuesday with no live tier-1/2 game, nothing else has anything to say and
#: a row of the eight most-traded championship markets is a good row, not a
#: failure. Capping it would leave the window half empty to no one's benefit.
#:
#: Slack flows forward on its own: a section that under-delivers leaves the
#: global window open and the next section takes what it can use.
_SUGGESTION_SECTION_BUDGETS = {1: 3, 2: 2, 3: 1, 4: 1}


#: 🔴 #3685, CERT-2138's REPAIR (`LAT-P253-RESERVE-THE-MARQUEE-SLOT`): SLOTS THE
#: TIMELY SECTIONS MAY NOT TAKE, HOWEVER MUCH THEY HAVE TO SAY.
#:
#: The first presentation relied on the budgets summing to 7 — one short of the
#: window — so section 5 always got "at least one slot". The grader saturated all
#: four budgets and showed that ONE slot is not the declared ship: the row came
#: back with the seven timely chips and `Presidential Election Winner 2028`,
#: and `US Open Men's Singles Winner` — the SECOND row of the measured volume
#: order, and the actual thing a person opens Search for on that Saturday — was
#: still absent. "Reachable" and "reaches the marquee" are different claims and
#: the arithmetic only bought the first.
#:
#: So the guarantee is now a floor with a name instead of a remainder: sections
#: 1-4 may fill at most `_MAX_SUGGESTIONS - _SUGGESTION_BACKFILL_RESERVE` slots
#: between them, and the volume-ordered section gets the rest. THREE, not two:
#: the named marquee chip is rank 2 today, and a reserve sized exactly to
#: today's ranking dies the first time one new market outranks it. Three covers
#: `Presidential Election Winner 2028`, `US Open Men's Singles Winner` and
#: `College Football National Championship` on the measured order, and keeps a
#: slot of headroom over the one that matters.
#:
#: The two mechanisms are not redundant. Without the per-section budgets, section
#: 1 alone would take all five of the timely slots; without this reserve, the
#: four of them together squeeze the marquee off the row. Each is the other's
#: blind spot.
#:
#: ⚠️ WHAT IT COSTS, SAID OUT LOUD: if section 5 returns FEWER rows than the
#: reserve, the row is short by the difference — sections 1-4 have already
#: finished by then and nothing re-opens them. On production that is a
#: hypothetical (3,126 tier-1 open markets, 1,024 with positive `volume_24h`),
#: and the honest failure of a dead section 5 is a five-chip row plus the
#: `_log_dead_suggestion_section` line that says which section died. A spillover
#: pass would fix the hypothetical and would mean holding every section's
#: rejected candidates for a re-run; it is not worth that, and this note is here
#: so the next author decides that with the trade in front of them.
_SUGGESTION_BACKFILL_RESERVE = 3

#: 🔴 #3675: SECTION 3 IS NOW ALLOWED TO CONTRIBUTE NOTHING, AND THAT IS THE
#: DESIGN RATHER THAN A SIDE EFFECT.
#:
#: `_mover_chips` refuses prop rows and rows whose outcome names no entity, and
#: those rows are not scattered through the ranking — they ARE the top of it,
#: because `abs(change_24h) DESC` sorts the thinnest markets first. Measured on
#: production 2026-09-06, the top forty movers: rows 1-21 all refused (map
#: handicaps, rounds handicaps, O/U totals, map-N winners, and the bare `Yes` /
#: `Over` / `Match Winner` that #3675 was filed about), first entity at row 22
#: (`Maayan Laron`), then `Denver`, `Houston`, `Cormac Sharvin` at row 37.
#:
#: So on a day like that one, a scan of five yields five refusals and no chips.
#: The tempting move is to widen the scan until something survives. It was
#: considered and REJECTED: rows 22, 23 and 37 are thin-market noise too — they
#: differ from rows 1-21 only in having an entity-shaped name — and #3675's own
#: reading of the ordering is that "the biggest movers are, structurally, the
#: least liquid markets". Digging deeper into that ordering finds more of it.
#:
#: The slots are better spent downstream. Section 5 ranks by `volume_24h`, i.e.
#: by what people are actually trading, and its top is the Presidential Election
#: and the US Open. A quiet section 3 hands its five slots to that, which is the
#: row a person wants. Widening the scan would also re-open the LAT-P151
#: superset argument, which is sized against a limit of five.
#:
#: What this must NOT become is #2286's disease — a section nobody notices is
#: dead. It is not dead: it fires the moment a mover names an entity and is not
#: a prop, and the guard test drives exactly that case.

#: Outcome names that name a SIDE of a market rather than a thing to look up.
#:
#: 🔴 #3675 defect 1: production served a chip whose query was the word `Yes`
#: and one that was `Match Winner`. Tapping them ran `/search?q=Yes`.
#:
#: 🔴 #6893: THE STATE OF A CONTEST IS A SIDE LABEL, AND THE LONGER PHRASINGS
#: WERE MISSING. On 2026-09-18 the FIRST card of the row read
#: `Completed Match — Falling -98.9 points — M15 Hurghada: Chirag Duhan ...`:
#: outcome 230896865 at `current_probability = 0.001` on market 61317583, i.e.
#: a retirement, sold as the day's biggest mover under a headline naming no
#: thing. It walked through all three of #3987's gates legitimately — `field`
#: shape, no token-initial digit, `event_id IS NULL` so the tier gate's NULL arm
#: carried it, and 0.001 is neither of the exact endpoints defect 1 bars.
#:
#: The membership test is whole-name and casefolded, so `tie` and `match winner`
#: were already refusing 50 eligible rows on the same ranking — the list works,
#: it simply did not carry the yes-side of "will this match be completed?".
#:
#: ⚠️ THIS IS NOT THE WIDENING `test_the_corpus_separates_two_classes_and_not_one_string`
#: ARGUES AGAINST. That argument is about the LADDER class (`At least 7%`,
#: `Cut more than 25bps`), which is generated by a grammar and is therefore
#: open-ended, so it got a regex. A contest STATE is a closed vocabulary and
#: this frozenset is its documented home; the four added here are the complete
#: set of phrase-shaped names that survive `_suggestion_is_prop_text` and
#: `_suggestion_entity_name` today, measured over all 659 distinct outcome
#: names on fixture markets in the live eligible pool, not guessed from the one
#: string in #6893's title.
#:
#: ⚠️ `Cleveland scores first TD` survives too and is deliberately NOT here: it
#: embeds a team name, so it is an instance rather than a vocabulary entry, and
#: listing it would need one line per club. Its market
#: (`Cleveland vs Tampa Bay: First Team to Score a TD`) is a prop, so it belongs
#: to `_SUGGESTION_PROP_MARKERS`, which is a separate call.
_SUGGESTION_SIDE_LABELS = frozenset(
    {
        "yes",
        "no",
        "over",
        "under",
        "draw",
        "tie",
        "even",
        "odd",
        "winner",
        "match winner",
        "map winner",
        "series winner",
        "either",
        "neither",
        "both",
        "other",
        "any other",
        "field",
        "the field",
        # #6893, measured on production 2026-09-18.
        "completed match",
        "both teams to score",
        "both teams to score in first half",
        "any other score",
    }
)

#: Substrings that mark a row as a LINE inside a market rather than a market.
#:
#: ⚠️ WRITTEN HERE RATHER THAN BORROWED FROM THE MATCHER, DELIBERATELY. There are
#: prop-detecting helpers in `app/utils/`, and reusing one here would be the wrong
#: shape of correct: a matcher helper is PERMISSIVE by design — its job is to
#: accept a prop row so the row can be linked — where a display rule has to REFUSE
#: exactly the rows the matcher exists to accept. The two rules disagree on
#: purpose, so they do not get to share a list.
_SUGGESTION_PROP_MARKERS = (
    "handicap",
    "spread",
    "o/u",
    "over/under",
    "total rounds",
    "total games",
    "total maps",
    "total points",
    "games total",
    "points total",
    "rounds total",
    "asian",
)

#: `Map 1 Winner`, `Map 2 Rounds Handicap`, `Map 3 Total Rounds: ...` — the map
#: number is the tell, and it appears in market titles as often as outcome names
#: (`Counter-Strike: Heroic vs 1WIN - Map 2 Winner` is a MARKET).
_SUGGESTION_MAP_LINE_RE = re.compile(r"\bmap\s*\d", re.IGNORECASE)

#: A parenthesised signed number — `(-1.5)`, `(+6.5)` — is a betting line and
#: never part of an entity's name.
_SUGGESTION_LINE_NUMBER_RE = re.compile(r"\(\s*[-+]\s*\d")

#: An entity chip is short. `Cormac Sharvin` is 14 characters; the market title
#: that leaked into production as a query,
#: `Map 1 Rounds Handicap: K27 (-6.5) vs Nordic Partners Gaming  (+6.5)`, is 67
#: and wrapped to two lines in the row. The bound is generous on purpose: it is
#: the last of five refusals, not the first.
_SUGGESTION_ENTITY_MAX_LEN = 40

#: 🔴 #3987 DEFECT 2: A TOKEN THAT BEGINS WITH A DIGIT IS A THRESHOLD, NOT A NAME.
#:
#: #3675 fixed its instance (`Yes`) and not its grammar, and the grammar shipped
#: a new instance: production served `Cut more than 25bps` — "Surging +94.5% —
#: Bank of Korea rate decision..." — on 2026-09-08. Tapping it is worse than an
#: empty page: `/search?q=Cut more than 25bps` tokenises to `cut`/`rate decision`
#: and returns a scatter of rate-decision markets that does NOT include the Bank
#: of Korea market the chip was about.
#:
#: The class was measured on production before this rule was written (top 40
#: event-less movers, LAT-P269/LAT-P270): `At least 7%`, `At least 48%`,
#: `Above 90`, `Above 20K`, `6 to 8 points`, `15+ points`, `32°C`,
#: `Category 5 or above`, `3+ Trophies`, `Richard Neal, ≥10%`, `Hike 25bps`,
#: `Valur Reykjavik 3 - 1 Thor Akureyri`. Thirty such rows in the live pool, and
#: on inspection **every one of them is a ladder rung or a scoreline** — zero
#: entities. The rule is one regex over that whole class rather than a denylist
#: of the markers that produced today's instance (`at least`, `above`,
#: `category`, `bps`), because a denylist of known-unknowns hands the claim to
#: the first new state, which is precisely how `Yes` became `Cut more than 25bps`.
#:
#: ⚠️ TOKEN-INITIAL, NOT "CONTAINS A DIGIT", AND THE DIFFERENCE IS MEASURED. A
#: digit glued after letters is part of a name: production carries `deadmau5`,
#: `GENER8ION`, `T1` and `T1 Esports Academy` in open field markets, and
#: `contains a digit` refuses all four. `(?<!\w)\d` keeps them.
#:
#: ⚠️ WHAT IT COSTS, SAID OUT LOUD: a proper noun whose name STARTS a token with
#: a digit goes with the ladders — `Philadelphia 76ers`, `San Francisco 49ers`.
#: `25bps` and `76ers` are not structurally distinguishable, so the trade is
#: real and was taken deliberately: two franchise names lost from ONE section of
#: the row (both still reachable through sections 1, 2, 4 and 5, which name teams
#: from the EVENT and never from an outcome), against a class of chips that lead
#: nowhere. Neither is in the moving pool today; both were checked.
_SUGGESTION_NUMERIC_TOKEN_RE = re.compile(r"(?<!\w)\d")


def _suggestion_is_prop_text(text: str) -> bool:
    """True when `text` names a line inside a market rather than a market.

    Applied to the outcome name AND the market name, because #3675's production
    sample had it both ways round: outcome `Map Handicap: HERO (-1.5) vs 1WIN
    (+1.5)` under market `Counter-Strike: Heroic vs 1WIN`, and outcome `Yes`
    under market `Map Handicap: HERO (-1.5) vs 1WIN (+1.5)`. Checking one side
    only passes half of them through.
    """
    if not text:
        return False
    lowered = text.lower()
    if any(marker in lowered for marker in _SUGGESTION_PROP_MARKERS):
        return True
    return bool(
        _SUGGESTION_MAP_LINE_RE.search(text) or _SUGGESTION_LINE_NUMBER_RE.search(text)
    )


def _suggestion_entity_name(outcome_name: str) -> Optional[str]:
    """The outcome name if a person could plausibly type it into search, else None.

    This is the "or a market title" half of #3675's acceptance. A market title is
    long, carries a `:` separator or a ` vs ` fixture, and describes a question;
    an entity is a short proper noun — `Cormac Sharvin`, `Maayan Laron`,
    `Denver`. Returning None is a real answer: the caller SKIPS the row rather
    than falling back to anything, because every available fallback here is a
    string #3675 exists to keep off the row.
    """
    if not outcome_name:
        return None
    name = " ".join(outcome_name.split())
    if not name or len(name) > _SUGGESTION_ENTITY_MAX_LEN:
        return None
    if name.casefold() in _SUGGESTION_SIDE_LABELS:
        return None
    if ":" in name or " vs " in name.casefold() or " vs. " in name.casefold():
        return None
    if not any(ch.isalpha() for ch in name):
        return None
    # #3987 defect 2. LAST of the refusals, like the length bound above it: the
    # market's own shape has already removed the ladder markets wholesale
    # (`_SUGGESTION_MOVERS_EXCLUDED_SHAPES`), and this catches the threshold
    # outcomes that live inside `field` markets — `Category 5 or above`,
    # `3+ Trophies`, `Cut more than 25bps` — which no shape filter can see.
    if _SUGGESTION_NUMERIC_TOKEN_RE.search(name):
        return None
    return name


def _popular_market_label(market) -> str:
    """Section 5's chip label: why this market is on the row. #8607.

    The section ranks tier-1 open markets by `volume_24h`, and on production
    (2026-09-25) about half its top 40 are elections, the Nobel Peace Prize and TV
    shows, which is how `Maine Senate winner?  Championship odds` reached the row.
    Only a `championship` market is named one; every other market is here
    because it is popular.
    """
    if getattr(market, "category", None) == "championship":
        return "Championship odds"
    return "Popular market"


def _mover_chips(rows, *, limit: int = _SUGGESTION_MOVERS_LIMIT) -> list[dict]:
    """Turn ranked mover outcomes into section 3's chips. #3675, all three defects.

    Kept out of `_build_search_suggestions` so the guard test can drive it with
    the exact eight rows production served on 2026-09-06 — including the three
    that shared market `60333165`, which is the only way to see defect 3 at all.

    Each row is an outcome carrying `.name`, `.market_id`, `.probability_change_24h`
    and a loaded `.market`; the market may carry a loaded `.event`.
    """
    from app.utils.futures_market_snapshot import dated_movement_points

    chips: list[dict] = []
    seen_market_ids: set = set()

    for outcome in rows:
        if len(chips) >= limit:
            break

        market = getattr(outcome, "market", None)
        market_name = getattr(market, "name", "") or ""

        # 🔴 DEFECT 3. `_add` dedups on the query STRING, which three different
        # handicap lines off one market trivially defeat — market 60333165 took
        # chips 4, 5 and 6 of eight. The market id is the thing that has to be
        # unique, and only this loop knows it.
        market_id = outcome.market_id
        if market_id in seen_market_ids:
            continue

        # 🔴 DEFECT 2. The display rule, before anything else: a prop row is not
        # a thing to discover whatever else is true about it, including when the
        # market IS linked to an event and could therefore have named a team.
        if _suggestion_is_prop_text(outcome.name) or _suggestion_is_prop_text(market_name):
            continue

        # 🔴 DEFECT 1. The query is the entity, resolved the way sections 1, 2
        # and 4 resolve theirs — the team, then the outcome if the outcome is
        # itself a name. There is no third branch on purpose.
        event = getattr(market, "event", None) if market is not None else None
        home = getattr(event, "home_team_name", None) if event is not None else None
        away = getattr(event, "away_team_name", None) if event is not None else None
        if home and away:
            query = home if len(home) <= len(away) else away
        else:
            query = _suggestion_entity_name(outcome.name)
        if not query:
            continue

        # 🔴 DEFECT 4 (#5608). `probability_change_24h` is a probability DELTA in
        # 0-1 units — every writer stores it as `new - previous` — so `* 100` is
        # percentage POINTS, and this line labelled them `%`. A candidate who went
        # 37.8% -> 47.8% read as "Surging +10.0%", which a reader takes as a tenth
        # more than they had (~4.8 points): under half the real move, in a unit the
        # number was never in. Same defect as the Discover golf pill (#4066) and the
        # eight futures sentence sites (#5619); this is the last surface of that
        # family. `_points` is the house display formatter those two now share —
        # it takes the ABSOLUTE magnitude, drops the trailing zero and says
        # "1 point" singular, so the sign stays out here where the chip wants it.
        # #12658: the stored delta nominates candidates. Use the same dated
        # reading as the movers list and market detail to label the chip.
        change = dated_movement_points(
            market,
            getattr(outcome, "id", None),
            getattr(outcome, "current_probability", None),
            outcome.probability_change_24h,
        )
        if not change:
            continue
        direction = "Surging" if change > 0 else "Falling"
        sign = "+" if change > 0 else ("-" if change < 0 else "")
        pct = f"{sign}{format_movement_points(change)}"
        short_market = market_name
        if len(short_market) > 30:
            short_market = short_market[:27] + "..."

        seen_market_ids.add(market_id)
        chips.append(
            {
                "query": query,
                "label": f"{direction} {pct} — {short_market}",
                "market_id": market_id,
            }
        )

    return chips

#: The market pool section 3 ranks inside — see `app/utils/movement_pool.py` for
#: why the pool is a provable SUPERSET of the answer rather than a sample.
#:
#: 400 is `/api/futures/movers`' own floor (`_MOVERS_POOL_MIN`), reused rather
#: than re-derived, and it is 80x this section's ask of five. Verified on
#: production 2026-08-30, one atomic statement per probe so both arms read the
#: same snapshot (`sql_fingerprint` b2e02339a8f83f30 and siblings):
#:
#:     legacy top-5  -> 5 of 5 inside the pool of 400
#:     legacy top-20 -> 20 of 20 inside the pool of 400
#:     legacy top-50 -> 50 of 50 inside the pool of 400
#:
#: i.e. the bound still held with ten times, and then twenty-five times, the
#: rows this section can actually use.
_SUGGESTION_MOVERS_POOL = 400

#: Statuses section 3 counts. `open` alone, which is what this section has always
#: asked for — deliberately NOT widened to `/movers`' `('open','active')`, because
#: this queue ships a cost change and widening the status list would change which
#: chips a person sees.
_SUGGESTION_MOVERS_STATUSES = ("open",)

#: Reversible without a deploy, and the legacy arm is also the ORACLE the
#: equivalence gate drives both paths through — the same arrangement LAT-P108
#: shipped for `/api/futures/movers` under `FUTURES_MOVERS_POOLED`.
_SUGGESTION_MOVERS_POOLED = os.getenv(
    "SEARCH_SUGGESTIONS_MOVERS_POOLED", "1"
).strip().lower() not in ("0", "false", "no")

#: 🔴 #3987 DEFECT 2, THE STRUCTURAL HALF: MARKET SHAPES WHOSE OUTCOME NAMES ARE
#: NEVER AN ENTITY.
#:
#: `futures_markets.market_type` (queue #194, written by `app.utils.market_shape`)
#: already records what a market IS. Read on production 2026-09-08 over every
#: open market carrying a `max_movement_24h`:
#:
#:     quantity          1,732   `At least 7%`, `Above 90`, `6 to 8 points`, `32°C`
#:     container_member    982   `Yes` (a leg inside a parent market)
#:     unshaped            459   `Yes` (a bare binary claim)
#:     field             2,016   `Enzo Fernandez`, `Madonna`, `Wout Van Aert`
#:     duel                380   `Joao Cunha Cunha`
#:
#: The first three shapes cannot produce a chip — every one of their outcome
#: names is a ladder rung or the word `Yes`, which `_mover_chips` refuses at
#: display time. Refusing them THERE is not free: `LIMIT 5` is in the statement,
#: so five refused rows are five spent slots and section 3 serves nothing. That
#: is exactly why #3987 defect 1's settled gate went into the query, and this is
#: the same argument for the same reason.
#:
#: ⚠️ A DENYLIST, AND DELIBERATELY NOT AN ALLOWLIST — the opposite of the usual
#: advice, because here the unknown is on the other side. `market_type` is
#: NULLABLE and the backfill lags: 39 open markets had a NULL shape when this
#: shipped and **all 39 were created that same day**, i.e. precisely the
#: brand-new markets most likely to be moving. A sixth value (`participation`,
#: 12 rows) is already in production and is not in the model's own comment. An
#: allowlist of `('field','duel')` would silently drop both classes; a denylist
#: fails OPEN into `_mover_chips`, which is a real defense and not a hope.
#:
#: `claim` joined with classifier v3 (#12221): its outcome names are only ever
#: `Yes`/`No`, and the 954 lone-`Yes` Kalshi binaries counted under `unshaped`
#: above move to it.
_SUGGESTION_MOVERS_EXCLUDED_SHAPES = ("quantity", "unshaped", "container_member", "claim")


def _suggestion_movers_market_outerjoins() -> tuple:
    """PK-keyed 1-to-0..1 joins needed by `_suggestion_movers_market_conditions` (#13610)."""
    return (
        (Event, Event.id == FuturesMarket.event_id),
        (Sport, Sport.id == Event.sport_id),
    )


def _suggestion_movers_market_conditions() -> tuple:
    """Section 3's MARKET-level eligibility — #3987 defects 2 and 3.

    Market-level on purpose: these go inside the pool (see
    `movement_pool.market_pool_subquery`, which explains why the position is
    load-bearing) and into the legacy arm's `WHERE`, so both arms rank the same
    population and the equivalence oracle keeps grading them together.

    🔴 DEFECT 3 IS THE TIER GATE SECTIONS 1 AND 2 HAVE AND THIS SECTION NEVER
    DID. #3987 was filed on an ITF M25 futures tennis match reaching the row on
    the same day the US Open was running — #3685's complaint arriving through
    the other door. The predicate is the SAME helper sections 1 and 2 call, so
    the three cannot drift, and `tier_12_sport_keys` (rather than the obvious
    comprehension over `LEAGUE_TIERS`) is what keeps every Grand Slam match
    eligible: `events` spells them `tennis_atp_us_open`, the table spells them
    `tennis_us_open`, and a bare comprehension excludes the marquee (#2552).

    🔴 #13610: resolved via PK-keyed `LEFT OUTER JOIN events` + `sports`
    (`_suggestion_movers_market_outerjoins`) rather than `FuturesMarket.event_id
    IN (SELECT Event.id ...)`, because materializing all historical tier-1/2
    `events` rows past `work_mem` flips Postgres to an unhashed `SubPlan 1`
    scan/temp spill (15-42 s), and correlated `EXISTS` flips the outer query to
    `Parallel Seq Scan on futures_outcomes`.

    ⚠️ `event_id IS NULL` IS AN ARM OF THE GATE, NOT AN OVERSIGHT. A league tier
    is a fact about a GAME. Section 3's whole distinctive contribution is
    markets that are not games — `EPL Playmaker Award`, `Vuelta a Espana: Green
    Jersey Winner`, `MTV Video Music Awards`, `College GameDay Week 6 Location`
    — and nothing else on the row can show them (1, 2 and 4 are event sections;
    5 ranks by volume). Dropping this arm would not tighten the gate, it would
    delete the section: 100% of the rows section 3 served in the measured
    production sample were event-less.
    """
    from app.utils.highlights import tier_12_sport_keys

    return (
        or_(
            FuturesMarket.market_type.is_(None),
            FuturesMarket.market_type.notin_(_SUGGESTION_MOVERS_EXCLUDED_SHAPES),
        ),
        or_(
            FuturesMarket.event_id.is_(None),
            Sport.key.in_(tier_12_sport_keys()),
        ),
    )


def _build_suggestion_movers_query(*, pooled: bool):
    """Section 3's query: the five biggest 24h movers in open futures markets.

    🔴 THIS IS THE 1.14 GB THAT LAT-P124 MEASURED AND COULD NOT REMOVE, REMOVED.

    The legacy arm (`pooled=False`, kept verbatim below) is the statement this
    route has always issued. `abs()` is not indexed, and the `futures_markets`
    join sits ABOVE the sort, so `LIMIT 5` cannot bound it: PostgreSQL reads all
    of `futures_outcomes` and sorts every survivor to disk to emit five rows.
    Production `EXPLAIN (ANALYZE, BUFFERS)`, 2026-08-30, fingerprint
    775d6ff2b74e14cd::

        Limit                                      9,498 ms
          Nested Loop  (futures_markets, ABOVE the sort)
            Gather Merge
              Sort   external merge, 5,736 kB to DISK
                parallel Seq Scan futures_outcomes
        146,425 shared blocks (~1.14 GB)   Shared I/O Read Time 15,428 ms

    LAT-P124 wrote down the right diagnosis and the wrong conclusion: it named an
    expression index as the permanent form, parked it as **P124-1** because DDL
    is integrator-owned (ruling 080), and LAT-P139 then parked it a second time
    while shipping a cache in front of the same 9 s. Neither queue noticed that
    `/api/futures/movers` — one route file over — had already SOLVED this exact
    statement in LAT-P108 without any DDL, and shipped the proof.

    ✅ The pooled arm restricts the ranking to the top 400 markets by
    `max_movement_24h`, which is a provable superset of the answer (the argument,
    and why it is a bound and not a sample, is `app/utils/movement_pool.py`).
    Same production minute, fingerprint 8dcd7c6b-class plan::

        Limit                                        588 ms
          Sort   top-N heapsort, in MEMORY
            Nested Loop
              Index Scan ix_futures_markets_max_movement   400 rows,   7.7 ms
              Index Scan ix_fo_market_movement
        3,629 shared blocks

    **9,498 ms -> 588 ms, 146,425 blocks -> 3,629.** No migration, no new beat,
    no cache change, and P124-1 stops being the thing this surface is waiting on.

    ⚠️ WHAT THE BOUND COSTS, STATED RATHER THAN DISCOVERED LATER: an outcome in a
    market whose `max_movement_24h` has never been written is outside the pool and
    therefore outside the answer, however far it has moved. That is the same trade
    `/api/futures/movers` has shipped since 2026-08-28, and it is the reason the
    rollback flag above exists.
    """
    from app.utils.movement_pool import market_pool_subquery

    conditions = [
        FuturesOutcome.probability_change_24h.isnot(None),
        func.abs(FuturesOutcome.probability_change_24h) > 0.02,
        # 🔴 #3987. A CERTAINTY IS NOT A MOVEMENT. An outcome at probability 1.0
        # has not surged, it has RESOLVED — and because `probability_change_24h`
        # is largest exactly when a thing resolves, ranking by |change| was
        # actively BIASED TOWARD settled outcomes. On production `635faf8c` the
        # single biggest mover on the row was `Completed Match` at
        # `current_probability = 1.0000`, promoted as "Surging +99.0%": the
        # standing *settled means settled* ruling, broken on a discovery surface.
        #
        # This is an ELIGIBILITY rule, not a display rule, so it belongs here and
        # not in `_mover_chips` — a settled row filtered at display time has
        # already consumed one of the five `LIMIT` slots, and the specimen above
        # was rank 1, so the row would simply have served four chips.
        #
        # In `conditions` (rather than on one arm) so BOTH arms carry it and
        # `test_pooled_arm_equals_the_full_scan_oracle` keeps grading it.
        #
        # ⚠️ WRITTEN OUT RATHER THAN AS `current_probability < 1.0` BECAUSE THE
        # COLUMN IS NULLABLE. `NOT (NULL >= 1.0)` is NULL, not true, so the terse
        # spelling would have silently dropped every outcome whose probability is
        # unknown — 4 live rows in the pool of 2,047 when this shipped, none of
        # them settled. Unknown is not resolved; those rows stay.
        #
        # 🔴 #8606. THE BOUNDARY IS WHERE THE PRICE READS 0% OR 100%, NOT AT 0 AND 1.
        # Production 2026-09-25 11:19Z, first chip on the row: `Shiyu Ye  Falling
        # -82.4 points — W15 Maanshan: Shiyu Ye vs Z...` — market 62178337, a
        # finished ITF match (`Completed Match` = 0.9995), her outcome at 0.0005.
        # The exact-endpoint gate above let it through by five ten-thousandths.
        # #3987 declined to widen on judgement ("anything above 0.95 is basically
        # over"); this is not that. `FEED_MIN_REAL_PROBABILITY` (0.5%, #921) is the
        # display-rounding boundary — the chip's destination prints 0% — and it is
        # the same threshold `routes/futures.py::_detect_elimination` calls
        # eliminated. A price the reader sees as 0% or 100% is a result, and the
        # *settled means settled* ruling already says a result is not a movement.
        # #3987's live 0.98 Bank of Korea row sits well inside and stays.
        or_(
            FuturesOutcome.current_probability.is_(None),
            and_(
                FuturesOutcome.current_probability >= FEED_MIN_REAL_PROBABILITY,
                FuturesOutcome.current_probability <= 1 - FEED_MIN_REAL_PROBABILITY,
            ),
        ),
    ]

    # #3987 defects 2 and 3. MARKET-level, so they go where the markets are
    # ranked: INSIDE the pool on the pooled arm (the superset proof is relative
    # to the population the pool was cut from) and in the `WHERE` on the legacy
    # arm. Both arms therefore rank the same population and the equivalence
    # oracle keeps grading the gate.
    market_conditions = _suggestion_movers_market_conditions()
    market_outerjoins = _suggestion_movers_market_outerjoins()

    if pooled:
        # `market_id IN pool` carries the status filter — the pool is already
        # restricted to `_SUGGESTION_MOVERS_STATUSES` — so the join is not
        # re-stated here. Re-stating it would put `futures_markets` back above
        # the sort, which is the whole defect.
        query = select(FuturesOutcome).where(
            *conditions,
            FuturesOutcome.market_id.in_(
                market_pool_subquery(
                    pool_size=_SUGGESTION_MOVERS_POOL,
                    statuses=_SUGGESTION_MOVERS_STATUSES,
                    conditions=market_conditions,
                    outerjoins=market_outerjoins,
                )
            ),
        )
    else:
        query = select(FuturesOutcome).join(FuturesMarket)
        for target, onclause in market_outerjoins:
            query = query.outerjoin(target, onclause)
        query = query.where(
            FuturesMarket.status.in_(_SUGGESTION_MOVERS_STATUSES),
            *market_conditions,
            *conditions,
        )

    return (
        query.order_by(func.abs(FuturesOutcome.probability_change_24h).desc())
        # #3675: the market's EVENT comes along now, because that is where
        # section 3's chip text comes from when the market has one — the same
        # team name sections 1, 2 and 4 print. One extra PK-keyed `IN` over at
        # most five ids, on a path that already pays two.
        .options(selectinload(FuturesOutcome.market).selectinload(FuturesMarket.event))
        .limit(_SUGGESTION_MOVERS_LIMIT)
    )


@router.get("/search-suggestions")
async def search_suggestions(
    db: AsyncSession = Depends(get_db),
):
    """The `/search` zero-state chips — the CACHE POLICY.

    The build is `_build_search_suggestions` below and its five sections are
    unchanged apart from where section 2's label comes from (see there).

    LAT-P139 closes the half LAT-P124 named and left. That queue gave this route
    a cache that finally wrote — its `setex` had referenced two unbound names
    behind a bare `except`, so three consecutive production reads measured
    12.2 s / 14.5 s / 7.5 s — and its own closing sentence said what remained:
    *"this degrades to slow once a minute, never to wrong."*

    Measured on production `b7a7bbd0`, 2026-08-30, `x-timing-split` server time:

        first touch, cold slot                 12,782 ms
        +2 s / +4 s / +6 s / +8 s (in TTL)         15-24 ms
        after 65 s idle — ONE TTL EXPIRY        8,338 ms

    The wait did not go away, it acquired a schedule: every ~60 s the next
    person to open Search pays the whole build.

    🔴 LAT-P151 (2026-08-30) MADE THAT BUILD ~0.6 s, so the three numbers above
    are history and the fourth column of this route's story is closed. The
    mechanism is `_build_suggestion_movers_query`; the short version is that
    section 3's `ORDER BY abs(probability_change_24h) DESC` now ranks inside the
    top 400 markets by `max_movement_24h` instead of sorting 1.14 GB of
    `futures_outcomes` to disk. Measured on production the same day:
    **9,498 ms -> 588 ms.** The serve order below is unchanged — a cheap build
    does not make a cache pointless, it makes a cache MISS survivable.

    Serve order, fastest first:

      L1  Redis primary  — 60 s, unchanged, and the SAME production key.
      L1s Redis mirror   — 24 h, served while young enough, with ONE rebuild
                           scheduled behind it. This is the new one and it is
                           what makes the 61st-second reader not pay.
      build              — what that reader used to do.

    🔴 WHY THE MIRROR IS LEGAL, WHEN LAT-P124 CORRECTLY SAID IT WOULD NOT BE.
    Its objection was that `label` bakes a countdown, so an old copy prints a
    wrong minute count. That objection is not argued with — the constraint is
    dissolved: section 2 now stores its DEADLINE and the label is rendered at
    SERVE time by `search_suggestions_cache.render`, from the serving clock. The
    full enumeration of what else in this payload can age, and why 300 s bounds
    it, is in that module's docstring.

    There is no in-process L1 dict here and one is not added: the payload is
    principal-free and one shared Redis slot already serves the fleet.
    """
    from app.utils import search_suggestions_cache as ssc

    body, state = ssc.read()
    if state == "live" and body is not None:
        return body
    if state == "stale_ok" and body is not None:
        # Exactly one rebuild behind the mirror per process; the shared slot the
        # rebuild publishes is what keeps the other processes from re-doing it
        # once it lands.
        if _serve_stale_and_refresh(
            "search_suggestions", _rebuild_search_suggestions
        ):
            return body
        # No running loop to refresh behind us — fall through and build, rather
        # than serve stale with nothing coming to replace it.

    response = await _build_search_suggestions(db)
    return _publish_search_suggestions(response)


def _publish_search_suggestions(response: dict) -> dict:
    """Stamp a fresh build, publish it, and return what a reader gets.

    🔴 WHAT IS STORED AND WHAT IS SERVED DIFFER BY EXACTLY THE RENDER, AND THAT
    IS THE POINT. The stored artifact keeps `countdown_from` on its
    time-relative items so a later reader can re-derive the minute count; the
    served body has it stripped and its labels rendered from this instant. On a
    fresh build the render is a no-op on the text — same clock, same function —
    which `test_render_is_a_no_op_on_a_payload_built_this_instant` pins.

    `jsonable_encoder` before storing is LAT-P121's rule: the tier's codec is
    `json.dumps(payload, default=str)`, so running FastAPI's own encoder here
    makes what is stored, what is served now and what is served an hour from now
    one dict rather than three shapes.
    """
    from fastapi.encoders import jsonable_encoder

    from app.utils import search_suggestions_cache as ssc

    enveloped = jsonable_encoder(ssc.stamp(response))
    ssc.write(enveloped)
    return ssc.with_availability(ssc.render(enveloped), ssc.AVAILABILITY_LIVE)


async def _rebuild_search_suggestions() -> None:
    """Rebuild the chips behind a stale serve.

    Opens its OWN session: the request's `AsyncSession` is not ours to hold past
    the response (`_serve_stale_and_refresh`'s contract, and the reason that
    helper takes a zero-arg coroutine function rather than a coroutine).
    """
    from app.services.database import async_session_maker

    async with async_session_maker() as session:
        _publish_search_suggestions(await _build_search_suggestions(session))


def _log_dead_suggestion_section(number: int, name: str) -> None:
    """A chip source failed. Say so — #2286's class, and its whole cost.

    🔴 THE DEFECT THIS EXISTS FOR IS NOT THE TYPO, IT IS THE SILENCE. Two of the
    five sections named a model attribute that does not exist, and because each
    section wrapped its statement BUILD as well as its execution in
    `except Exception: pass`, the `AttributeError` fired before any round trip and
    nothing anywhere recorded it. Both sections were dead for as long as the code
    existed and the route went on returning 200 with a short list; the defect was
    eventually found by someone measuring the endpoint for an unrelated reason, not
    by anything in the system noticing.

    Still non-critical, and deliberately: one broken chip source must not take the
    search box down, and the caller's `try` per section is what guarantees that.
    But non-critical is not the same as invisible. `exc_info=True` because the
    class that hid here is an exception whose TYPE is the whole finding —
    `AttributeError` says "this section can never have worked", where an
    `OperationalError` says "the database is having a bad minute", and a bare
    counter cannot tell an operator which one they have.
    """
    logger.warning(
        "search_suggestions: section %d (%s) failed and contributed nothing",
        number,
        name,
        exc_info=True,
    )


async def _build_search_suggestions(db: AsyncSession) -> dict:
    """Build the chips from scratch. Everything below is the pre-LAT-P139 route
    body, moved unchanged except for section 2's label and the removed cache
    head and tail, which are now the caller's job.

    Sources: live close games, live upsets, starting soon, futures movers,
    recent upsets, popular championship markets — two of which have never run
    (#2286, and `TestSectionsThatHaveNeverRun` pins both).
    """
    from app.utils.highlights import tier_12_sport_keys
    from app.utils import search_suggestions_cache as ssc

    now = datetime.now(timezone.utc)
    suggestions: list[dict] = []
    seen_queries: set[str] = set()
    section_used: dict[int, int] = {n: 0 for n in _SUGGESTION_SECTION_BUDGETS}

    def _add(query: str, label: str, type_: str, *, section: int, **kwargs):
        key = query.lower().strip()
        if key in seen_queries:
            return
        seen_queries.add(key)
        item = {"query": query, "label": label, "type": type_}
        item.update(kwargs)
        suggestions.append(item)
        # 🔴 #3685: counted on the ADD, not on the candidate. A row the dedup
        # above threw away cost the section nothing, so it must not spend a
        # budget slot — otherwise two live games with the same shorter team name
        # silently shrink the section to two chips.
        if section in section_used:
            section_used[section] += 1

    def _shorter_team(home: str, away: str) -> str:
        return home if len(home) <= len(away) else away

    def _window_full() -> bool:
        """True once no section can change the response."""
        return len(suggestions) >= _MAX_SUGGESTIONS

    def _section_full(section: int) -> bool:
        """True once THIS section can no longer change the response.

        🔴 THIS PREDICATE AND THE ``break`` INSIDE THE SECTION'S LOOP MUST BE
        THE SAME TEST, and that identity is what makes the skips below
        answer-identical rather than answer-similar. Each section's only effect
        on the response is an ``_add`` call inside a ``for`` whose FIRST
        statement is this same call with this same section number; when it
        already holds on entry, the loop breaks on its first iteration and the
        section's rows are read, discarded, and paid for. Pinned in both
        directions by ``test_route_search_suggestions_cold_p124.py``.

        LAT-P124 wrote that identity as two expressions that happened to compare
        the same number. #3685 makes it one call, because there are now three
        ways for a section to be finished — the shared window, its own budget,
        and the backfill reserve — and a skip that consulted one while its loop
        consulted another would delete suggestions silently.

        🔴 THE RESERVE MAKES THE LAT-P124 SKIP FIRE AGAIN, AND EARLIER THAN IT
        USED TO. A budgeted section is entered with its own counter at zero, so
        the budget clause cannot fire on entry — but the reserve clause can, and
        does: sections 1 and 2 at full budget put five chips on the row, which is
        the whole timely allowance, so sections 3 and 4 are skipped outright on a
        busy evening and the 588 ms movers statement is never issued. That is the
        same cost ship LAT-P124 bought, restored by the repair that was supposed
        to spend it.
        """
        budget = _SUGGESTION_SECTION_BUDGETS.get(section)
        if budget is None:
            # Section 5: the backfill. Bounded only by the window it is here to
            # fill — the reserve exists FOR it and must not be applied TO it.
            return _window_full()
        if section_used[section] >= budget:
            return True
        if len(suggestions) >= _MAX_SUGGESTIONS - _SUGGESTION_BACKFILL_RESERVE:
            return True
        return _window_full()

    # Helper: tier 1-2 sport keys, tour-prefixed tennis spellings included —
    # `tier_12_sport_keys` exists because the obvious comprehension over
    # LEAGUE_TIERS drops every Grand Slam match (#2552's defect in set form).
    tier_12_keys = tier_12_sport_keys()

    # --- 1. Live close games (home prob 35-65%) ---
    try:
        # #2263 / CERT-439: the zero-state of the search box. Eight chips total
        # across four sources, so a game arriving twice costs one of the eight.
        # The predicate goes on all three event sources here rather than only on
        # the one whose shape can currently return a twin, because "this query
        # cannot reach a tagged row anyway" is a local argument about today's
        # twins — bare, score-less, source-less — and the tag is not a statement
        # about a row's shape. It says this row is not a game to print.
        # 🔴 #3685: THE TIER GATE SECTION 2 HAS ALWAYS HAD AND THIS SECTION
        # NEVER DID. Without it the row was fed by whatever fifty live rows the
        # planner returned first, in no order at all: on 2026-09-06 that was four
        # AAA baseball games and AFC Whyteleafe vs Crowborough Athletic (English
        # ninth tier) while the US Open was on. Nothing a person opening Search
        # is plausibly looking for, and it ran FIRST, so it filled the window
        # before any better section was consulted.
        #
        # Same predicate as section 2, from the same helper, so the two cannot
        # drift — and the helper is why this can be shipped at all: built as a
        # bare comprehension it would have excluded live US Open matches, which
        # on this Saturday is the one thing the row must never do (the marquee
        # rule: a Slam match always exists, so if it is missing that is our bug).
        # 🔴 #3728: THE ONE EVENT PATH THAT SKIPPED `served_event_status`. Every
        # other public serializer of `event.status` — six in this file, two in
        # `league_futures.py` — rewrites a row that claims `live` while its own
        # `commence_time` is still in the future back to `scheduled`. This
        # section read the raw column, so on 2026-09-06 `/api/events/14969919`
        # printed `scheduled` and the first chip of `/search` said **"Live"**,
        # in the same minute, off the same row.
        #
        # The clock floor is in the STATEMENT for the reason the tier gate above
        # is: `.limit(50)` has no ordering, so a row filtered after the read has
        # already spent one of the fifty. It is not the rule, though — the rule
        # is `served_event_status`, applied per row below. A SQL predicate
        # cannot call it (`lifecycle.py` is stdlib-only on purpose, so every
        # classifier and the Flow Sentinel can share it), and a predicate lifted
        # into SQL loses the function's fallbacks. This one happens to agree on
        # the NULL case — `NULL <= now` is NULL, so a start-less row is dropped
        # exactly as `live_start_satisfied` drops it — but "happens to agree" is
        # why the function still runs on every row that survives.
        live_events_q = (
            select(Event)
            .join(Sport)
            .where(
                Event.status == "live",
                Event.commence_time <= now,
                Sport.key.in_(tier_12_keys),
                not_a_proven_duplicate(),
            )
            .options(selectinload(Event.sport))
            .limit(50)
        )
        live_result = await db.execute(live_events_q)
        live_events = live_result.scalars().all()

        if live_events:
            # 🔴 #2286. THE ODDS SUBQUERY IS GONE, AND REMOVING IT IS THE FIX —
            # NOT REPAIRING IT.
            #
            # #2286 named one defect here, `OddsSnapshot.home_probability` for
            # `home_win_probability`, and scoped the repair as "rename it and
            # re-measure, because it adds a round trip". Measured on production
            # 2026-09-06 before writing any of this, the rename would have shipped
            # something worse than the typo:
            #
            #   * the subquery also filtered `bookmaker == "aggregate"`, and
            #     **nothing writes that bookmaker.** 18 real books wrote snapshots
            #     in the last two hours (bovada, betonlineag, lowvig, betmgm,
            #     fanduel, ...) and `aggregate` is not among them; a second,
            #     independent check — every `bookmaker=` write site in `app/` —
            #     agrees: every writer emits a real book key, `polymarket`,
            #     `kalshi` or `datagolf_model`. Nobody has ever written this one.
            #   * so with the name corrected the query is still `Actual Rows: 0`.
            #     `EXPLAIN (ANALYZE, BUFFERS)` on production: **799.8 ms and 46,012
            #     shared buffer hits to return nothing**, on every uncached build.
            #
            # Fixing only what the issue named would therefore have bought an 800 ms
            # query for the same zero chips. The blend is what this section actually
            # wants and it is ALREADY LOADED — `compute_aggregate_probability` reads
            # `win_probability_sources` off the `Event` rows `live_events_q` just
            # fetched, so section 1 now costs ZERO additional round trips where it
            # used to cost one. Coverage went the same way: 55 of 69 live events
            # carry a blend, against 0 of 69 carrying an `aggregate` snapshot.
            #
            # It is also the app-wide ruling rather than a local choice — *the blend
            # is the product; one number per question* — and it is the same number
            # the event page's hero shows, so a chip can no longer disagree with the
            # page it links to.
            from app.utils.aggregation import compute_aggregate_probability
            from app.utils.highlights import (
                underdog_leads,
                upset_is_no_longer_in_doubt,
            )

            for ev in live_events:
                if _section_full(1):
                    break
                # 🔴 #3728, and this is the rule rather than the floor above.
                # `served_event_status` is what every other event path serves,
                # so a row it does not call `live` has no business on a chip
                # that says "Live —". It runs even though the statement already
                # filtered, because the statement is an optimisation of the
                # budget and this is the invariant; if they ever disagree, the
                # function wins and the chip is dropped.
                if served_event_status(ev.status, ev.commence_time, now) != "live":
                    continue
                hp = compute_aggregate_probability(ev, ev.status)
                if hp is None:
                    continue

                # 🔴 #3684. `Live — tight game vs León`, ON A CHIP WHOSE QUERY IS
                # ALSO `León`. Found by the post-deploy LOOK on this very repair
                # (2026-09-06 20:50Z), five of the eight chips deep: `AFC
                # Whyteleafe vs AFC Whyteleafe`, `Durham Bulls vs Durham Bulls`,
                # `Round Rock Express vs Round Rock Express`, `El Paso Chihuahuas
                # vs El Paso Chihuahuas`.
                #
                # The two lines picked a side by DIFFERENT rules and nothing made
                # them agree: `opponent` took the underdog by probability, `short`
                # took the shorter name by length. Whenever those landed on the
                # same team the chip said a team was playing itself. Pumas (5) vs
                # León (4) with `hp >= 0.5` is the minimal case — both expressions
                # return the away team.
                #
                # It is not a data bug and it is not new code: `events` holds
                # `home='Pumas', away='León'` correctly, and these two lines are
                # untouched since the section was written. They had simply never
                # RUN — this is the section #2286 resurrected, and the first thing
                # a LOOK at a section that never ran finds is what it renders.
                #
                # The opponent is now DERIVED from the query rather than chosen
                # beside it, so the two cannot disagree by construction.
                short = _shorter_team(ev.home_team_name, ev.away_team_name)
                opponent = (
                    ev.away_team_name
                    if short == ev.home_team_name
                    else ev.home_team_name
                )

                # Close game: 35-65%
                if 0.35 <= hp <= 0.65:
                    _add(
                        short,
                        f"Live — tight game vs {opponent}",
                        "event",
                        section=1,
                        event_id=ev.id,
                    )
                # Upset check: opening favorite flipped
                elif ev.opening_home_probability is not None:
                    opened_home_fav = ev.opening_home_probability > 0.55
                    now_away_fav = hp < 0.45
                    opened_away_fav = ev.opening_home_probability < 0.45
                    now_home_fav = hp > 0.55
                    if (opened_home_fav and now_away_fav) or (opened_away_fav and now_home_fav):
                        underdog = ev.away_team_name if opened_home_fav else ev.home_team_name
                        # 🔴 #5051 — #4580's rule, on the second copy of the
                        # sentence it never reached. "Upset brewing" names the
                        # SCOREBOARD; the flip above is price alone, so it put
                        # the chip on a 0-0 game whose line had drifted. The
                        # scoreboard now has to say the price's underdog is
                        # AHEAD, through the same `underdog_leads` the capsule
                        # and footer badge call. No score (`None`), level, or a
                        # leader other than `underdog` ⇒ no chip: this section
                        # has no earned sentence to fall back to.
                        opening_home = float(ev.opening_home_probability)
                        opening_away = (
                            float(ev.opening_away_probability)
                            if ev.opening_away_probability is not None
                            else None
                        )
                        if (
                            underdog_leads(
                                opening_home,
                                ev.home_score,
                                ev.away_score,
                                opening_away,
                            )
                            is not True
                        ):
                            continue
                        leader = (
                            ev.home_team_name
                            if ev.home_score > ev.away_score
                            else ev.away_team_name
                        )
                        if leader != underdog:
                            continue
                        # #5047's tense, same as the capsule: once the market
                        # has no doubt left it is not "brewing".
                        # 🔴 #10570: the chip also carries the score's OWN
                        # writer and observation stamp, verbatim, because the
                        # lead it names goes stale on that clock and not on the
                        # cache's. Nothing is judged here — `ssc.render` asks
                        # #10561's five-minute rule at every serve (this cold
                        # build included, via `_publish_search_suggestions`) and
                        # strips the evidence on the way out; a row with no
                        # stamp stores `None` and is refused there.
                        _add(
                            underdog,
                            "Upset underway"
                            if upset_is_no_longer_in_doubt(opening_home, float(hp))
                            is True
                            else "Upset brewing",
                            "event",
                            section=1,
                            event_id=ev.id,
                            **{
                                ssc.SCORE_CLAIM_FIELD: ssc.score_claim(
                                    getattr(ev, "score_source", None),
                                    getattr(ev, "score_observed_at", None),
                                )
                            },
                        )
    except Exception:
        # 🔴 #2286's CLASS, AND THE REASON IT HID FOR AS LONG AS THE CODE EXISTED.
        # `except Exception: pass` around a block that BUILDS a statement as well as
        # running it turns a typo into a permanently missing feature with no log
        # line — the `AttributeError` fired before any round trip and nothing ever
        # said so. The section stays non-critical (a broken chip source must not
        # take the search box down), but it is no longer SILENT. Same treatment on
        # every section below.
        _log_dead_suggestion_section(1, "live close games")

    # --- 2. Starting soon (tier 1-2, within 3 hours) ---
    try:
        # 🔴 #3718: `Sport.key` IS IN THE SELECT, NOT REACHED THROUGH `ev.sport`.
        # The countdown's verb is chosen from the sport, and the obvious
        # `ev.sport.key` is a lazy load on a query that selects Event columns
        # only — `MissingGreenlet` under async, raised inside this section's
        # `try`, which logs and drops the section. The chips would not have said
        # "Kicks off"; they would have vanished.
        soon_q = (
            select(Event, Sport.key)
            .join(Sport)
            .where(
                # 🔴 #3728's OTHER HALF. Section 1 now refuses a premature-live
                # row; without this the game would fall out of the row
                # altogether, because this section asked for the RAW `scheduled`
                # too. What it asks for now is "`served_event_status` reads
                # `scheduled`", spelled out: either the row says so itself, or
                # it claims `live` and its start is STILL IN THE FUTURE, which
                # is the one case that function rewrites.
                #
                # `> now`, not the window's own `>= now` lower bound, because
                # they differ at exactly one instant and the difference is the
                # whole rule: a `live` row commencing exactly `now` HAS started
                # and `served_event_status` leaves it `live` — section 1's floor
                # is `<= now`, so that row is section 1's and this section must
                # not also claim it.
                #
                # The game keeps its chip and the chip tells the truth:
                # "Tips off in 40 min" instead of "Live — tight game".
                or_(
                    Event.status == "scheduled",
                    and_(Event.status == "live", Event.commence_time > now),
                ),
                Event.commence_time.between(now, now + timedelta(hours=3)),
                Sport.key.in_(tier_12_keys),
                # #2263 / CERT-439. THE ONE OF THESE THREE A TWIN REACHES TODAY:
                # a pure schedule predicate, and a bare twin is a schedule row.
                #
                # It does not show up as two chips — `_add` dedups on the query
                # text and both rows yield the same shorter team name — which is
                # what makes this the nastier shape of the two. The rows are
                # ordered `commence_time ASC` and the twin is a MINUTE EARLIER,
                # so the twin arrives first, claims the name, and the chip
                # carries ITS `event_id`. One suggestion, pointing at the copy
                # with no odds and no sources: a search suggestion that opens a
                # blank event page.
                not_a_proven_duplicate(),
            )
            .order_by(Event.commence_time.asc())
            .limit(10)
        )
        # LAT-P124: skipped when the window is already full — see `_section_full`.
        # Section 1 is deliberately NOT guarded: it runs against an empty
        # `suggestions`, so a guard there is a branch that can never be taken.
        soon_rows = []
        if not _section_full(2):
            soon_result = await db.execute(soon_q)
            # Two-column select, so `.all()` yields (Event, sport_key) tuples —
            # `.scalars()` here would silently keep only the Event and put the
            # verb back on the default.
            soon_rows = soon_result.all()
        for ev, ev_sport_key in soon_rows:
            if _section_full(2):
                break
            # 🔴 LAT-P139: THE ONLY CLOCK-RELATIVE TEXT THIS ROUTE PRODUCES, AND
            # IT NO LONGER STOPS THE PAYLOAD BEING CACHED PAST A MINUTE.
            #
            # The four lines that used to be here rendered "Tips off in N min" /
            # "Starts in Nh" inline, which is why LAT-P124 could not widen the
            # TTL: a stored copy of this label goes wrong as soon as the clock
            # moves. The same text now comes from `ssc.countdown_label`, and the
            # DEADLINE travels with the suggestion so the label can be rendered
            # again from the serving clock. Same function on both sides, so a
            # build and a mirror of that build cannot print different strings.
            #
            # `countdown_label` returns None for a game that has already
            # started. It cannot here — the query is `BETWEEN now AND now + 3h`
            # and `now` is the same object — and the item is skipped rather than
            # labelled anyway, so the build agrees with the renderer on the
            # boundary instead of relying on that argument.
            time_label = ssc.countdown_label(ev.commence_time, now, ev_sport_key)
            if time_label is None:
                continue
            short = _shorter_team(ev.home_team_name, ev.away_team_name)
            _add(
                short,
                time_label,
                "event",
                section=2,
                event_id=ev.id,
                **{
                    ssc.COUNTDOWN_FIELD: ev.commence_time,
                    # The sport travels with the deadline: both are inputs to
                    # the one string `render` rebuilds from the serving clock.
                    ssc.COUNTDOWN_SPORT_FIELD: ev_sport_key,
                },
            )
    except Exception:
        _log_dead_suggestion_section(2, "starting soon")

    # --- 3. Futures big movers (|probability_change_24h| > 0.02) ---
    try:
        movers_q = _build_suggestion_movers_query(pooled=_SUGGESTION_MOVERS_POOLED)
        # 🔴 LAT-P124/#2285 MEASURED THIS AT 99.5% OF THE REQUEST; LAT-P151 TOOK
        # IT OUT. The statement, both arms of it, its two production plans and
        # the superset argument are `_build_suggestion_movers_query` above.
        #
        # What is worth keeping HERE is the other half of LAT-P124's finding,
        # because it belongs to the loop rather than to the query: on the read
        # that motivated the skip, all eight slots were already filled by
        # section 2, so the whole statement bought nothing at all. Skipping it
        # when the window is full is not an approximation — the loop below
        # breaks on its first iteration in exactly that case, so the rows were
        # being read and then discarded.
        #
        # The skip and the cheaper statement are not alternatives. The skip
        # covers the reads where sections 1-2 fill the window; the pooled bound
        # covers the reads where they do not, which is the case the person who
        # waited nine seconds was in.
        movers_rows = []
        if not _section_full(3):
            movers_result = await db.execute(movers_q)
            movers_rows = movers_result.scalars().all()
        # 🔴 #3675: THE CHIP IS NO LONGER `outcome.name`. Everything the loop used
        # to do inline is `_mover_chips` now — the display rule, the entity, and
        # the one-chip-per-market cap `_add` structurally cannot enforce (it
        # dedups on the query STRING, and three handicap lines off one market are
        # three different strings). Extracted rather than inlined so the guard
        # test can drive it with the eight rows production actually served.
        for chip in _mover_chips(movers_rows):
            if _section_full(3):
                break
            _add(
                chip["query"],
                chip["label"],
                "futures",
                section=3,
                market_id=chip["market_id"],
            )
    except Exception:
        _log_dead_suggestion_section(3, "futures movers")

    # --- 4. Recent upsets (completed last 24h, opening underdog won) ---
    try:
        # 🔴 #3685, the same gate as section 1 and for the same reason: this is
        # the other unfiltered EVENT source feeding the same eight-slot row, and
        # an upset in AAA baseball is exactly as uninteresting as a live AAA
        # game. Filtering one and not the other would fix the row for as long as
        # it took the next minor-league blowout to finish.
        upsets_q = (
            select(Event)
            .join(Sport)
            .where(
                Event.status.in_(["completed", "closed"]),
                Event.commence_time >= now - timedelta(hours=24),
                Event.opening_home_probability.isnot(None),
                Event.home_score.isnot(None),
                Event.away_score.isnot(None),
                Sport.key.in_(tier_12_keys),
                not_a_proven_duplicate(),  # #2263 / CERT-439, as above
            )
            .options(selectinload(Event.sport))
            .order_by(Event.commence_time.desc())
            .limit(20)
        )
        # LAT-P124: skipped when the window is already full — see `_section_full`.
        upsets_rows = []
        if not _section_full(4):
            upsets_result = await db.execute(upsets_q)
            upsets_rows = upsets_result.scalars().all()
        for ev in upsets_rows:
            if _section_full(4):
                break
            home_won = ev.home_score > ev.away_score
            if home_won and ev.opening_home_probability < 0.40:
                # Home was underdog and won
                loser = ev.away_team_name
                _add(
                    ev.home_team_name,
                    f"Pulled the upset vs {loser}",
                    "event",
                    section=4,
                    event_id=ev.id,
                )
            elif not home_won and ev.opening_home_probability > 0.60:
                # Away was underdog and won
                loser = ev.home_team_name
                _add(
                    ev.away_team_name,
                    f"Pulled the upset vs {loser}",
                    "event",
                    section=4,
                    event_id=ev.id,
                )
    except Exception:
        _log_dead_suggestion_section(4, "recent upsets")

    # --- 5. Popular championship markets (tier 1, open) ---
    #
    # 🔴 #2286, AND "POPULAR" IS NOW A NUMBER THE DATABASE HAS. This section had
    # never produced a suggestion: it ordered by `FuturesMarket.outcome_count`,
    # which exists nowhere in `app/`, so the `.order_by(...)` raised
    # `AttributeError` while the statement was still being BUILT and the bare
    # `except Exception: pass` above swallowed it. Every request took that path for
    # as long as the code existed.
    #
    # ⚠️ THE DEAD NAME'S LITERAL INTENT IS REJECTED RATHER THAN IMPLEMENTED.
    # `outcome_count` would be a correlated COUNT of `FuturesOutcome`, i.e. "most
    # runners" — and most runners is not most popular. A 30-runner novelty market
    # would outrank the Super Bowl, and the section's own label says
    # "Championship odds".
    #
    # `volume_24h` is what popular means here, with lifetime `volume` as the
    # tiebreak so a market that is big but quiet today still ranks above one nobody
    # has ever traded. Both columns exist and both are populated: of 3,126 tier-1
    # open markets on production (2026-09-06), 1,024 carry a positive `volume_24h`
    # and 1,989 a positive `volume`. The top of that ordering, read before choosing
    # it, is the list this section exists to print:
    #
    #     Presidential Election Winner 2028          1,946,240
    #     US Open Men's Singles Winner               1,615,228
    #     College Football National Championship       909,571
    #     2027 Pro Football Champion                   474,393
    #     US Open Women's Singles Winner               448,894
    #
    # `NULLS LAST` on both, so the ~1,100 markets with no volume at all sort to the
    # bottom instead of winning on a NULL.
    try:
        champ_q = (
            select(FuturesMarket)
            .where(
                FuturesMarket.status == "open",
                FuturesMarket.market_tier == 1,
            )
            .order_by(
                FuturesMarket.volume_24h.desc().nulls_last(),
                FuturesMarket.volume.desc().nulls_last(),
            )
            # 🔴 #3685: was `.limit(5)`, which is fewer rows than the window it
            # may now have to fill on its own. This section is the uncapped
            # backfill (see `_SUGGESTION_SECTION_BUDGETS`), so its scan has to be
            # able to reach `_MAX_SUGGESTIONS` or the cap would be the limit
            # clause rather than the policy.
            .limit(_MAX_SUGGESTIONS)
        )
        champ_rows = []
        if not _section_full(5):
            champ_result = await db.execute(champ_q)
            champ_rows = champ_result.scalars().all()
        for market in champ_rows:
            if _section_full(5):
                break
            # Extract a short query from the market name
            name = market.name
            # Try to get just the league championship part
            _add(
                name,
                _popular_market_label(market),
                "futures",
                section=5,
                market_id=market.id,
            )
    except Exception:
        _log_dead_suggestion_section(5, "popular championship markets")

    # LAT-P139: the write that used to be here is the caller's job now
    # (`_publish_search_suggestions`), so that a build reached through the
    # stale-refresh path publishes through exactly the same writer as one
    # reached through a request. Two writers for one tier is LAT-P001's defect.
    #
    # 🔴 THE `[:_MAX_SUGGESTIONS]` SLICE IS GONE, AND A SURVIVING MUTANT IS WHY.
    # `_section_full` already bounds every section — each loop tests it before
    # each row and `_add` appends at most once per row — so the slice was a
    # SECOND authority on the same number. The battery proved it was worse than
    # redundant: M6 (`_window_full` goes strict, `>` for `>=`) SURVIVED, because
    # the ninth chip it lets through was silently truncated here and no
    # assertion could see the predicate had stopped working. Two bounds is two
    # chances to diverge and one of them hiding the other; this file's whole
    # doctrine is one authority per number. The overrun case is now pinned by a
    # test instead of absorbed by a slice.
    return {"suggestions": suggestions}


#: Every module-level name that moved here. Tests and three tasks knew them on
#: ``app.routes.events``; they are set there again so those imports keep working.
OLD_NAMES_ON_EVENTS = (
    "search_events",
    "_read_search_last_good_answer",
    "_write_search_last_good_answer",
    "_publish_last_good_fallback_answer",
    "_publish_shed_search_answer",
    "_search_hit_live_event_ids",
    "_run_live_search_refresh",
    "_refresh_live_search_results",
    "_HUB_QUERY_SYNONYMS",
    "_match_hub_suggestions",
    "_TYPEAHEAD_MAX_QUERY_CHARS",
    "_TEAM_POOL_SIZE",
    "_TEAM_POOL_FETCH_LIMIT",
    "_POOL_PROMINENT_SPORT_KEYS",
    "_suppress_trending_write",
    "_typeahead_cache_receipt",
    "_TA_CACHE_WRITTEN",
    "_TA_CACHE_RETAINED",
    "_TA_CACHE_SUPERSEDED",
    "_typeahead_cached_body_is_complete",
    "_typeahead_publish_thinner",
    "_record_trending",
    "_typeahead_shed_stages",
    "typeahead_search",
    "_TRENDING_REFRESH_LOCKS",
    "_get_trending_refresh_lock",
    "get_trending_searches",
    "_SEARCH_COMPLETIONS_STAGE_BUDGET_MS",
    "_SEARCH_COMPLETIONS_MIN_STAGE_TIMEOUT_MS",
    "_run_completion_stage",
    "get_search_completions",
    "_MAX_SUGGESTIONS",
    "_SUGGESTION_MOVERS_LIMIT",
    "_SUGGESTION_SECTION_BUDGETS",
    "_SUGGESTION_BACKFILL_RESERVE",
    "_SUGGESTION_SIDE_LABELS",
    "_SUGGESTION_PROP_MARKERS",
    "_SUGGESTION_MAP_LINE_RE",
    "_SUGGESTION_LINE_NUMBER_RE",
    "_SUGGESTION_ENTITY_MAX_LEN",
    "_SUGGESTION_NUMERIC_TOKEN_RE",
    "_suggestion_is_prop_text",
    "_suggestion_entity_name",
    "_popular_market_label",
    "_mover_chips",
    "_SUGGESTION_MOVERS_POOL",
    "_SUGGESTION_MOVERS_STATUSES",
    "_SUGGESTION_MOVERS_POOLED",
    "_SUGGESTION_MOVERS_EXCLUDED_SHAPES",
    "_suggestion_movers_market_outerjoins",
    "_suggestion_movers_market_conditions",
    "_build_suggestion_movers_query",
    "search_suggestions",
    "_publish_search_suggestions",
    "_rebuild_search_suggestions",
    "_log_dead_suggestion_section",
    "_build_search_suggestions",
)

for _name in OLD_NAMES_ON_EVENTS:
    setattr(_events_module, _name, globals()[_name])
del _name
