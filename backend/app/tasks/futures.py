"""
Futures/outrights polling task (The Odds API).
"""

import asyncio
import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import func

from app.services.odds_api import OddsAPIService
from app.tasks.base import get_task_session, run_async
from app.utils.market_settlement import settled_values
from app.utils.price_change_stamp import price_changed_at_value  # #2024
from app.utils.futures_rank import rerank_market_field_stmt  # #6598

logger = logging.getLogger(__name__)
_monotonic = time.monotonic
_RECATEGORIZE_PASS_BUDGET_S = 240  # under 300 s soft_time_limit (#14183)
_RECATEGORIZE_CURSOR_KEY = "recategorize_other:cursor:v1"
_RECATEGORIZE_OPEN_CURSOR_KEY = "recategorize_other:open_cursor:v1"
_RESOLVED_FLOOR_DIVISOR = 4


def _resolved_floor(limit: int) -> int:
    """Rows of each recategorize pass reserved for resolved backlog (#14183)."""
    if limit <= 1:
        return 0
    return max(1, limit // _RESOLVED_FLOOR_DIVISOR)


def _infer_base_sport(sport_key: str) -> str:
    """Infer the base sport key from a futures sport key.

    Examples:
        basketball_nba_championship_winner -> basketball_nba
        americanfootball_nfl_super_bowl_winner -> americanfootball_nfl
        baseball_mlb_world_series_winner -> baseball_mlb
        icehockey_nhl_championship_winner -> icehockey_nhl
        soccer_epl_winner -> soccer_epl
    """
    # Common futures suffixes to strip (order matters - longer/compound first)
    suffixes = [
        # Compound suffixes (must come first)
        "_championship_winner",
        "_super_bowl_winner",
        "_world_series_winner",
        "_stanley_cup_winner",
        "_division_winner",
        "_conference_winner",
        # Simple suffixes
        "_championship",
        "_winner",
        "_mvp",
    ]

    result = sport_key

    # Keep stripping suffixes until no more match
    changed = True
    while changed:
        changed = False
        for suffix in suffixes:
            if result.endswith(suffix):
                result = result[:-len(suffix)]
                changed = True
                break  # Restart from beginning after each strip

    return result


def _infer_category(sport_key: str) -> str:
    """Infer the market category from the sport key."""
    key_lower = sport_key.lower()

    if "championship" in key_lower or "winner" in key_lower:
        return "championship"
    elif "mvp" in key_lower:
        return "mvp"
    elif "division" in key_lower:
        return "division"
    elif "conference" in key_lower:
        return "conference"
    else:
        return "other"


def _aggregate_futures_outcomes(markets_data) -> dict:
    """Aggregate outcome odds across multiple bookmakers.

    Normalizes each bookmaker's implied probabilities to remove the vig
    (overround) before averaging across bookmakers. Without normalization,
    implied probabilities from American odds sum to >100% (often 130-150%
    for markets with many outcomes), inflating every outcome's probability.

    Returns a dict mapping outcome names to aggregated data:
    {
        "Lakers": {
            "probability": 0.11,  # Average of vig-removed probs across books
            "bookmakers": {
                "draftkings": {"probability": 0.14, "american_odds": 600},
                "fanduel": {"probability": 0.16, "american_odds": 525},
            }
        }
    }
    """
    from collections import defaultdict

    from app.utils.odds_math import devig_consensus

    # First pass: group outcomes by bookmaker to calculate per-bookmaker totals
    bookmaker_outcomes = defaultdict(list)  # bookmaker -> [(name, probability, american_odds)]

    for market in markets_data:
        bookmaker = market.bookmaker
        for outcome in market.outcomes:
            bookmaker_outcomes[bookmaker].append(
                (outcome.name, outcome.probability, outcome.american_odds)
            )

    # Second pass: de-vig each bookmaker's column on its own outcome set, then
    # average across books. Both steps live in odds_math.devig_consensus — ONE
    # normalization implementation, shared with the historical reconstruction in
    # `_compute_movers` (app/routes/playoffs.py). #1844: a second copy written to
    # serve the historical side re-creates exactly the divergence that fixed.
    book_columns: dict[str, dict[str, float]] = {}
    raw_by_outcome: dict[str, dict[str, dict]] = defaultdict(dict)

    for bookmaker, bm_outcomes in bookmaker_outcomes.items():
        column: dict[str, float] = {}
        for name, raw_prob, american_odds in bm_outcomes:
            column[name] = raw_prob
            raw_by_outcome[name][bookmaker] = {
                # Keep the RAW implied prob for per-bookmaker display. It is
                # vig-inclusive by design; it must never be compared against a
                # consensus (that is the #1844 defect).
                "probability": raw_prob,
                "american_odds": american_odds,
            }
        book_columns[bookmaker] = column

    consensus = devig_consensus(book_columns, method="mean")

    result = {}
    for name, probability in consensus.items():
        result[name] = {
            "probability": probability,
            "bookmakers": raw_by_outcome[name],
        }

    return result


async def _poll_futures_odds():
    """Async implementation of futures polling."""
    from app.tasks.redis_state import check_quota_guard

    # Emergency quota guard: block futures polling when quota is low
    guard_ok, guard_reason = check_quota_guard("poll_futures")
    if not guard_ok:
        logger.warning("poll_futures SKIPPED by quota guard: %s", guard_reason)
        return {"skipped": True, "reason": f"quota_guard:{guard_reason}"}

    from app.models import FuturesMarket, FuturesOutcome, FuturesOddsSnapshot, Sport
    from app.utils.odds_math import american_to_probability, probability_to_american
    from sqlalchemy.dialects.postgresql import insert as pg_insert
    from sqlalchemy import select, cast
    from sqlalchemy.dialects.postgresql import JSONB
    from app.utils.futures_quote_identity import current_quote_identity
    from datetime import timedelta

    service = OddsAPIService()
    stats = {
        "markets_processed": 0,
        "outcomes_updated": 0,
        "snapshots_created": 0,
        "errors": [],
    }

    try:
        # Discover sports with outrights
        outright_sports = await service.get_sports_with_outrights()
        sport_keys = [s["key"] for s in outright_sports]

        async with get_task_session() as session:
            # Get or create sport records for linking
            sport_result = await session.execute(
                select(Sport.id, Sport.key)
            )
            sport_map = {row.key: row.id for row in sport_result.all()}

            # #1541: rows this task withdrew when the provider stopped listing
            # their key, so a relisting of the SAME provider edition can reopen
            # its own row instead of starting a duplicate (odds_api_retirement).
            # A failed read costs only the reopen check, never the poll.
            try:
                retired_by_key = await _load_retired_rolling_keys(session)
            except Exception as e:
                retired_by_key = {}
                stats["errors"].append(f"retired-key read: {e}")

            for sport_key in sport_keys:
                try:
                    # QUOTA OPTIMIZATION: Use primary US books only for futures
                    # (saves half the quota vs us,us2). Most futures data is
                    # the same across US books.
                    pre_used = service.last_requests_used
                    api_response = await service.get_futures_odds(
                        sport_key, regions="us",
                    )
                    markets_data = service._parse_futures(api_response, sport_key)

                    # Record quota from response headers
                    if service.last_requests_remaining is not None:
                        from app.tasks.redis_state import record_odds_api_quota
                        record_odds_api_quota(
                            service.last_requests_remaining,
                            service.last_requests_used or 0,
                            "poll_futures",
                            pre_call_used=pre_used,
                            sport_key=sport_key,
                        )

                    if not markets_data:
                        continue

                    # Get market name from first result
                    market_name = markets_data[0].market_name if markets_data else sport_key

                    # Find or infer the base sport for linking
                    # e.g., "basketball_nba_championship" -> "basketball_nba"
                    base_sport_key = _infer_base_sport(sport_key)
                    sport_id = sport_map.get(base_sport_key)

                    # Compute market tier for relevance ranking
                    from app.utils.market_label_normalization import compute_market_tier
                    from app.utils.futures_categorization import (
                        categorize_by_rules, detect_league,
                        detect_season, compute_canonical_market_key,
                    )
                    inferred_category = _infer_category(sport_key)
                    market_tier = compute_market_tier(market_name, inferred_category)

                    # Detect league and sport category
                    sport_category = categorize_by_rules(market_name, sport_key)
                    league = detect_league(market_name, sport_key)
                    season = detect_season(market_name, league)

                    # Compute canonical key for cross-source matching
                    canonical_key = compute_canonical_market_key(
                        sport_category, league, inferred_category, season,
                    )

                    # Generate category tags
                    from app.utils.futures_categorization import generate_category_tags
                    tags = generate_category_tags(
                        market_name, sport_category, league, inferred_category,
                    )

                    # Identity is captured alongside this batch, never inferred
                    # from the rolling key or applied to pre-existing history.
                    quote_polled_at = datetime.now(timezone.utc)
                    identity_metadata = {"odds_api_current_event": current_quote_identity(
                        markets_data, sport_key, quote_polled_at,
                    )}

                    retired = retired_by_key.get(sport_key)
                    if retired is not None:
                        await _reopen_same_edition(
                            session, sport_key, retired,
                            identity_metadata["odds_api_current_event"],
                            quote_polled_at, stats,
                        )

                    # Upsert the market
                    market_stmt = pg_insert(FuturesMarket).values(
                        source="odds_api",
                        external_id=sport_key,
                        sport_id=sport_id,
                        name=market_name,
                        category=inferred_category,
                        market_tier=market_tier,
                        llm_sport_category=sport_category,
                        llm_league=league,
                        canonical_market_key=canonical_key,
                        category_tags=tags,
                        mutually_exclusive=True,
                        status="open",
                        market_metadata=identity_metadata,
                    ).on_conflict_do_update(
                        index_elements=["source", "external_id"],
                        set_={
                            "name": market_name,
                            "sport_id": sport_id,  # Update sport link on every sync
                            "market_tier": market_tier,
                            "llm_sport_category": sport_category,
                            "llm_league": league,
                            "canonical_market_key": canonical_key,
                            "category_tags": tags,
                            "updated_at": func.now(),
                            "market_metadata": func.coalesce(
                                FuturesMarket.market_metadata, cast({}, JSONB),
                            ).op("||")(cast(identity_metadata, JSONB)),
                        }
                    ).returning(FuturesMarket.id)

                    result = await session.execute(market_stmt)
                    market_id = result.scalar_one()
                    stats["markets_processed"] += 1

                    # Aggregate outcomes across bookmakers
                    outcome_odds = _aggregate_futures_outcomes(markets_data)

                    # Get existing outcomes for this market
                    existing_result = await session.execute(
                        select(FuturesOutcome)
                        .where(FuturesOutcome.market_id == market_id)
                    )
                    existing_outcomes = {o.external_id: o for o in existing_result.scalars().all()}

                    # Compute ranks (1 = highest probability)
                    ranked_outcomes = sorted(
                        outcome_odds.items(),
                        key=lambda x: x[1]["probability"],
                        reverse=True
                    )

                    # Match the anchor clock on every outcome-write path.
                    # PostgreSQL now() is transaction-start time and can predate
                    # this poll, incorrectly excluding a just-inserted quote.
                    now = quote_polled_at
                    yesterday = now - timedelta(hours=24)
                    responded_ids: set[str] = set()

                    for rank, (outcome_name, odds_data) in enumerate(ranked_outcomes, 1):
                        prob = odds_data["probability"]
                        american = probability_to_american(prob)
                        responded_ids.add(outcome_name)

                        # Check if outcome exists
                        existing = existing_outcomes.get(outcome_name)

                        if existing:
                            # Calculate 24h change
                            old_prob = float(existing.current_probability) if existing.current_probability else None
                            prob_change = prob - old_prob if old_prob else None

                            old_rank = existing.rank
                            rank_change = old_rank - rank if old_rank else None

                            # Update existing outcome
                            existing.current_probability = prob
                            existing.current_american_odds = american
                            existing.probability_change_24h = prob_change
                            existing.rank = rank
                            existing.rank_change_24h = rank_change
                            existing.last_updated = now

                            # Set opening odds if not set
                            if existing.opening_probability is None:
                                existing.opening_probability = prob
                                existing.opening_american_odds = american
                                existing.opening_captured_at = now

                            outcome_id = existing.id
                        else:
                            # Create new outcome
                            outcome_stmt = pg_insert(FuturesOutcome).values(
                                market_id=market_id,
                                external_id=outcome_name,
                                name=outcome_name,
                                current_probability=prob,
                                current_american_odds=american,
                                opening_probability=prob,
                                opening_american_odds=american,
                                opening_captured_at=now,
                                last_updated=now,
                                rank=rank,
                                # Explicit, and load-bearing: the column is
                                # `boolean NULL DEFAULT false`, so an INSERT
                                # that omits it stores an affirmative graded
                                # LOSS (CAL-P1004R) on a leg nobody called.
                                # This path is dormant (no odds_api futures
                                # since 2026-03-23) — named so the class is
                                # closed, not because it is writing. #4788.
                                is_winner=None,
                                resolution_source=None,
                            ).on_conflict_do_update(
                                index_elements=["market_id", "external_id"],
                                set_={
                                    "current_probability": prob,
                                    "current_american_odds": american,
                                    "rank": rank,
                                    "last_updated": now,
                                    "price_changed_at": price_changed_at_value(  # #2024
                                        FuturesOutcome.current_probability,
                                        FuturesOutcome.price_changed_at,
                                        prob,
                                    ),
                                }
                            ).returning(FuturesOutcome.id)

                            result = await session.execute(outcome_stmt)
                            outcome_id = result.scalar_one()

                        stats["outcomes_updated"] += 1

                        # Create snapshots for each bookmaker
                        for bookmaker, bm_odds in odds_data["bookmakers"].items():
                            snapshot_stmt = pg_insert(FuturesOddsSnapshot).values(
                                outcome_id=outcome_id,
                                bookmaker=bookmaker,
                                probability=bm_odds["probability"],
                                american_odds=bm_odds["american_odds"],
                                captured_at=now,
                            )
                            await session.execute(snapshot_stmt)
                            stats["snapshots_created"] += 1

                    # Zero out stale outcomes absent from API response.
                    # Only targets outcomes >24h old to avoid false positives
                    # from transient API omissions.
                    for ext_id, existing in existing_outcomes.items():
                        if ext_id in responded_ids:
                            continue
                        if (existing.last_updated
                                and existing.last_updated < yesterday
                                and existing.current_probability
                                and float(existing.current_probability) > 0):
                            # NULL, not 0 (#5869). This block knows exactly one
                            # thing: the outcome was ABSENT from the API
                            # response for over a day. That is "we no longer
                            # have a price", which is NULL. `0` is a different
                            # sentence — it says the outcome is IMPOSSIBLE — and
                            # nothing here established that.
                            #
                            # It is not a distinction only a pedant can see. The
                            # served key is `probability`, and every serializer
                            # in `routes/futures.py` is `is not None`-guarded
                            # (#6081), so a stored 0 ships `0.0` and the client
                            # prints a flat `0%`: `probabilityParts`
                            # (`frontend/lib/probabilityDisplay.ts:136`) needs
                            # `prob > 0` before it will fall back to the truthful
                            # `<1%` marker, so 0 is the one value that renders as
                            # a hard claim. NULL renders `-`. Measured on
                            # production 2026-09-15: 435 legs across 8 open
                            # markets print `0%` beside a real
                            # `current_american_odds` — Athletics at `0%` and
                            # `+331909` on the World Series page.
                            #
                            # NULL is also the shape the column already carries
                            # (340,387 rows) and the one its other writers agree
                            # on: `futures_price_refresh.py` retires a
                            # non-positive price to NULL, and the sibling line
                            # below says the same thing about the movement delta
                            # in the same breath. There is no reader to migrate
                            # — the falsy-zero idiom that dominates this column
                            # (`if o.current_probability`, `or 0`) already
                            # treats 0 and NULL identically; only the
                            # `is not None` serializers can tell them apart, and
                            # telling them apart is the point.
                            existing.current_probability = None
                            existing.last_updated = now
                            # Retire the movement delta in the same breath as
                            # the zeroing (CERT-627). This line refreshes
                            # `last_updated`, which is the stamp the movement
                            # window expires on, so without this the row leaves
                            # here looking FRESH while carrying the delta it had
                            # when it was still live — and `/api/futures/movers`
                            # ranks a market that just vanished from the feed.
                            # A dead outcome has no movement; NULL is what every
                            # reader of this column already treats as "none".
                            existing.probability_change_24h = None
                            stats.setdefault("stale_zeroed", 0)
                            stats["stale_zeroed"] += 1

                    # #6598: the ranks above were derived against
                    # `ranked_outcomes`, which is the legs the API responded
                    # with — and the block immediately above has just nulled the
                    # price of every leg it did NOT respond with, without
                    # renumbering them. Re-derive across the market's whole
                    # field, last. `session.execute` autoflushes the ORM
                    # assignments above first, so the statement sees them
                    # (gotcha #5 — this is the one path in the three that writes
                    # through ORM attributes rather than Core).
                    await session.execute(rerank_market_field_stmt(market_id))

                except Exception as e:
                    stats["errors"].append(f"{sport_key}: {str(e)}")
                    continue

            await session.commit()

        # #1541: after this poll's writes are committed, withdraw the rows whose
        # key the provider no longer lists. Gated on THIS poll's listing having
        # testified (odds_api_retirement.listing_is_usable).
        from app.utils.odds_api_retirement import listing_is_usable
        if listing_is_usable(sport_keys, stats["markets_processed"]):
            await _retire_provider_delisted_boards(frozenset(sport_keys), stats)
        else:
            stats["provider_delisted_pass"] = "skipped_listing_cannot_testify"

    except Exception as e:
        stats["errors"].append(f"Top-level error: {str(e)}")

    finally:
        await service.close()

    return stats


def _metadata_or_empty(column):
    """``market_metadata`` as a mergeable object (#1541).

    ``COALESCE(col, '{}')`` is not enough: the column's JSONB type stores a
    Python ``None`` as JSON ``null`` (not SQL NULL), COALESCE keeps it, and
    ``null || {...}`` is an ARRAY — the stamp would land where no reader looks.
    Measured on real Postgres by this ship's round-trip test.
    """
    from sqlalchemy import case, cast, literal
    from sqlalchemy.dialects.postgresql import JSONB

    return case(
        (column.is_(None), cast(literal("{}"), JSONB)),
        (func.jsonb_typeof(column) == "null", cast(literal("{}"), JSONB)),
        else_=column,
    )


async def _load_retired_rolling_keys(session) -> dict:
    """``rolling_key -> (id, retired external_id, market_metadata)`` (#1541).

    The newest withdrawal per key wins: it is the only one a relisting could
    be the continuation of. Plain values, never live ORM rows (gotcha #6).
    """
    from sqlalchemy import select
    from app.models import FuturesMarket
    from app.utils.odds_api_retirement import RETIREMENT_METADATA_KEY, WITHDRAWN_STATUS

    result = await session.execute(
        select(FuturesMarket.id, FuturesMarket.external_id, FuturesMarket.market_metadata)
        .where(
            FuturesMarket.source == "odds_api",
            FuturesMarket.status == WITHDRAWN_STATUS,
            FuturesMarket.market_metadata.has_key(RETIREMENT_METADATA_KEY),
        )
        .order_by(FuturesMarket.id)
    )
    retired: dict = {}
    for market_id, external_id, metadata in result.all():
        record = (metadata or {}).get(RETIREMENT_METADATA_KEY) or {}
        rolling_key = record.get("rolling_key")
        if isinstance(rolling_key, str) and rolling_key:
            retired[rolling_key] = (market_id, external_id, dict(metadata or {}))
    return retired


async def _reopen_same_edition(session, sport_key, retired, incoming_identity, now, stats):
    """Undo a withdrawal when the provider resumes the SAME edition (#1541).

    Decided by the provider's own event id (``same_edition_reopens``); an
    unknown identity on either side leaves the withdrawn row withdrawn and lets
    the upsert below create the new edition's row. The UPDATE refuses if any
    row already holds the key, so it can never collide with the unique index.
    """
    import json as _json
    from sqlalchemy import cast, exists, literal, update
    from sqlalchemy.dialects.postgresql import JSONB
    from sqlalchemy.orm import aliased
    from app.models import FuturesMarket
    from app.utils.odds_api_retirement import (
        RETIREMENT_METADATA_KEY,
        WITHDRAWN_STATUS,
        same_edition_reopens,
    )

    market_id, retired_external_id, metadata = retired
    if not same_edition_reopens(metadata.get("odds_api_current_event"), incoming_identity):
        return
    record = dict(metadata.get(RETIREMENT_METADATA_KEY) or {})
    record["reopened_at"] = now.isoformat()
    holder = aliased(FuturesMarket)
    result = await session.execute(
        update(FuturesMarket)
        .where(
            FuturesMarket.id == market_id,
            FuturesMarket.status == WITHDRAWN_STATUS,
            FuturesMarket.external_id == retired_external_id,
            ~exists().where(holder.source == "odds_api", holder.external_id == sport_key),
        )
        .values(
            status="open",
            external_id=sport_key,
            market_metadata=_metadata_or_empty(FuturesMarket.market_metadata).op("||")(
                cast(literal(_json.dumps({RETIREMENT_METADATA_KEY: record})), JSONB)
            ),
        )
    )
    if result.rowcount == 1:
        stats.setdefault("provider_delisted_reopened", []).append(market_id)


async def _retire_provider_delisted_boards(listed_keys: frozenset, stats: dict) -> None:
    """Withdraw the open odds_api rows whose key the provider no longer offers
    (#1541; the evidence, and why it proves unavailable rather than finished, is
    argued in ``app/utils/odds_api_retirement.py``). Never writes a leg, never
    writes ``resolved`` or ``settled_at``.

    Per-market commit and per-market try/except (gotcha #42 / #13): one row
    that refuses must not cost its siblings their transition. Also the
    stale-unsettled guard: every open row nothing will close on its own is
    reported in ``stats`` and logged as a warning.
    """
    import json as _json
    from sqlalchemy import cast, literal, select, update
    from sqlalchemy.dialects.postgresql import JSONB
    from app.models import FuturesMarket, FuturesOutcome
    from app.utils.odds_api_retirement import (
        LISTED,
        RETIRE,
        STALE_UNSETTLED_VERDICTS,
        WITHDRAWN_REASON,
        WITHDRAWN_STATUS,
        classify_board,
        retired_external_id,
        retirement_metadata,
    )

    retired: list[int] = []
    flagged: list[dict] = []
    waiting = 0
    try:
        async with get_task_session() as session:
            result = await session.execute(
                select(
                    FuturesMarket.id,
                    FuturesMarket.external_id,
                    FuturesMarket.updated_at,
                    func.max(FuturesOutcome.last_updated),
                    func.bool_or(FuturesOutcome.resolution_source.isnot(None)),
                )
                .outerjoin(FuturesOutcome, FuturesOutcome.market_id == FuturesMarket.id)
                .where(FuturesMarket.source == "odds_api", FuturesMarket.status == "open")
                .group_by(FuturesMarket.id)
            )
            boards = [tuple(row) for row in result.all()]
            # Measured AFTER this poll's writes committed: the poll just wrote
            # fresh legs, so this clock IS the fleet's newest observation (the
            # #8011 reference) — a fleet-wide stall never reaches this line.
            checked_at = datetime.now(timezone.utc)

            for market_id, external_id, touched, newest_leg, graded in boards:
                verdict = classify_board(
                    external_id=external_id,
                    listed_keys=listed_keys,
                    poll_clock=checked_at,
                    newest_leg_at=newest_leg,
                    parent_touched_at=touched,
                    has_graded_leg=bool(graded),
                )
                if verdict in STALE_UNSETTLED_VERDICTS:
                    flagged.append({"id": market_id, "external_id": external_id, "verdict": verdict})
                    continue
                if verdict != RETIRE:
                    if verdict != LISTED:
                        waiting += 1
                    continue
                try:
                    stamp = retirement_metadata(
                        rolling_key=external_id,
                        last_observed_at=newest_leg,
                        checked_at=checked_at,
                    )
                    done = await session.execute(
                        update(FuturesMarket)
                        .where(
                            FuturesMarket.id == market_id,
                            FuturesMarket.status == "open",
                            FuturesMarket.external_id == external_id,
                        )
                        .values(
                            status=WITHDRAWN_STATUS,
                            external_id=retired_external_id(external_id, newest_leg),
                            market_metadata=_metadata_or_empty(
                                FuturesMarket.market_metadata
                            ).op("||")(cast(literal(_json.dumps(stamp)), JSONB)),
                        )
                    )
                    await session.commit()
                    if done.rowcount == 1:
                        retired.append(market_id)
                except Exception as e:
                    await session.rollback()
                    stats["errors"].append(f"provider_delisted {market_id}: {e}")
    except Exception as e:
        stats["errors"].append(f"provider_delisted pass: {e}")

    stats["provider_delisted_retired"] = retired
    stats["provider_delisted_waiting"] = waiting
    stats["stale_unsettled"] = flagged
    if retired:
        logger.info(
            "poll_futures: withdrew %d odds_api rows the provider no longer lists "
            "(status %r, no winner, reason %r): %s",
            len(retired), WITHDRAWN_STATUS, WITHDRAWN_REASON, retired,
        )
    if flagged:
        logger.warning(
            "poll_futures: %d open odds_api rows nothing will close on their own "
            "(stale-unsettled guard, #1541): %s",
            len(flagged), flagged,
        )


# =========================================================================
# Background categorization
# =========================================================================

async def _categorize_futures_impl(limit: int = 100, force_llm: bool = False):
    """
    Categorize uncategorized futures markets in the background.

    Uses rules first (fast, free), then LLM fallback for unmatched markets.
    Runs as a Celery task to avoid Heroku's 30-second request timeout.
    """
    from sqlalchemy import select
    from app.models import FuturesMarket
    from app.utils.futures_categorization import categorize_market, categorize_by_rules
    from app.services import llm

    stats = {
        "processed": 0,
        "categorized": 0,
        "by_category": {},
        "errors": [],
        "sample_results": [],
    }

    try:
        async with get_task_session() as session:
            # Find uncategorized markets
            result = await session.execute(
                select(FuturesMarket)
                .where(
                    FuturesMarket.sport_id.is_(None),
                    FuturesMarket.llm_sport_category.is_(None),
                )
                .limit(limit)
            )
            markets = result.scalars().all()

            if not markets:
                stats["message"] = "No uncategorized markets found"
                return stats

            llm_available = llm.is_available()

            for market in markets:
                try:
                    sport_key = (
                        market.external_id
                        if market.source == "odds_api"
                        else None
                    )
                    if force_llm and llm_available:
                        category = llm.classify_futures_market(market.name)
                    else:
                        category = categorize_market(
                            market.name,
                            sport_key=sport_key,
                            use_llm=llm_available,
                        )

                    if category:
                        market.llm_sport_category = category
                        stats["categorized"] += 1
                        stats["by_category"][category] = (
                            stats["by_category"].get(category, 0) + 1
                        )
                        if len(stats["sample_results"]) < 20:
                            stats["sample_results"].append({
                                "id": market.id,
                                "name": market.name,
                                "category": category,
                            })
                except Exception as e:
                    stats["errors"].append(f"{market.id}: {str(e)}")

                stats["processed"] += 1

            await session.commit()

            # Count remaining
            remaining_result = await session.execute(
                select(func.count(FuturesMarket.id))
                .where(
                    FuturesMarket.sport_id.is_(None),
                    FuturesMarket.llm_sport_category.is_(None),
                )
            )
            stats["remaining"] = remaining_result.scalar_one()

    except Exception as e:
        stats["errors"].append(f"Top-level error: {str(e)}")

    stats["message"] = (
        f"Categorized {stats['categorized']}/{stats['processed']} markets. "
        f"{stats.get('remaining', '?')} remaining."
    )

    logger.info(
        "Futures categorization complete: %d/%d categorized, %d remaining",
        stats["categorized"],
        stats["processed"],
        stats.get("remaining", -1),
    )
    return stats


def _recategorize_cursor_store():
    """Bounded Redis client for recategorize_other's keyset cursor, or None."""
    try:
        from app.tasks.redis_state import get_redis_client

        return get_redis_client()
    except Exception as exc:  # pragma: no cover - redis outage
        logger.warning("recategorize cursor store unavailable (%s); starting at 0", exc)
        return None


def _read_recategorize_cursor(rc, key: str = _RECATEGORIZE_CURSOR_KEY) -> int:
    if rc is None:
        # Fail open to 0 when Redis cursor store is unavailable.
        return 0
    try:
        raw = rc.get(key)
        return int(raw.decode() if isinstance(raw, bytes) else raw)
    except Exception:
        return 0


def _write_recategorize_cursor(
    rc, value: Optional[int], key: str = _RECATEGORIZE_CURSOR_KEY
) -> bool:
    """Persist cursor only AFTER the batch has committed; None wraps to 0."""
    if rc is None:
        # No Redis client available; skip cursor write cleanly.
        return False
    try:
        if value is None:
            rc.delete(key)
        else:
            rc.set(key, str(int(value)))
        return True
    except Exception as exc:  # pragma: no cover - redis outage
        logger.warning("recategorize cursor write failed (%s)", exc)
        return False


async def _recategorize_other_impl(limit: int = 500, from_category: str = None):
    """
    Multi-phase recategorization for markets tagged 'other', uncategorized (NULL),
    or a specific from_category.

    Phase 1: Pattern matching (fast, free, deterministic)
    Phase 2: League inference (fast, free)
    Phase 3: LLM with outcome context (smart, constrained to known categories)
    Phase 4: Open-ended LLM classification (unconstrained, future-proof)
    + Tag enrichment: LLM generates tags for sparse open markets

    #14183: prioritizes ``status == 'open'`` markets before ``resolved`` ones,
    walks by monotonic keyset ``FuturesMarket.id`` cursor (persisted in Redis
    for the default sweep so unclassifiable resolved markets never repeat
    within a pass), enforces a 240s monotonic budget under 300s soft limit, and
    returns an explicit ``terminal`` verdict.
    """
    from celery.exceptions import SoftTimeLimitExceeded
    from sqlalchemy import select, or_
    from sqlalchemy.orm import selectinload
    from app.models import FuturesMarket
    from app.utils.futures_categorization import (
        categorize_by_rules, detect_league, infer_sport_from_league,
        generate_category_tags, detect_season, compute_canonical_market_key,
    )
    from app.services import llm

    def _refresh_canonical_key(market):
        """Recompute canonical_market_key after category/league changes."""
        sport_key = market.external_id if market.source == "odds_api" else None
        league = market.llm_league or detect_league(market.name, sport_key)
        season = detect_season(market.name, league, market.resolution_date)
        market.canonical_market_key = compute_canonical_market_key(
            market.llm_sport_category, league, market.category, season,
        )

    BATCH_SIZE = 25  # Small batches to stay within memory quota
    target_label = from_category or "other/NULL"
    started = _monotonic()
    deadline = started + _RECATEGORIZE_PASS_BUDGET_S
    open_deadline = started + (_RECATEGORIZE_PASS_BUDGET_S * 0.75)
    rc = _recategorize_cursor_store() if not from_category else None
    persisted_cursor = _read_recategorize_cursor(rc) if not from_category else 0
    open_cursor = (
        _read_recategorize_cursor(rc, key=_RECATEGORIZE_OPEN_CURSOR_KEY)
        if not from_category
        else 0
    )

    stats = {
        "processed": 0,
        "open_processed": 0,
        "resolved_processed": 0,
        "reclassified": 0,
        "reclassified_by_rules": 0,
        "reclassified_by_league": 0,
        "reclassified_by_llm": 0,
        "reclassified_by_open_ended": 0,
        "tags_enriched": 0,
        "novel_categories": [],
        "by_category": {},
        "sample_results": [],
        "cursor_start": persisted_cursor,
        "cursor_end": persisted_cursor,
        "wrapped": False,
        "open_cursor_start": open_cursor,
        "open_cursor_end": open_cursor,
        "open_wrapped": False,
        "errors": [],
        "terminal": "complete",
        "reason": None,
    }

    llm_available = llm.is_available()
    remaining = limit
    timed_out = False
    budget_hit = False
    top_failed = False

    logger.info(
        "Recategorize starting: target=%s, limit=%d, batch_size=%d, llm=%s, open_cursor=%d, cursor=%d",
        target_label, limit, BATCH_SIZE, llm_available, open_cursor, persisted_cursor,
    )

    if from_category:
        phases = [
            {
                "name": "from_category",
                "cursor": 0,
                "max_rows": limit,
                "cursor_key": None,
                "end_stat": None,
                "wrap_stat": None,
                "deadline": deadline,
            }
        ]
    else:
        floor = _resolved_floor(limit)
        open_budget = max(0, limit - floor)
        phases = [
            {
                "name": "open",
                "cursor": open_cursor,
                "max_rows": open_budget,
                "cursor_key": _RECATEGORIZE_OPEN_CURSOR_KEY,
                "end_stat": "open_cursor_end",
                "wrap_stat": "open_wrapped",
                "deadline": open_deadline,
            },
            {
                "name": "resolved",
                "cursor": persisted_cursor,
                "max_rows": None,
                "cursor_key": _RECATEGORIZE_CURSOR_KEY,
                "end_stat": "cursor_end",
                "wrap_stat": "wrapped",
                "deadline": deadline,
            },
        ]

    unchanged_cats = {from_category} if from_category else {"other", None}

    def _record_cursor(phase_cfg: dict, value: Optional[int], *, wrapped: bool = False) -> None:
        ckey = phase_cfg["cursor_key"]
        if ckey is None:
            return
        _write_recategorize_cursor(rc, None if wrapped else value, key=ckey)
        phase_cfg["cursor"] = 0 if wrapped else (value or 0)
        stats[phase_cfg["end_stat"]] = phase_cfg["cursor"]
        if wrapped:
            stats[phase_cfg["wrap_stat"]] = True

    try:
        for phase_cfg in phases:
            phase_name = phase_cfg["name"]
            id_cursor = phase_cfg["cursor"]
            phase_remaining = (
                remaining if phase_cfg["max_rows"] is None else min(remaining, phase_cfg["max_rows"])
            )
            phase_deadline = phase_cfg["deadline"]
            if remaining <= 0 or phase_remaining <= 0:
                continue
            phase_budget_hit = False
            while remaining > 0 and phase_remaining > 0:
                if _monotonic() >= phase_deadline:
                    phase_budget_hit = True
                    budget_hit = True
                    break

                batch_size = min(BATCH_SIZE, remaining, phase_remaining)
                async with get_task_session() as session:
                    query = (
                        select(FuturesMarket)
                        .options(selectinload(FuturesMarket.outcomes))
                        .where(FuturesMarket.id > id_cursor)
                    )
                    if phase_name == "from_category":
                        query = query.where(FuturesMarket.llm_sport_category == from_category)
                    else:
                        query = query.where(
                            or_(
                                FuturesMarket.llm_sport_category == "other",
                                FuturesMarket.llm_sport_category.is_(None),
                            )
                        )
                        if phase_name == "open":
                            query = query.where(FuturesMarket.status == "open")
                        else:
                            query = query.where(FuturesMarket.status != "open")

                    query = query.order_by(FuturesMarket.id.asc()).limit(batch_size)
                    result = await session.execute(query)
                    markets = result.scalars().all()

                    if not markets:
                        if id_cursor > 0:
                            _record_cursor(phase_cfg, None, wrapped=True)
                        logger.info("No more '%s' (%s) markets to process", target_label, phase_name)
                        break

                    last_asked_id: Optional[int] = None
                    batch_completed = 0

                    for market in markets:
                        if _monotonic() >= phase_deadline:
                            phase_budget_hit = True
                            budget_hit = True
                            break

                        old_category = market.llm_sport_category or "NULL"
                        placed = False
                        aborted_mid_market = False
                        detected_league = market.llm_league

                        try:
                            sport_key = (
                                market.external_id
                                if market.source == "odds_api"
                                else None
                            )
                            category = categorize_by_rules(market.name, sport_key)
                            if category and category != "other" and category != market.llm_sport_category:
                                market.llm_sport_category = category
                                market.category_tags = generate_category_tags(
                                    market.name, category, market.llm_league,
                                    market.category,
                                )
                                _refresh_canonical_key(market)
                                stats["reclassified"] += 1
                                stats["reclassified_by_rules"] += 1
                                stats["by_category"][category] = (
                                    stats["by_category"].get(category, 0) + 1
                                )
                                if len(stats["sample_results"]) < 20:
                                    stats["sample_results"].append({
                                        "id": market.id,
                                        "name": market.name,
                                        "old": old_category,
                                        "new": category,
                                        "method": "rules",
                                    })
                                placed = True

                            if not placed:
                                if not detected_league:
                                    detected_league = detect_league(market.name, sport_key)
                                if detected_league:
                                    sport = infer_sport_from_league(detected_league)
                                    if sport and sport != "other":
                                        if not market.llm_league:
                                            market.llm_league = detected_league
                                        market.llm_sport_category = sport
                                        market.category_tags = generate_category_tags(
                                            market.name, sport, detected_league,
                                            market.category,
                                        )
                                        _refresh_canonical_key(market)
                                        stats["reclassified"] += 1
                                        stats["reclassified_by_league"] += 1
                                        stats["by_category"][sport] = (
                                            stats["by_category"].get(sport, 0) + 1
                                        )
                                        if len(stats["sample_results"]) < 20:
                                            stats["sample_results"].append({
                                                "id": market.id,
                                                "name": market.name,
                                                "old": old_category,
                                                "new": sport,
                                                "method": f"league:{detected_league}",
                                            })
                                        placed = True

                            if not placed and llm_available:
                                outcome_names = [
                                    o.name for o in market.outcomes
                                    if o.name and o.name not in ("Yes", "No")
                                ]
                                # Phase 3: LLM with outcome context
                                if _monotonic() >= phase_deadline:
                                    phase_budget_hit = True
                                    budget_hit = True
                                    aborted_mid_market = True
                                else:
                                    try:
                                        if outcome_names:
                                            result_cat = await asyncio.to_thread(
                                                llm.classify_futures_market_with_outcomes,
                                                market.name,
                                                outcome_names,
                                            )
                                        else:
                                            result_cat = await asyncio.to_thread(
                                                llm.classify_futures_market,
                                                market.name,
                                            )

                                        if result_cat and result_cat != "other":
                                            if detected_league and not market.llm_league:
                                                market.llm_league = detected_league
                                            market.llm_sport_category = result_cat
                                            market.category_tags = generate_category_tags(
                                                market.name, result_cat, detected_league,
                                                market.category,
                                            )
                                            _refresh_canonical_key(market)
                                            stats["reclassified"] += 1
                                            stats["reclassified_by_llm"] += 1
                                            stats["by_category"][result_cat] = (
                                                stats["by_category"].get(result_cat, 0) + 1
                                            )
                                            if len(stats["sample_results"]) < 20:
                                                stats["sample_results"].append({
                                                    "id": market.id,
                                                    "name": market.name,
                                                    "old": "other",
                                                    "new": result_cat,
                                                    "method": f"llm+outcomes({len(outcome_names)})",
                                                })
                                            placed = True
                                    except Exception as e:
                                        stats["errors"].append(f"LLM {market.id}: {str(e)}")

                                # Phase 4: Open-ended classification
                                if (
                                    not aborted_mid_market
                                    and not placed
                                    and market.llm_sport_category in unchanged_cats
                                ):
                                    if _monotonic() >= phase_deadline:
                                        phase_budget_hit = True
                                        budget_hit = True
                                        aborted_mid_market = True
                                    else:
                                        try:
                                            result_cat = await asyncio.to_thread(
                                                llm.classify_open_ended,
                                                market.name,
                                                outcome_names or None,
                                            )
                                            if result_cat and result_cat != "other":
                                                known = [c.lower() for c in llm.SPORT_CATEGORIES]
                                                if result_cat.lower() not in known:
                                                    stats["novel_categories"].append(result_cat)

                                                if detected_league and not market.llm_league:
                                                    market.llm_league = detected_league
                                                market.llm_sport_category = result_cat
                                                tags = generate_category_tags(
                                                    market.name, result_cat,
                                                    detected_league, market.category,
                                                )
                                                if result_cat not in tags:
                                                    tags = sorted(set(tags) | {result_cat})
                                                market.category_tags = tags
                                                _refresh_canonical_key(market)
                                                stats["reclassified"] += 1
                                                stats["reclassified_by_open_ended"] += 1
                                                stats["by_category"][result_cat] = (
                                                    stats["by_category"].get(result_cat, 0) + 1
                                                )
                                                if len(stats["sample_results"]) < 30:
                                                    stats["sample_results"].append({
                                                        "id": market.id,
                                                        "name": market.name,
                                                        "old": "other",
                                                        "new": result_cat,
                                                        "method": "open_ended",
                                                    })
                                                placed = True
                                        except Exception as e:
                                            stats["errors"].append(
                                                f"Open-ended {market.id}: {str(e)}"
                                            )

                            if aborted_mid_market:
                                break

                            # Finalize ONLY asked markets whose classification pass finished
                            if detected_league and not market.llm_league:
                                market.llm_league = detected_league
                            if market.llm_sport_category is None:
                                market.llm_sport_category = "other"

                            stats["processed"] += 1
                            if phase_name == "open":
                                stats["open_processed"] += 1
                            elif phase_name == "resolved":
                                stats["resolved_processed"] += 1
                            last_asked_id = market.id
                            batch_completed += 1

                            # Tag enrichment (open / explicit from_category only)
                            if (
                                llm_available
                                and phase_name != "resolved"
                                and len(market.category_tags or []) <= 1
                            ):
                                if _monotonic() >= phase_deadline:
                                    phase_budget_hit = True
                                    budget_hit = True
                                    break
                                try:
                                    tag_outcomes = [
                                        o.name for o in market.outcomes
                                        if o.name and o.name not in ("Yes", "No")
                                    ]
                                    new_tags = await asyncio.to_thread(
                                        llm.generate_tags_via_llm,
                                        market.name,
                                        outcome_names=tag_outcomes or None,
                                        existing_tags=market.category_tags,
                                    )
                                    if len(new_tags) > len(market.category_tags or []):
                                        market.category_tags = new_tags
                                        stats["tags_enriched"] += 1
                                except Exception as e:
                                    stats["errors"].append(
                                        f"Tags {market.id}: {str(e)}"
                                    )
                        except Exception as e:
                            stats["errors"].append(f"{market.id}: {str(e)}")
                            stats["processed"] += 1
                            if phase_name == "open":
                                stats["open_processed"] += 1
                            elif phase_name == "resolved":
                                stats["resolved_processed"] += 1
                            last_asked_id = market.id
                            batch_completed += 1

                    await session.commit()

                if phase_budget_hit:
                    if last_asked_id is not None:
                        id_cursor = last_asked_id
                        _record_cursor(phase_cfg, id_cursor, wrapped=False)
                else:
                    id_cursor = markets[-1].id
                    if len(markets) < batch_size:
                        _record_cursor(phase_cfg, None, wrapped=True)
                    else:
                        _record_cursor(phase_cfg, id_cursor, wrapped=False)

                remaining -= batch_completed
                phase_remaining -= batch_completed
                if len(markets) < batch_size or phase_budget_hit:
                    break

            if budget_hit and phase_name != "open":
                break

        # Final count of remaining markets in target category
        async with get_task_session() as session:
            if from_category:
                remaining_result = await session.execute(
                    select(func.count(FuturesMarket.id))
                    .where(FuturesMarket.llm_sport_category == from_category)
                )
            else:
                remaining_result = await session.execute(
                    select(func.count(FuturesMarket.id))
                    .where(
                        or_(
                            FuturesMarket.llm_sport_category == "other",
                            FuturesMarket.llm_sport_category.is_(None),
                        )
                    )
                )
            stats["remaining_other"] = remaining_result.scalar_one()

    except SoftTimeLimitExceeded:
        timed_out = True
        stats["errors"].append(
            f"Soft time limit reached after processing {stats['processed']} markets. "
            "Already-committed batches are saved. Re-run to continue."
        )
        logger.warning(
            "Recategorize-other hit soft time limit after %d markets",
            stats["processed"],
        )
    except Exception as e:
        top_failed = True
        stats["errors"].append(f"Top-level error: {str(e)}")

    stats["duration_s"] = round(_monotonic() - started, 3)
    if top_failed:
        stats["terminal"] = "failed"
        stats["reason"] = "exception"
    elif timed_out:
        stats["terminal"] = "partial"
        stats["reason"] = "soft_time_limit"
    elif budget_hit:
        stats["terminal"] = "partial"
        stats["reason"] = "budget_exhausted"
    else:
        stats["terminal"] = "complete"
        stats["reason"] = None

    novel = stats.get("novel_categories", [])
    novel_str = f" Novel categories: {novel}" if novel else ""
    timeout_str = (
        " (PARTIAL — budget/time limit reached, cursor saved)"
        if (timed_out or budget_hit)
        else ""
    )
    stats["message"] = (
        f"Re-checked {stats['processed']} '{target_label}' markets, "
        f"reclassified {stats['reclassified']} "
        f"(rules:{stats['reclassified_by_rules']}, "
        f"league:{stats['reclassified_by_league']}, "
        f"llm:{stats['reclassified_by_llm']}, "
        f"open_ended:{stats['reclassified_by_open_ended']}). "
        f"Tags enriched: {stats['tags_enriched']}. "
        f"{stats.get('remaining_other', '?')} still 'other'.{novel_str}{timeout_str}"
    )

    logger.info(
        "Recategorize-other complete: %d/%d reclassified "
        "(rules=%d, league=%d, llm=%d, open_ended=%d), "
        "tags_enriched=%d, novel=%s",
        stats["reclassified"],
        stats["processed"],
        stats["reclassified_by_rules"],
        stats["reclassified_by_league"],
        stats["reclassified_by_llm"],
        stats["reclassified_by_open_ended"],
        stats["tags_enriched"],
        novel or "none",
    )
    return stats


async def _fix_outcome_names_impl():
    """Fix Polymarket outcome names using groupItemTitle from Gamma API."""
    import asyncio
    from sqlalchemy import func as sqla_func
    from app.models import FuturesMarket, FuturesOutcome
    from app.services.polymarket_api import PolymarketAPIService

    stats = {"markets_checked": 0, "outcomes_fixed": 0, "errors": []}

    try:
        service = PolymarketAPIService()

        async with get_task_session() as session:
            # Find Polymarket markets where multiple outcomes share a name
            dup_query = (
                select(FuturesOutcome.market_id)
                .join(FuturesMarket, FuturesOutcome.market_id == FuturesMarket.id)
                .where(FuturesMarket.source == "polymarket")
                .group_by(FuturesOutcome.market_id, FuturesOutcome.name)
                .having(sqla_func.count(FuturesOutcome.id) > 1)
            )
            # Also find Polymarket markets with generic "Yes"/"No" outcome names
            yes_no_query = (
                select(FuturesOutcome.market_id)
                .join(FuturesMarket, FuturesOutcome.market_id == FuturesMarket.id)
                .where(
                    FuturesMarket.source == "polymarket",
                    FuturesOutcome.name.in_(["Yes", "No"]),
                )
            )
            dup_result = await session.execute(dup_query.union(yes_no_query))
            affected_market_ids = list(set(row[0] for row in dup_result.all()))

            if not affected_market_ids:
                await service.close()
                logger.info("fix_outcome_names: no markets with duplicate or Yes/No outcome names found")
                return stats

            for market_id in affected_market_ids:
                try:
                    market_result = await session.execute(
                        select(FuturesMarket).where(FuturesMarket.id == market_id)
                    )
                    market = market_result.scalar_one_or_none()
                    if not market or not market.external_id:
                        continue

                    outcomes_result = await session.execute(
                        select(FuturesOutcome).where(FuturesOutcome.market_id == market_id)
                    )
                    outcomes = outcomes_result.scalars().all()

                    event_data = await service.get_event_by_id(market.external_id)
                    if not event_data:
                        stats["errors"].append(f"Market {market_id}: could not fetch event {market.external_id}")
                        continue

                    stats["markets_checked"] += 1

                    # Build condition_id → groupItemTitle mapping
                    title_map = {}
                    for mkt in event_data.get("markets", []):
                        cid = mkt.get("conditionId", "")
                        git = mkt.get("groupItemTitle")
                        if cid and git:
                            title_map[cid] = git

                    for outcome in outcomes:
                        new_name = title_map.get(outcome.external_id)
                        if new_name and new_name != outcome.name:
                            outcome.name = new_name
                            stats["outcomes_fixed"] += 1

                    # Rate limit Polymarket API calls
                    await asyncio.sleep(0.3)

                except Exception as e:
                    stats["errors"].append(f"Market {market_id}: {str(e)}")

            await session.commit()

        await service.close()

    except Exception as e:
        stats["errors"].append(f"Top-level error: {str(e)}")

    logger.info(
        "fix_outcome_names: fixed %d outcomes across %d markets",
        stats["outcomes_fixed"],
        stats["markets_checked"],
    )
    return stats


#: How long after its date a Kalshi market with no options waits for the venue's
#: own word before it is withdrawn (#13916). 12573341 was settled in two days.
NO_OPTIONS_GRACE_DAYS = 7


async def _mark_resolved_impl(now: Optional[datetime] = None):
    """Resolve from venue winner evidence, or from a date where no venue is asked.

    #11947: a stored date is not a Kalshi result. Leave those markets open,
    awaiting the venue, so the existing price and settlement tasks still reach
    them. The clock writes neither ``resolved`` nor ``settled_at`` for Kalshi.
    The venue-winner statement below can still resolve a graded one-winner
    board. Other sources retain their existing named-reason date transition.

    A DATE ALONE DOES NOT CLOSE A POLYMARKET MARKET EITHER. Its date is a hint
    written at ingest: a season-long board listed with an end date before its own
    season was closed here in mid-season, still trading, and its page read "Final
    Results" with no winner. `_sync_polymarket_resolved_status` asks the venue
    about every market that is not yet ``resolved`` and writes the winner in the
    same pass, so closing a row here also took it out of that check. What the
    date still closes is a market whose own game is over: two witnesses, and no
    open chance is left standing on a finished match.

    #8586 — A DATE NEVER OUTRANKS THE EVENT GRAPH. A market linked to an event
    that is ``live``, or ``scheduled`` with a start still ahead, is not resolved
    here whatever its date says: the date is the thing that is wrong. Kalshi's
    estimate for a match is its START, and a start-shaped ``resolution_date``
    resolved Medvedev–Royer 16 minutes into play (11 markets on 9/25, 51 on
    9/20). The root fix is in ``derive_resolution_window``; this is the belt for
    rows still carrying the old date, and for any future writer that repeats it.
    This event-graph screen also protects the non-Kalshi date transition.

    #8615 — A VENUE-GRADED WINNER ON A ONE-WINNER BOARD ENDS THE QUESTION. The
    graders write ``is_winner`` per leg and never the market's ``status``; the
    only Kalshi status writer needs the venue's nested legs to be all-terminal,
    and ``all_terminal([])`` is False on purpose. So a board graded before
    Kalshi purged its contracts (the event then answers ``markets: []``) stays
    ``open`` under a far-future ``resolution_date`` and reads as live: "Who will
    be confirmed as Fed chair? Kevin Warsh >99%", graded 7/15, served 9/25.
    The second statement resolves an open market whose shape is a one-winner
    board (``expected_winners`` 1, ``mutually_exclusive``, high confidence) and
    which carries a leg the VENUE graded a winner. That is winner evidence, so
    the stamp says ``proof_kind: winner`` and the count is its own key.
    Why not "every stored leg is graded": ``KX10YRDIRHM-26SEP30H`` holds 25 of
    25 stored rungs graded YES while Kalshi lists 6 more still trading — our
    legs can be a subset of the venue's, so only exclusivity makes one winner
    final. The #8586 event-graph screen applies to this statement too.

    #13916 — A KALSHI MARKET WITH NO OPTIONS IS WITHDRAWN ONCE ITS DATE HAS GONE.
    #11947 leaves a Kalshi row open past its date so that the price and settlement
    tasks still reach its legs. A row with no legs gives them nothing to reach.
    The third statement calls it ``withdrawn`` ("no longer offered"), a week after
    its date so the venue's own word comes first. It names no result.
    """
    import json as _json

    from sqlalchemy import and_, cast, exists, func, literal, or_, update
    from sqlalchemy.dialects.postgresql import JSONB

    from app.models import Event, FuturesMarket, FuturesOutcome
    from app.utils.event_completion import SETTLED_STATUSES
    from app.utils.odds_api_retirement import WITHDRAWN_STATUS
    from app.utils.resolved_write_gate import (
        PROOF_WINNER,
        REASON_RESOLUTION_DATE_ELAPSED,
        gate_stamp,
    )

    stats = {
        "marked_resolved": 0,
        # Named separately from `marked_resolved` because they are, for this
        # task, the same number — and that IS the finding. If a future version
        # of this task ever acquires winner evidence the two will diverge, and
        # the day they diverge should be visible without a code read.
        "marked_resolved_without_winner_proof": 0,
        "resolution_gate_reason": REASON_RESOLUTION_DATE_ELAPSED,
        # #8615: resolved on a venue-graded winner (see docstring). Kept out of
        # `marked_resolved` so the date population above still reads alone.
        "marked_resolved_venue_winner": 0,
        # #13916: Kalshi rows with no options, withdrawn after their date.
        "marked_withdrawn_no_options": 0,
        "errors": [],
    }

    try:
        async with get_task_session() as session:
            # A parameter so the #8586 gate can be tested on a fixed clock
            # (gotcha #44); the beat passes nothing.
            now = now or datetime.now(timezone.utc)
            # #8586: the event graph outranks the date (see docstring).
            _unstarted = and_(Event.status == "scheduled", Event.commence_time > now)
            _in_play_or_ahead = or_(Event.status == "live", _unstarted)
            _its_game_is_over = exists().where(
                Event.id == FuturesMarket.event_id,
                Event.status.in_(SETTLED_STATUSES),
            )
            _stamp = gate_stamp(
                task="mark_resolved_futures",
                reason=REASON_RESOLUTION_DATE_ELAPSED,
                at=now,
            )
            result = await session.execute(
                update(FuturesMarket)
                .where(
                    FuturesMarket.status == "open",
                    FuturesMarket.source != "kalshi",
                    or_(FuturesMarket.source != "polymarket", _its_game_is_over),
                    FuturesMarket.resolution_date.isnot(None),
                    FuturesMarket.resolution_date < now,
                    ~exists().where(
                        Event.id == FuturesMarket.event_id, _in_play_or_ahead
                    ),
                )
                .values(
                    status="resolved",
                    **settled_values(FuturesMarket.settled_at),
                    # `||` merges, so a sibling metadata key is never clobbered.
                    market_metadata=func.coalesce(
                        FuturesMarket.market_metadata,
                        cast(literal("{}"), JSONB),
                    ).op("||")(cast(literal(_json.dumps(_stamp)), JSONB)),
                )
            )
            await session.commit()
            stats["marked_resolved"] = result.rowcount
            stats["marked_resolved_without_winner_proof"] = result.rowcount

            # #8615: a venue-graded winner on a one-winner board (docstring).
            _shape = FuturesMarket.market_metadata["shape"]
            _venue_winner = exists().where(
                FuturesOutcome.market_id == FuturesMarket.id,
                FuturesOutcome.is_winner.is_(True),
                FuturesOutcome.resolution_source == "api_settlement",
            )
            _winner_stamp = gate_stamp(
                task="mark_resolved_futures", proof_kind=PROOF_WINNER, at=now
            )
            won = await session.execute(
                update(FuturesMarket)
                .where(
                    FuturesMarket.status == "open",
                    _shape["expected_winners"].astext == "1",
                    _shape["evidence"].has_key("mutually_exclusive:true"),
                    _shape["confidence"].astext == "high",
                    _venue_winner,
                    ~exists().where(
                        Event.id == FuturesMarket.event_id, _in_play_or_ahead
                    ),
                )
                .values(
                    status="resolved",
                    **settled_values(FuturesMarket.settled_at),
                    market_metadata=func.coalesce(
                        FuturesMarket.market_metadata,
                        cast(literal("{}"), JSONB),
                    ).op("||")(cast(literal(_json.dumps(_winner_stamp)), JSONB)),
                )
            )
            await session.commit()
            stats["marked_resolved_venue_winner"] = won.rowcount

            # #13916: no options, and its date is gone (docstring).
            emptied = await session.execute(
                update(FuturesMarket)
                .where(
                    FuturesMarket.status == "open",
                    FuturesMarket.source == "kalshi",
                    FuturesMarket.resolution_date
                    < now - timedelta(days=NO_OPTIONS_GRACE_DAYS),
                    ~exists().where(FuturesOutcome.market_id == FuturesMarket.id),
                    ~exists().where(
                        Event.id == FuturesMarket.event_id, _in_play_or_ahead
                    ),
                )
                .values(status=WITHDRAWN_STATUS)
            )
            await session.commit()
            stats["marked_withdrawn_no_options"] = emptied.rowcount
    except Exception as e:
        stats["errors"].append(f"Error: {str(e)}")

    logger.info(
        "mark_resolved_futures: marked %d markets as resolved on a passed date "
        "(Polymarket: only with its game over), all under the recorded reason %r "
        "(no winner evidence available to this task)",
        stats["marked_resolved"],
        REASON_RESOLUTION_DATE_ELAPSED,
    )
    logger.info(
        "mark_resolved_futures: marked %d one-winner markets as resolved on a "
        "venue-graded winner (#8615)",
        stats["marked_resolved_venue_winner"],
    )
    logger.info(
        "mark_resolved_futures: withdrew %d markets with no options and a past "
        "date (#13916)",
        stats["marked_withdrawn_no_options"],
    )
    return stats


async def _regenerate_tags_impl(limit: int = 5000, category: str = None):
    """
    Regenerate category_tags for existing markets using current patterns.

    This is useful after adding new entity patterns to _TAG_KEYWORDS.
    Does NOT change llm_sport_category — only updates category_tags.
    """
    from sqlalchemy import select
    from app.models import FuturesMarket
    from app.utils.futures_categorization import generate_category_tags
    from celery.exceptions import SoftTimeLimitExceeded

    stats = {
        "processed": 0,
        "updated": 0,
        "by_category": {},
        "errors": [],
    }

    batch_size = 200
    remaining = limit
    offset = 0

    try:
        while remaining > 0:
            batch = min(batch_size, remaining)

            async with get_task_session() as session:
                query = (
                    select(FuturesMarket)
                    .order_by(FuturesMarket.id)
                    .offset(offset)
                    .limit(batch)
                )
                if category:
                    query = query.where(
                        FuturesMarket.llm_sport_category == category
                    )

                result = await session.execute(query)
                markets = result.scalars().all()

                if not markets:
                    break

                for market in markets:
                    stats["processed"] += 1
                    try:
                        old_tags = sorted(market.category_tags or [])
                        new_tags = generate_category_tags(
                            market.name,
                            llm_sport_category=market.llm_sport_category,
                            llm_league=getattr(market, "llm_league", None),
                            category=getattr(market, "category", None),
                        )

                        if new_tags != old_tags:
                            market.category_tags = new_tags
                            stats["updated"] += 1

                            # Track by category
                            cat = market.llm_sport_category or "unknown"
                            stats["by_category"][cat] = (
                                stats["by_category"].get(cat, 0) + 1
                            )
                    except Exception as e:
                        stats["errors"].append(
                            f"Market {market.id}: {str(e)}"
                        )

                await session.commit()

            remaining -= len(markets)
            offset += len(markets)

            logger.info(
                "Regenerate-tags batch: processed=%d/%d, updated=%d",
                stats["processed"], limit, stats["updated"],
            )

    except SoftTimeLimitExceeded:
        stats["errors"].append(
            f"Soft time limit reached after {stats['processed']} markets. "
            "Re-run to continue."
        )

    stats["message"] = (
        f"Regenerated tags for {stats['processed']} markets, "
        f"updated {stats['updated']}. "
        f"By category: {stats['by_category']}"
    )

    logger.info(
        "Regenerate-tags complete: %d processed, %d updated, by_cat=%s",
        stats["processed"], stats["updated"], stats["by_category"],
    )
    return stats
