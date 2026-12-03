"""Admin endpoints for calibration, backfill, snapshot health, data quality, and cleanup."""


import os
import sys
from datetime import timedelta
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict

from sqlalchemy import select, update, or_, text, func

from sqlalchemy.ext.asyncio import AsyncSession

from sqlalchemy.orm import selectinload

from app.models import Event, FuturesMarket, FuturesOddsSnapshot

from app.models.models import WinProbSnapshot

from app.services import get_db, get_db_rw

from app.routes.admin_utils import (
    _check_admin_destructive,
    _check_admin_secret,
    _safe_send_task,
    audit_admin_call,
)

import logging

logger = logging.getLogger(__name__)

router = APIRouter()

#: live/035 — how many events `/backfill-event-chart` will redraw inside one
#: request. Each event costs 1-3 upstream calls per source; eight keeps the
#: worst case comfortably inside the dyno's request timeout, and anything bigger
#: is a sweep, which is what the `queue=true` path and the nightly beat are for.
_INLINE_EVENT_CAP = 8


@router.post("/snapshots/collapse")
async def trigger_snapshot_collapse(
    request: Request,
    secret: str = Query(None, description="Admin secret for authorization"),
    table: str = Query("odds", description="Table to collapse: 'odds', 'winprob', or 'futures'"),
    limit: int = Query(200, description="Max events/outcomes to process per run"),
    min_age_hours: int = Query(48, description="Only collapse snapshots older than this many hours"),
):
    """Trigger retroactive snapshot collapsing for one table (runs as background Celery task).

    Collapses consecutive identical snapshot rows. Lossless — original
    time series can be reconstructed from collapsed rows.

    Run once per table: table=odds, table=winprob, table=futures.
    Use limit to control batch size (default 200 events/outcomes per run).
    """
    _check_admin_secret(secret, request=request)

    if table not in ("odds", "winprob", "futures"):
        raise HTTPException(status_code=400, detail="table must be 'odds', 'winprob', or 'futures'")

    from app.tasks import collapse_snapshots

    task = collapse_snapshots.delay(min_age_hours=min_age_hours, table=table, limit=limit)
    return {
        "status": "queued",
        "task_id": task.id,
        "table": table,
        "limit": limit,
        "message": f"Collapse [{table}] queued (limit={limit}). Use /api/admin/snapshots/task/{task.id} to check status.",
    }


@router.get("/snapshots/task/{task_id}")
async def get_snapshot_task_status(
    request: Request,
    task_id: str,
    secret: str = Query(None, description="Admin secret for authorization"),
):
    """Check the status of a snapshot collapse task."""
    _check_admin_secret(secret, request=request)

    from app.tasks import celery_app

    result = celery_app.AsyncResult(task_id)
    response = {
        "task_id": task_id,
        "state": result.state,
    }

    if result.ready():
        if result.successful():
            response["result"] = result.result
        else:
            response["error"] = str(result.result)

    return response


@router.get("/snapshots/stats")
async def get_snapshot_stats(
    request: Request,
    secret: str = Query(None, description="Admin secret for authorization"),
    db: AsyncSession = Depends(get_db),
):
    """Get current snapshot table row counts."""
    _check_admin_secret(secret, request=request)

    from sqlalchemy import func
    from app.models import OddsSnapshot, WinProbSnapshot, FuturesOddsSnapshot

    odds_count = (await db.execute(select(func.count(OddsSnapshot.id)))).scalar()
    winprob_count = (await db.execute(select(func.count(WinProbSnapshot.id)))).scalar()
    futures_count = (await db.execute(select(func.count(FuturesOddsSnapshot.id)))).scalar()

    return {
        "odds_snapshots": odds_count,
        "win_prob_snapshots": winprob_count,
        "futures_odds_snapshots": futures_count,
        "total": odds_count + winprob_count + futures_count,
    }


@router.post("/snapshots/distribution")
async def trigger_snapshot_distribution(
    request: Request,
    secret: str = Query(None, description="Admin secret for authorization"),
):
    """Queue a Celery task to compute snapshot distribution (too slow for a request)."""
    _check_admin_secret(secret, request=request)

    from app.tasks import compute_snapshot_distribution
    task = compute_snapshot_distribution.delay()
    return {"status": "queued", "task_id": str(task.id)}


@router.get("/snapshots/distribution")
async def get_snapshot_distribution(
    request: Request,
    secret: str = Query(None, description="Admin secret for authorization"),
):
    """Read cached snapshot distribution from Redis (computed by Celery task)."""
    _check_admin_secret(secret, request=request)

    import json as _json
    from app.tasks.redis_state import get_redis_client

    redis = get_redis_client()
    cached = redis.get("bainluck:snapshot_distribution")
    if not cached:
        raise HTTPException(
            status_code=404,
            detail="No cached result. POST /api/admin/snapshots/distribution to compute.",
        )
    return _json.loads(cached)


# =============================================================================
# Prediction Market → Event Matching
# =============================================================================


@router.post("/futures/groups/discover")
async def discover_market_groups(
    request: Request,
    secret: str = Query(""),
    limit: int = Query(500, ge=1, le=5000),
    source: Optional[str] = Query(None, description="Filter by source (polymarket, kalshi, odds_api)"),
    dry_run: bool = Query(False),
    db: AsyncSession = Depends(get_db_rw),
):
    """
    Discover and set group_id on existing markets that don't have one.

    Scans markets without group_id and assigns based on:
    1. Source-specific hierarchy (polymarket:X, kalshi:X)
    2. Canonical market key grouping

    Use dry_run=true to preview without saving.
    """
    _check_admin_secret(secret, request=request)

    from app.utils.market_grouping import discover_group_id_for_market
    from sqlalchemy import func as sqla_func

    # Find markets without group_id
    filters = [FuturesMarket.group_id.is_(None)]
    if source:
        filters.append(FuturesMarket.source == source)

    stmt = (
        select(FuturesMarket)
        .where(*filters)
        .order_by(FuturesMarket.id)
        .limit(limit)
    )
    result = await db.execute(stmt)
    markets = result.scalars().all()

    stats = {
        "scanned": 0,
        "assigned": 0,
        "skipped": 0,
        "by_type": {},
        "dry_run": dry_run,
    }

    for market in markets:
        stats["scanned"] += 1

        group_info = discover_group_id_for_market(
            source=market.source,
            external_id=market.external_id,
            canonical_market_key=market.canonical_market_key,
            name=market.name,
            market_id=market.id,
        )

        if group_info:
            group_id, group_type = group_info
            stats["assigned"] += 1
            stats["by_type"][group_type] = stats["by_type"].get(group_type, 0) + 1

            if not dry_run:
                market.group_id = group_id
                market.group_type = group_type
                market.group_position = 0
        else:
            stats["skipped"] += 1

    if not dry_run:
        await db.commit()

    return stats


@router.get("/futures/groups/status")
async def group_status(
    request: Request,
    secret: str = Query(""),
    db: AsyncSession = Depends(get_db),
):
    """
    Show current market grouping status.

    Returns counts of grouped vs ungrouped markets, breakdown by group_type.
    """
    _check_admin_secret(secret, request=request)

    from sqlalchemy import func as sqla_func

    # Total markets
    total_stmt = select(sqla_func.count(FuturesMarket.id))
    total = (await db.execute(total_stmt)).scalar() or 0

    # Markets with group_id
    grouped_stmt = select(sqla_func.count(FuturesMarket.id)).where(
        FuturesMarket.group_id.isnot(None)
    )
    grouped = (await db.execute(grouped_stmt)).scalar() or 0

    # Breakdown by group_type
    type_stmt = (
        select(
            FuturesMarket.group_type,
            sqla_func.count(FuturesMarket.id),
        )
        .where(FuturesMarket.group_id.isnot(None))
        .group_by(FuturesMarket.group_type)
    )
    type_result = await db.execute(type_stmt)
    by_type = {row[0]: row[1] for row in type_result.all()}

    # Breakdown by source
    source_stmt = (
        select(
            FuturesMarket.source,
            sqla_func.count(FuturesMarket.id),
        )
        .where(FuturesMarket.group_id.isnot(None))
        .group_by(FuturesMarket.source)
    )
    source_result = await db.execute(source_stmt)
    by_source = {row[0]: row[1] for row in source_result.all()}

    # Distinct group count
    distinct_stmt = select(
        sqla_func.count(sqla_func.distinct(FuturesMarket.group_id))
    ).where(FuturesMarket.group_id.isnot(None))
    distinct_groups = (await db.execute(distinct_stmt)).scalar() or 0

    return {
        "total_markets": total,
        "grouped": grouped,
        "ungrouped": total - grouped,
        "grouped_pct": round(grouped / total * 100, 1) if total > 0 else 0,
        "distinct_groups": distinct_groups,
        "by_type": by_type,
        "by_source": by_source,
    }


# ============================================================================
# Matching review — admin UI for approving/rejecting grid matching decisions
# ============================================================================


@router.post("/cleanup/crypto")
async def cleanup_crypto_futures(
    request: Request,
    secret: str = Query(None, description="Admin secret for authorization"),
    batch_size: int = Query(5000, description="Rows to delete per batch"),
):
    """
    Dispatch a Celery background task to delete all crypto futures data.
    Returns immediately with a task ID — check Celery logs for progress.
    """
    _check_admin_destructive(secret, request=request)

    from app.tasks import cleanup_crypto
    result = cleanup_crypto.delay(batch_size=batch_size)

    return {
        "status": "dispatched",
        "message": "Crypto cleanup task dispatched to Celery worker",
        "task_id": result.id,
    }


@router.post("/cleanup/turbo-collapse")
async def turbo_collapse(
    request: Request,
    secret: str = Query(None, description="Admin secret for authorization"),
    limit: int = Query(5000, description="Max partitions to process per table"),
):
    """
    Run aggressive collapse on snapshot tables (same dedup logic, higher limit).

    Collapses consecutive identical values into single rows with reading_count.
    Prioritizes resolved futures markets. No data is lost — just deduplicated.
    """
    _check_admin_destructive(secret, request=request)

    from app.tasks import turbo_collapse_futures, turbo_collapse_odds

    futures_task = turbo_collapse_futures.delay(limit=limit)
    odds_task = turbo_collapse_odds.delay(limit=limit)

    return {
        "status": "dispatched",
        "futures_task_id": futures_task.id,
        "odds_task_id": odds_task.id,
        "message": f"Turbo collapse dispatched (limit={limit} partitions per table). Check logs for progress.",
    }


@router.post("/cleanup/reclassify-events")
async def reclassify_misclassified_events(
    request: Request, secret: str = Query(None),
    dry_run: bool = Query(True),
    db: AsyncSession = Depends(get_db_rw),
):
    """Reclassify events whose sport_key doesn't match their Kalshi ticker.

    Finds events with pm_kalshi_ external_ids in wrong sport categories
    (e.g., tennis events in basketball_other) and moves them to the correct
    sport based on their ticker prefix.
    """
    _check_admin_destructive(secret, request=request)

    from app.models.models import Sport
    from app.utils.sport_keys import KALSHI_TICKER_TO_SPORT_KEY

    # Find all events with pm_kalshi_ external_ids
    result = await db.execute(
        select(Event).join(Sport).where(
            Event.external_id.like("pm_kalshi_%"),
        )
    )
    events = result.scalars().all()

    reclassified = []
    sport_cache: dict[str, int] = {}

    for event in events:
        ext_id = event.external_id or ""
        ticker = ext_id.replace("pm_kalshi_", "").lower()
        # Find matching prefix
        correct_sport_key = None
        for prefix, sport_key in KALSHI_TICKER_TO_SPORT_KEY.items():
            if ticker.startswith(prefix):
                correct_sport_key = sport_key
                break

        if not correct_sport_key:
            continue

        # Get current sport key
        current_sport = await db.execute(
            select(Sport.key).where(Sport.id == event.sport_id)
        )
        current_key = current_sport.scalar_one_or_none()

        if current_key == correct_sport_key:
            continue  # Already correct

        # Get or create the correct sport
        if correct_sport_key not in sport_cache:
            sport_result = await db.execute(
                select(Sport).where(Sport.key == correct_sport_key)
            )
            sport = sport_result.scalar_one_or_none()
            if not sport:
                # Create the sport
                sport = Sport(
                    key=correct_sport_key,
                    name=correct_sport_key.replace("_", " ").title(),
                    group=correct_sport_key.split("_")[0],
                    active=True,
                )
                db.add(sport)
                await db.flush()
            sport_cache[correct_sport_key] = sport.id

        reclassified.append({
            "event_id": event.id,
            "teams": f"{event.away_team_name} @ {event.home_team_name}",
            "from": current_key,
            "to": correct_sport_key,
            "ticker": ext_id[:50],
        })

        if not dry_run:
            event.sport_id = sport_cache[correct_sport_key]

    if not dry_run:
        await db.commit()

    return {
        "dry_run": dry_run,
        "reclassified_count": len(reclassified),
        "reclassified": reclassified[:100],  # Cap output
        "message": f"{'Would reclassify' if dry_run else 'Reclassified'} {len(reclassified)} events. "
                   f"Set dry_run=false to apply.",
    }


@router.post("/cleanup/merge-duplicate-events")
async def merge_duplicate_events(
    request: Request, secret: str = Query(None),
    dry_run: bool = Query(True),
    limit: int = Query(200, description="Max pm_ events to process per call"),
    sport: Optional[str] = Query(None, description="Filter to specific sport_id"),
    db: AsyncSession = Depends(get_db_rw),
):
    """Find and merge duplicate events created by prediction market matching.

    When the quota guard blocked discover_events, Kalshi's auto-create made
    separate events with pm_ external_ids for games that later got real events
    from The Odds API or StatPal. This endpoint finds those duplicates and
    merges them: migrates any snapshots/futures links from the pm_ event to
    the real event, then deletes the pm_ event.
    """
    _check_admin_destructive(secret, request=request)

    from app.models.models import OddsSnapshot, WinProbSnapshot, Sport
    from app.utils.event_merge_invariant import assert_mergeable, refusal_reason
    from app.utils.name_normalization import names_match

    # Major sports only by default to avoid Heroku timeout
    major_sport_keys = [
        "basketball_nba", "americanfootball_nfl", "icehockey_nhl",
        "baseball_mlb", "basketball_ncaab", "basketball_wnba",
        "basketball_wncaab", "americanfootball_ncaaf",
    ]
    sport_keys = [sport] if sport else major_sport_keys

    # Resolve sport keys to IDs
    sport_id_result = await db.execute(
        select(Sport.id).where(Sport.key.in_(sport_keys))
    )
    sport_ids = [row[0] for row in sport_id_result.all()]

    # Find pm_ events, limited to avoid timeout
    pm_result = await db.execute(
        select(Event).where(
            Event.external_id.like("pm_%"),
            Event.sport_id.in_(sport_ids),
            Event.status.in_(["scheduled", "live", "completed", "closed"]),
        ).limit(limit)
    )
    pm_events = pm_result.scalars().all()

    merges = []
    no_match = []
    refused = []  # R6: pairs the ruling-048 invariant will not let us delete
    merged_ids: set[int] = set()

    for pm_event in pm_events:
        # Search for a real event with the same teams on the same day
        time_start = pm_event.commence_time - timedelta(hours=24)
        time_end = pm_event.commence_time + timedelta(hours=24)

        candidates_result = await db.execute(
            select(Event).where(
                Event.id != pm_event.id,
                Event.sport_id == pm_event.sport_id,
                Event.commence_time.between(time_start, time_end),
                ~Event.external_id.like("pm_%"),  # Must be a "real" event
            )
        )
        candidates = candidates_result.scalars().all()

        best_match = None
        for candidate in candidates:
            # Check if teams match
            home_match = names_match(
                pm_event.home_team_name or "", candidate.home_team_name or ""
            ) or names_match(
                pm_event.home_team_name or "", candidate.away_team_name or ""
            )
            away_match = names_match(
                pm_event.away_team_name or "", candidate.away_team_name or ""
            ) or names_match(
                pm_event.away_team_name or "", candidate.home_team_name or ""
            )
            if home_match and away_match:
                best_match = candidate
                break

        if not best_match:
            no_match.append({
                "event_id": pm_event.id,
                "teams": f"{pm_event.away_team_name} @ {pm_event.home_team_name}",
                "ext_id": (pm_event.external_id or "")[:50],
                "time": pm_event.commence_time.isoformat()[:16] if pm_event.commence_time else "?",
            })
            continue

        # R6 (#1801, codex C-CERT-1801-R5). This rail picks the FIRST fuzzy
        # same-team candidate inside +/-24h and then deletes a row, which is
        # name-and-window absorption with a delete on the end — the thing
        # ruling 048 forbids, on a wider window than either rail codex rated P1.
        #
        # Applied honestly, the invariant refuses nearly everything here: a `pm_`
        # event's external_id is by construction NOT the real event's, so the two
        # share no provider id and never will until an identity-graph edge can
        # CONFIRM them (see CONFIRMING_RAIL_AVAILABLE). That is the ruling's
        # answer, not a bug in it — the pairing may well be right, and "probably
        # right" is not a licence to delete.
        #
        # So the endpoint keeps its diagnostic half and loses its destructive
        # half: refusals are returned with reasons, which is strictly more useful
        # than a silent no-op and leaves the backlog visible for the id-keyed
        # reconciliation that should drain it.
        reason = refusal_reason(pm_event, best_match)
        if reason is not None:
            refused.append({
                "pm_event_id": pm_event.id,
                "pm_teams": f"{pm_event.away_team_name} @ {pm_event.home_team_name}",
                "candidate_event_id": best_match.id,
                "reason": reason,
            })
            continue

        merges.append({
            "pm_event_id": pm_event.id,
            "pm_teams": f"{pm_event.away_team_name} @ {pm_event.home_team_name}",
            "pm_ext_id": (pm_event.external_id or "")[:50],
            "real_event_id": best_match.id,
            "real_teams": f"{best_match.away_team_name} @ {best_match.home_team_name}",
            "real_ext_id": (best_match.external_id or "")[:50],
        })

        if not dry_run:
            assert_mergeable(pm_event, best_match, context="cleanup/merge-duplicate-events")
            eid = pm_event.id
            target = best_match.id
            merged_ids.update((eid, target))
            # #1947: both arms, on the rows as the DB holds them, locked, in this
            # transaction. The line above is arm A on ORM objects loaded earlier.
            from app.utils.event_absorption_guard import assert_absorbable_now
            await assert_absorbable_now(
                db, keep_id=target, orphan_id=eid,
                context="cleanup/merge-duplicate-events",
            )
            # Migrate all event_id references to real event
            for tbl in ["odds_snapshots", "win_prob_snapshots", "score_snapshots",
                        "espn_snapshots", "scoring_plays", "odds_aggregated",
                        "line_movement_analyses", "futures_markets"]:
                await db.execute(text(
                    f"UPDATE {tbl} SET event_id = :target WHERE event_id = :eid"
                ).bindparams(target=target, eid=eid))
            # Delete the pm_ event
            await db.execute(text(
                "DELETE FROM events WHERE id = :eid"
            ).bindparams(eid=eid))

    if not dry_run:
        if merged_ids:
            from app.services.finished_event_history import (
                invalidate_finished_event_history,
            )

            await invalidate_finished_event_history(db, merged_ids)
        await db.commit()

    return {
        "dry_run": dry_run,
        "merged_count": len(merges),
        "no_match_count": len(no_match),
        "refused_count": len(refused),
        "merges": merges[:100],
        "no_match_sample": no_match[:20],
        "refused_sample": refused[:20],
        "message": f"{'Would merge' if dry_run else 'Merged'} {len(merges)} duplicate events. "
                   f"{len(no_match)} pm_ events had no matching real event. "
                   f"{len(refused)} name-matched pairs were REFUSED for lack of a shared "
                   f"provider id (ruling 048) — they remain as duplicates on purpose, "
                   f"awaiting id-keyed reconciliation.",
    }


@router.post("/cleanup/purge-orphan-pm-events")
async def purge_orphan_pm_events(
    request: Request, secret: str = Query(None),
    dry_run: bool = Query(True),
    limit: int = Query(500, description="Max events to process per call"),
    sport: Optional[str] = Query(None, description="Filter to specific sport key"),
    db: AsyncSession = Depends(get_db_rw),
):
    """Delete pm_ events that have no matching real event and no useful data.

    These are empty shell events auto-created by Kalshi matching when quota
    guard blocked discovery. They have no odds snapshots and just clutter
    the database.
    """
    _check_admin_destructive(secret, request=request)

    from app.models.models import OddsSnapshot, WinProbSnapshot, Sport

    # Build sport filter
    sport_filter_q = select(Sport.id)
    if sport:
        sport_filter_q = sport_filter_q.where(Sport.key == sport)

    sport_ids_result = await db.execute(sport_filter_q)
    sport_ids = [row[0] for row in sport_ids_result.all()]

    # Find pm_ events with no odds snapshots
    pm_result = await db.execute(
        select(Event).where(
            Event.external_id.like("pm_%"),
            Event.sport_id.in_(sport_ids),
        ).limit(limit)
    )
    pm_events = pm_result.scalars().all()

    to_delete = []
    has_data = []

    for pm_event in pm_events:
        # Check if this event has any snapshots worth keeping
        snap_count = await db.execute(
            select(func.count()).where(OddsSnapshot.event_id == pm_event.id)
        )
        odds_count = snap_count.scalar() or 0

        wp_count = await db.execute(
            select(func.count()).where(WinProbSnapshot.event_id == pm_event.id)
        )
        win_prob_count = wp_count.scalar() or 0

        if odds_count == 0 and win_prob_count == 0:
            to_delete.append({
                "event_id": pm_event.id,
                "teams": f"{pm_event.away_team_name} @ {pm_event.home_team_name}",
                "ext_id": (pm_event.external_id or "")[:50],
                "sport_id": pm_event.sport_id,
                "status": pm_event.status,
            })
            if not dry_run:
                eid = pm_event.id
                # Clear all FK references before deleting
                for tbl in ["scoring_plays", "odds_snapshots", "odds_aggregated",
                            "score_snapshots", "espn_snapshots", "win_prob_snapshots",
                            "line_movement_analyses"]:
                    await db.execute(text(
                        f"DELETE FROM {tbl} WHERE event_id = :eid"
                    ).bindparams(eid=eid))
                # futures chain: cache -> odds → outcomes → markets
                fm_rows = (
                    await db.execute(
                        text("SELECT id FROM futures_markets WHERE event_id = :eid")
                        .bindparams(eid=eid)
                    )
                ).all()
                if fm_rows:
                    from app.services.futures_chart_cache import (
                        mark_futures_chart_cache_dirty,
                    )

                    await mark_futures_chart_cache_dirty(
                        db,
                        (),
                        market_ids=[int(r[0]) for r in fm_rows if r and r[0] is not None],
                        earliest_ts=None,
                    )
                await db.execute(text("""
                    DELETE FROM futures_odds_snapshots WHERE outcome_id IN (
                        SELECT fo.id FROM futures_outcomes fo
                        JOIN futures_markets fm ON fo.market_id = fm.id
                        WHERE fm.event_id = :eid
                    )
                """).bindparams(eid=eid))
                await db.execute(text("""
                    DELETE FROM futures_outcomes WHERE market_id IN (
                        SELECT id FROM futures_markets WHERE event_id = :eid
                    )
                """).bindparams(eid=eid))
                await db.execute(text(
                    "DELETE FROM futures_markets WHERE event_id = :eid"
                ).bindparams(eid=eid))
                # Now delete the event itself
                await db.execute(text(
                    "DELETE FROM events WHERE id = :eid"
                ).bindparams(eid=eid))
        else:
            has_data.append({
                "event_id": pm_event.id,
                "teams": f"{pm_event.away_team_name} @ {pm_event.home_team_name}",
                "odds_snapshots": odds_count,
                "win_prob_snapshots": win_prob_count,
            })

    if not dry_run:
        if to_delete:
            from app.services.finished_event_history import (
                invalidate_finished_event_history,
            )

            await invalidate_finished_event_history(
                db, [d["event_id"] for d in to_delete]
            )
        await db.commit()

    return {
        "dry_run": dry_run,
        "deleted_count": len(to_delete),
        "kept_with_data": len(has_data),
        "deleted_sample": to_delete[:30],
        "kept_sample": has_data[:10],
        "message": f"{'Would delete' if dry_run else 'Deleted'} {len(to_delete)} orphan pm_ events. "
                   f"{len(has_data)} pm_ events have snapshot data and were kept.",
    }


# ── DB Storage Analysis & Cleanup ─────────────────────────────────────


@router.get("/db/storage-analysis")
async def db_storage_analysis(
    request: Request,
    secret: str = Query("", description="Admin secret"),
    detail: str = Query("sizes", description="What to analyze: sizes, age, status, orphans, all"),
    db: AsyncSession = Depends(get_db_rw),
):
    """
    Analyze DB storage. Split into sections to avoid Heroku 30s timeout.
    Use detail=sizes (fast), detail=age, detail=status, detail=orphans,
    or detail=all (slow, may timeout).
    """
    _check_admin_secret(secret, request=request)

    results = {}

    if detail in ("sizes", "all"):
        row = (await db.execute(text(
            "SELECT pg_size_pretty(pg_total_relation_size('futures_odds_snapshots')),"
            " pg_size_pretty(pg_total_relation_size('odds_snapshots')),"
            " pg_size_pretty(pg_total_relation_size('win_prob_snapshots')),"
            " pg_size_pretty(pg_database_size(current_database())),"
            " pg_total_relation_size('futures_odds_snapshots'),"
            " pg_database_size(current_database())"
        ))).fetchone()
        results["sizes"] = {
            "futures_odds_snapshots": row[0],
            "odds_snapshots": row[1],
            "win_prob_snapshots": row[2],
            "database_total": row[3],
            "futures_odds_snapshots_bytes": row[4],
            "database_total_bytes": row[5],
            "futures_pct_of_db": round(row[4] / max(row[5], 1) * 100, 1),
        }

        # Use pg_stat estimates for row counts (instant, no seq scan)
        row_estimates = (await db.execute(text(
            "SELECT relname, n_live_tup, n_dead_tup"
            " FROM pg_stat_user_tables"
            " WHERE relname IN ('futures_odds_snapshots', 'odds_snapshots', 'win_prob_snapshots')"
            " ORDER BY n_live_tup DESC"
        ))).fetchall()
        results["row_estimates"] = [
            {"table": r[0], "live_rows": r[1], "dead_rows": r[2]}
            for r in row_estimates
        ]

        # Resolved vs active market counts (fast — small table)
        market_status = (await db.execute(text(
            "SELECT status, COUNT(*) FROM futures_markets GROUP BY 1"
        ))).fetchall()
        results["market_status"] = [
            {"status": r[0], "count": r[1]} for r in market_status
        ]

        # Resolved outcome IDs count (for estimating snapshot impact)
        resolved_outcomes = (await db.execute(text(
            "SELECT COUNT(*) FROM futures_outcomes fo"
            " JOIN futures_markets fm ON fo.market_id = fm.id"
            " WHERE fm.status = 'resolved'"
        ))).scalar()
        total_outcomes = (await db.execute(text(
            "SELECT COUNT(*) FROM futures_outcomes"
        ))).scalar()
        results["outcomes"] = {
            "total": total_outcomes,
            "resolved": resolved_outcomes,
            "active": total_outcomes - resolved_outcomes,
        }

    if detail in ("age", "all"):
        # Use MIN/MAX instead of GROUP BY for speed
        age_bounds = (await db.execute(text(
            "SELECT MIN(captured_at), MAX(captured_at),"
            " COUNT(*) FROM futures_odds_snapshots"
        ))).fetchone()
        results["futures_snapshots"] = {
            "oldest": str(age_bounds[0]) if age_bounds[0] else None,
            "newest": str(age_bounds[1]) if age_bounds[1] else None,
            "total_rows": age_bounds[2],
        }

        # Monthly breakdown using date_trunc (can use index)
        monthly = (await db.execute(text(
            "SELECT date_trunc('month', captured_at)::date as month, COUNT(*)"
            " FROM futures_odds_snapshots"
            " GROUP BY 1 ORDER BY 1"
        ))).fetchall()
        results["futures_by_month"] = [
            {"month": str(r[0]), "rows": r[1],
             "est_mb": round(r[1] * 144 / 1024 / 1024)}
            for r in monthly
        ]

    if detail in ("status", "all"):
        # Snapshot count by market status using outcome_id IN (resolved outcome IDs)
        # This avoids a 3-way JOIN on the huge table
        resolved_snap_count = (await db.execute(text(
            "SELECT COUNT(*) FROM futures_odds_snapshots"
            " WHERE outcome_id IN ("
            "   SELECT fo.id FROM futures_outcomes fo"
            "   JOIN futures_markets fm ON fo.market_id = fm.id"
            "   WHERE fm.status = 'resolved'"
            ")"
        ))).scalar()
        total_snaps = (await db.execute(text(
            "SELECT COUNT(*) FROM futures_odds_snapshots"
        ))).scalar()
        results["snapshots_by_market_status"] = {
            "resolved": resolved_snap_count,
            "active": total_snaps - resolved_snap_count,
            "total": total_snaps,
            "resolved_est_mb": round(resolved_snap_count * 144 / 1024 / 1024),
            "active_est_mb": round((total_snaps - resolved_snap_count) * 144 / 1024 / 1024),
        }

    if detail in ("space_map",):
        # Exact breakdown of live, dead, and free space in the table file.
        # Uses pgstattuple extension if available, falls back to estimates.
        # Check available extensions
        avail_ext = (await db.execute(text(
            "SELECT name FROM pg_available_extensions"
            " WHERE name IN ('pgstattuple', 'pg_repack', 'pg_squeeze')"
        ))).fetchall()
        results["available_extensions"] = [r[0] for r in avail_ext]

        # Enable pgstattuple if available
        pgstattuple_available = False
        try:
            await db.execute(text("CREATE EXTENSION IF NOT EXISTS pgstattuple"))
            await db.commit()
            # Verify it works
            await db.execute(text("SELECT pgstattuple('pg_class')"))
            pgstattuple_available = True
        except Exception as e:
            results["pgstattuple_error"] = str(e)
            await db.rollback()

        for tbl_name in ["futures_odds_snapshots", "odds_snapshots"]:
            key = tbl_name.replace("_snapshots", "") + "_space_map"
            if pgstattuple_available:
                try:
                    st = (await db.execute(text(
                        f"SELECT * FROM pgstattuple('{tbl_name}')"
                    ))).fetchone()
                    results[key] = {
                        "table_len_mb": round(st[0] / 1024 / 1024),
                        "live_tuple_count": st[1],
                        "live_tuple_mb": round(st[2] / 1024 / 1024),
                        "live_pct": st[3],
                        "dead_tuple_count": st[4],
                        "dead_tuple_mb": round(st[5] / 1024 / 1024),
                        "dead_pct": st[6],
                        "free_space_mb": round(st[7] / 1024 / 1024),
                        "free_pct": st[8],
                    }
                except Exception:
                    await db.rollback()

            if key not in results:
                # Fallback: heap/index sizes + pg_stat estimates
                sizes = (await db.execute(text(
                    f"SELECT pg_relation_size('{tbl_name}'),"
                    f" pg_indexes_size('{tbl_name}'),"
                    f" pg_total_relation_size('{tbl_name}')"
                ))).fetchone()
                stats = (await db.execute(text(
                    "SELECT n_live_tup, n_dead_tup"
                    " FROM pg_stat_user_tables"
                    f" WHERE relname = '{tbl_name}'"
                ))).fetchone()
                results[key] = {
                    "heap_mb": round(sizes[0] / 1024 / 1024),
                    "indexes_mb": round(sizes[1] / 1024 / 1024),
                    "total_mb": round(sizes[2] / 1024 / 1024),
                    "live_tuples_est": stats[0] if stats else None,
                    "dead_tuples_pending": stats[1] if stats else None,
                    "note": "pgstattuple not available. dead_tuples_pending shows only rows "
                            "waiting for next autovacuum — NOT total reusable space. "
                            "Free space (from past autovacuum runs) is invisible without pgstattuple.",
                }

    if detail in ("orphans", "all", "categories"):
        orphan_count = (await db.execute(text(
            "SELECT COUNT(*) FROM futures_odds_snapshots"
            " WHERE outcome_id NOT IN (SELECT id FROM futures_outcomes)"
        ))).scalar()
        results["orphan_snapshots"] = orphan_count

    if detail in ("categories",):
        # Check for remaining crypto or other category data
        cats = (await db.execute(text(
            "SELECT COALESCE(llm_sport_category, 'NULL') as cat,"
            " COUNT(*) as markets,"
            " SUM(CASE WHEN status = 'resolved' THEN 1 ELSE 0 END) as resolved"
            " FROM futures_markets GROUP BY 1 ORDER BY 2 DESC"
        ))).fetchall()
        results["market_categories"] = [
            {"category": r[0], "markets": r[1], "resolved": r[2]}
            for r in cats
        ]

        # Count snapshots for crypto outcomes specifically
        crypto_snaps = (await db.execute(text(
            "SELECT COUNT(*) FROM futures_odds_snapshots"
            " WHERE outcome_id IN ("
            "   SELECT fo.id FROM futures_outcomes fo"
            "   JOIN futures_markets fm ON fo.market_id = fm.id"
            "   WHERE fm.llm_sport_category = 'crypto'"
            ")"
        ))).scalar()
        results["crypto_snapshots_remaining"] = crypto_snaps

    if detail in ("indexes",):
        # Per-table breakdown: heap vs indexes, plus individual index sizes
        table_sizes = (await db.execute(text("""
            SELECT
                relname AS table,
                pg_size_pretty(pg_relation_size(c.oid)) AS heap,
                pg_size_pretty(pg_indexes_size(c.oid)) AS indexes,
                pg_size_pretty(pg_total_relation_size(c.oid)) AS total,
                pg_relation_size(c.oid) AS heap_bytes,
                pg_indexes_size(c.oid) AS idx_bytes,
                pg_total_relation_size(c.oid) AS total_bytes
            FROM pg_class c
            JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'public' AND c.relkind = 'r'
            ORDER BY pg_total_relation_size(c.oid) DESC
            LIMIT 15
        """))).fetchall()
        results["table_sizes"] = [
            {
                "table": r[0], "heap": r[1], "indexes": r[2], "total": r[3],
                "index_pct": round(r[5] / max(r[6], 1) * 100, 1),
            }
            for r in table_sizes
        ]

        # Individual index sizes for the big 3 tables
        idx_details = (await db.execute(text("""
            SELECT
                tablename,
                indexname,
                pg_size_pretty(pg_relation_size(indexname::regclass)) AS size,
                pg_relation_size(indexname::regclass) AS size_bytes
            FROM pg_indexes
            WHERE schemaname = 'public'
              AND tablename IN ('futures_odds_snapshots', 'odds_snapshots', 'win_prob_snapshots')
            ORDER BY pg_relation_size(indexname::regclass) DESC
        """))).fetchall()
        results["index_details"] = [
            {"table": r[0], "index": r[1], "size": r[2], "size_bytes": r[3]}
            for r in idx_details
        ]

        # Duplicate index detection: show full CREATE INDEX statement for each
        dup_check = (await db.execute(text("""
            SELECT indexname, indexdef
            FROM pg_indexes
            WHERE schemaname = 'public'
              AND tablename IN ('futures_odds_snapshots', 'odds_snapshots', 'win_prob_snapshots')
            ORDER BY tablename, indexname
        """))).fetchall()
        results["index_definitions"] = [
            {"name": r[0], "definition": r[1]} for r in dup_check
        ]

        # Summary
        total_idx = sum(r[5] for r in table_sizes)
        total_heap = sum(r[4] for r in table_sizes)
        results["index_summary"] = {
            "total_index_mb": round(total_idx / 1024 / 1024),
            "total_heap_mb": round(total_heap / 1024 / 1024),
            "index_to_heap_ratio": round(total_idx / max(total_heap, 1), 2),
        }

    if detail in ("collapse_estimate",):
        # Sample a few resolved outcomes and measure collapse ratio using
        # window functions (same approach as retention.py).
        # Pick 50 outcomes to keep it fast.
        sample_ids = (await db.execute(text("""
            SELECT fo.id FROM futures_outcomes fo
            JOIN futures_markets fm ON fo.market_id = fm.id
            WHERE fm.status = 'resolved'
            LIMIT 50
        """))).fetchall()
        sample_outcome_ids = [r[0] for r in sample_ids]

        if sample_outcome_ids:
            # Count total rows for these outcomes
            total_rows = (await db.execute(text(
                "SELECT COUNT(*) FROM futures_odds_snapshots"
                " WHERE outcome_id = ANY(:ids)"
            ), {"ids": sample_outcome_ids})).scalar()

            # Count rows that are duplicates of their predecessor
            # (same outcome_id, bookmaker, probability as the previous row)
            dup_count = (await db.execute(text("""
                WITH ordered AS (
                    SELECT id, outcome_id, bookmaker, probability,
                           LAG(probability) OVER (
                               PARTITION BY outcome_id, bookmaker
                               ORDER BY captured_at, id
                           ) AS prev_prob
                    FROM futures_odds_snapshots
                    WHERE outcome_id = ANY(:ids)
                )
                SELECT COUNT(*) FROM ordered
                WHERE probability IS NOT DISTINCT FROM prev_prob
                  AND prev_prob IS NOT NULL
            """), {"ids": sample_outcome_ids})).scalar()

            ratio = dup_count / max(total_rows, 1)
            # Get total resolved snapshots for extrapolation
            total_resolved = (await db.execute(text(
                "SELECT COUNT(*) FROM futures_odds_snapshots"
                " WHERE outcome_id IN ("
                "   SELECT fo.id FROM futures_outcomes fo"
                "   JOIN futures_markets fm ON fo.market_id = fm.id"
                "   WHERE fm.status = 'resolved'"
                ")"
            ))).scalar()

            results["collapse_estimate"] = {
                "sampled_outcomes": len(sample_outcome_ids),
                "sample_total_rows": total_rows,
                "sample_duplicate_rows": dup_count,
                "sample_unique_rows": total_rows - dup_count,
                "dedup_ratio": round(ratio, 3),
                "total_resolved_snapshots": total_resolved,
                "extrapolated_deletable": round(total_resolved * ratio),
                "extrapolated_mb_freed": round(total_resolved * ratio * 144 / 1024 / 1024),
            }

    return results


@router.post("/db/collapse-resolved-futures")
async def collapse_resolved_futures(
    request: Request,
    secret: str = Query("", description="Admin secret"),
    limit: int = Query(10000, description="Number of outcomes to process"),
):
    """
    Queue an aggressive collapse of resolved futures snapshots as a Celery task.
    Uses the same dedup logic as the existing retention system but with a much
    higher outcome limit. Returns immediately with a task ID.
    """
    _check_admin_secret(secret, request=request)

    from app.tasks import turbo_collapse_futures
    task = turbo_collapse_futures.delay(limit=limit)
    return {
        "queued": True,
        "task_id": str(task.id),
        "limit": limit,
        "message": f"Collapse task queued with limit={limit}. "
                   f"Check worker logs for progress.",
    }


@router.post("/db/delete-orphan-futures-snapshots")
async def delete_orphan_futures_snapshots(
    request: Request,
    secret: str = Query("", description="Admin secret"),
    batch_size: int = Query(50000, description="Delete in batches"),
    dry_run: bool = Query(True, description="Preview without deleting"),
    db: AsyncSession = Depends(get_db_rw),
):
    """Delete futures_odds_snapshots with no matching outcome."""
    _check_admin_destructive(secret, request=request)

    if dry_run:
        count_result = (await db.execute(text(
            "SELECT COUNT(*) FROM futures_odds_snapshots"
            " WHERE outcome_id NOT IN (SELECT id FROM futures_outcomes)"
        ))).scalar()
        return {
            "dry_run": True,
            "would_delete": count_result,
            "est_mb_freed": round(count_result * 144 / 1024 / 1024),
        }

    result = await db.execute(text(
        "DELETE FROM futures_odds_snapshots"
        " WHERE id IN ("
        "   SELECT id FROM futures_odds_snapshots"
        "   WHERE outcome_id NOT IN (SELECT id FROM futures_outcomes)"
        "   LIMIT :batch"
        " )"
    ).bindparams(batch=batch_size))
    deleted = result.rowcount
    # futures_chart_cache: deleted rows have no matching FuturesOutcome (nothing left to invalidate)
    await db.commit()

    return {
        "dry_run": False,
        "deleted_this_batch": deleted,
        "done": deleted < batch_size,
    }


@router.post("/db/vacuum")
async def vacuum_table(
    request: Request,
    secret: str = Query("", description="Admin secret"),
    table: str = Query("futures_odds_snapshots", description="Table to vacuum"),
    full: bool = Query(False, description="VACUUM FULL (rewrites table, reclaims disk)"),
    db: AsyncSession = Depends(get_db_rw),
):
    """
    Run VACUUM on a table. VACUUM (regular) marks dead tuples as reusable.
    VACUUM FULL rewrites the table to reclaim disk space but locks the table.
    Requires sufficient free disk space (~equal to table size) for FULL.
    """
    _check_admin_destructive(secret, request=request)

    # Allowlist tables
    allowed = {"futures_odds_snapshots", "odds_snapshots", "win_prob_snapshots",
               "odds_aggregated", "score_snapshots", "espn_snapshots"}
    if table not in allowed:
        raise HTTPException(status_code=400, detail=f"Table must be one of: {allowed}")

    # Get table size before
    size_before = (await db.execute(text(
        f"SELECT pg_size_pretty(pg_total_relation_size('{table}')),"
        f" pg_total_relation_size('{table}')"
    ))).fetchone()

    # VACUUM requires running outside a transaction — use raw asyncpg connection
    import asyncpg
    from app.services.database import DATABASE_URL

    dsn = DATABASE_URL.replace("postgresql+asyncpg://", "postgresql://")
    raw = await asyncpg.connect(dsn)
    try:
        cmd = f"VACUUM FULL {table}" if full else f"VACUUM {table}"
        await raw.execute(cmd)
    finally:
        await raw.close()

    # Get table size after
    size_after = (await db.execute(text(
        f"SELECT pg_size_pretty(pg_total_relation_size('{table}')),"
        f" pg_total_relation_size('{table}')"
    ))).fetchone()

    return {
        "table": table,
        "vacuum_type": "FULL" if full else "regular",
        "size_before": size_before[0],
        "size_after": size_after[0],
        "bytes_freed": size_before[1] - size_after[1],
        "freed_pretty": f"{(size_before[1] - size_after[1]) / 1024 / 1024:.1f} MB",
    }


@router.post("/db/drop-duplicate-index")
async def drop_duplicate_index(
    request: Request,
    secret: str = Query("", description="Admin secret"),
    index_name: str = Query(..., description="Index name to drop"),
    db: AsyncSession = Depends(get_db_rw),
):
    """Drop a duplicate index by name. Only allows dropping known-safe duplicates."""
    _check_admin_destructive(secret, request=request)

    # Verify it exists and get its definition
    idx_info = (await db.execute(text(
        "SELECT tablename, indexdef FROM pg_indexes"
        " WHERE schemaname = 'public' AND indexname = :name"
    ), {"name": index_name})).fetchone()
    if not idx_info:
        raise HTTPException(status_code=404, detail=f"Index '{index_name}' not found")

    # Check for another index on the same table with the same column definition
    # (i.e., confirm it's actually a duplicate before dropping)
    all_indexes = (await db.execute(text(
        "SELECT indexname, indexdef FROM pg_indexes"
        " WHERE schemaname = 'public' AND tablename = :tbl AND indexname != :name"
    ), {"tbl": idx_info[0], "name": index_name})).fetchall()

    # Extract column list from indexdef (everything after USING btree/hash/etc)
    import re
    def extract_cols(indexdef):
        m = re.search(r'USING \w+ \((.+)\)$', indexdef)
        return m.group(1).strip() if m else None

    target_cols = extract_cols(idx_info[1])
    duplicates = [r[0] for r in all_indexes if extract_cols(r[1]) == target_cols]

    if not duplicates:
        raise HTTPException(
            status_code=400,
            detail=f"No duplicate found for '{index_name}' — refusing to drop a unique index"
        )

    # Get size before dropping — cast to regclass via explicit syntax
    idx_size = (await db.execute(text(
        "SELECT pg_size_pretty(pg_relation_size(quote_ident(:name))),"
        " pg_relation_size(quote_ident(:name))",
    ), {"name": index_name})).fetchone()

    # Use safe identifier quoting
    await db.execute(text(f'DROP INDEX "{index_name}"'))
    await db.commit()

    return {
        "dropped": index_name,
        "size_freed": idx_size[0],
        "bytes_freed": idx_size[1],
        "kept_duplicate": duplicates[0],
        "table": idx_info[0],
    }


# =========================================================================
# Data Quality Monitoring
# =========================================================================


@router.get("/data-quality")
async def get_data_quality_report(
    request: Request, secret: str = Query(None),
):
    """Get the latest data quality report (classification + matching health).

    Report is generated daily by the check_data_quality task and cached in Redis.
    Trigger a fresh check with POST /api/admin/data-quality/check.
    """
    _check_admin_secret(secret, request=request, allow_readonly=True)

    import json as _json
    from app.tasks.redis_state import get_redis_client

    try:
        r = get_redis_client()
        raw = r.get("bainluck:data_quality:latest")
        if raw:
            return _json.loads(raw)
        return {"status": "no_data", "message": "No data quality report yet. Run POST /api/admin/data-quality/check to generate one."}
    except Exception as e:
        return {"status": "error", "message": str(e)}


@router.get("/polymarket/stale-open")
async def polymarket_stale_open(
    request: Request,
    secret: str = Query(None),
    db: AsyncSession = Depends(get_db),
):
    """The #2637 needle: finished-looking Polymarket markets still carried open.

    The resolved-status sync could only ever reach 2021 — Gamma caps ``offset``
    at 2000 and serves closed events oldest-first — so 32,090 markets across
    22,092 events sat ``open`` while finished, some since 2020, and nothing in
    the product could say so. This endpoint is the instrument that stops the
    class hiding again: one number, readable on demand, in the same units the
    bug was filed in.

    ``stale_open`` is #2637's verbatim predicate, kept verbatim so the series
    stays comparable to the 31,462 it was filed against. It carries no "but
    these ones are fine" subtraction, and the first attempt at one is why: of
    the stuck rows behind events **Gamma itself reports closed**, 71% carry a
    future ``resolution_date`` (265 of 371, measured 2026-09-02), so excusing
    those would have hidden most of the defect. Only the venue can tell an open
    market from a finished one, and that answer costs an HTTP call — so it comes
    from ``last_sync``, the sync's own last run, rather than from a SQL census
    pretending to derive it.

    Read the two together: ``stale_open`` should fall and keep falling, and
    ``last_sync`` says whether the most recent sweep saw a population that was
    genuinely still trading or simply failed to reach it.
    """
    _check_admin_secret(secret, request=request)

    import json as _json

    from app.tasks.redis_state import get_redis_client
    from app.utils.polymarket_settlement_scan import (
        STALE_OPEN_AGE_HOURS,
        STALE_OPEN_CENSUS_SQL,
        SYNC_SUMMARY_KEY,
        StaleOpenCensus,
    )

    row = (
        await db.execute(
            text(STALE_OPEN_CENSUS_SQL), {"stale_hours": STALE_OPEN_AGE_HOURS}
        )
    ).one()

    census = StaleOpenCensus(
        stale_open=row[0] or 0,
        distinct_events=row[1] or 0,
        unaddressable=row[2] or 0,
        oldest_commence=row[3],
    )

    # A missing summary is reported as such, never as an empty run — "the sync
    # has not reported" and "the sync reported nothing to do" are different
    # facts (gotcha #53).
    last_sync = None
    try:
        raw = get_redis_client().get(SYNC_SUMMARY_KEY)
        if raw:
            last_sync = _json.loads(raw)
    except Exception:  # a dead cache must not take the census with it
        # The DISTINCTION is what matters here, not the exception text: "the
        # sync has not reported" and "the cache could not be read" are
        # different facts and the caller must be able to tell them apart. The
        # detail goes to the log, never into the response — returning
        # `str(exc)` put a stack-trace-derived string on an HTTP body (CodeQL:
        # information exposure through an exception).
        logger.exception("stale-open needle: SYNC_SUMMARY_KEY read failed")
        last_sync = {"error": "cache_unavailable"}

    return {
        "stale_open": census.stale_open,
        "distinct_events": census.distinct_events,
        "unaddressable": census.unaddressable,
        "oldest_commence": census.oldest_commence,
        "stale_after_hours": STALE_OPEN_AGE_HOURS,
        "last_sync": last_sync,
        "issue": 2637,
    }


@router.post("/data-quality/check")
async def trigger_data_quality_check(
    request: Request, secret: str = Query(None),
):
    """Trigger an immediate data quality check (runs inline, not queued)."""
    _check_admin_secret(secret, request=request)

    from app.tasks.data_quality import _check_data_quality

    report = await _check_data_quality()
    return report


@router.get("/audit")
async def run_audit(
    request: Request, secret: str = Query(None),
    grid: str = Query("mlb", description="Grid to audit: nba, nhl, mlb, golf"),
    skip_event: bool = Query(False, description="Skip event detail audit"),
    skip_grid: bool = Query(False, description="Skip grid audit"),
):
    """Run the page health audit and return JSON results.

    Executes the audit_matching_quality.py script with --json --skip-llm
    and returns the structured report for dashboard display.
    """
    _check_admin_secret(secret, request=request)

    import asyncio
    import json as json_mod

    cmd = [
        sys.executable, os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "scripts", "audit_matching_quality.py"),
        "--json", "--skip-llm", "--grid", grid,
    ]
    if skip_event:
        cmd.append("--skip-event")
    if skip_grid:
        cmd.append("--skip-grid")

    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env={**os.environ, "PYTHONPATH": "."},
        )
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=60)

        if proc.returncode != 0:
            return {
                "status": "error",
                "returncode": proc.returncode,
                "stderr": stderr.decode()[-500:],
            }

        # Script prints debug lines before JSON — extract the JSON block
        output = stdout.decode()
        json_start = output.find("{")
        if json_start == -1:
            return {"status": "error", "error": "No JSON in output", "raw": output[-500:]}
        return json_mod.loads(output[json_start:])

    except asyncio.TimeoutError:
        return {"status": "error", "error": "Audit timed out after 60s"}
    except Exception as exc:
        return {"status": "error", "error": str(exc)[:500]}


async def _compute_audit_all_grids() -> dict:
    """Run the matching-quality audit across all grids and return combined results.

    Extracted from the route (L2-90) so the precompute task and the route's
    cold-cache fallback share one implementation. This spawns the audit script
    subprocess four times (nba, nhl, mlb, golf) — the ~25s cost that was 503ing
    the endpoint at the 30s router limit under load.
    """
    import asyncio
    import json as json_mod
    from datetime import datetime, timezone

    grids = ["nba", "nhl", "mlb", "golf"]
    results = {}

    for grid in grids:
        cmd = [
            sys.executable, os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "scripts", "audit_matching_quality.py"),
            "--json", "--skip-llm", "--skip-event", "--grid", grid,
        ]
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env={**os.environ, "PYTHONPATH": "."},
            )
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=60)

            if proc.returncode == 0:
                output = stdout.decode()
                json_start = output.find("{")
                if json_start >= 0:
                    results[grid] = json_mod.loads(output[json_start:])
                else:
                    results[grid] = {"status": "error", "error": "No JSON"}
            else:
                results[grid] = {"status": "error", "stderr": stderr.decode()[-200:]}
        except Exception as exc:
            results[grid] = {"status": "error", "error": str(exc)[:200]}

    # Summary row
    scores = {
        g: r.get("health_score", "?")
        for g, r in results.items()
        if isinstance(r.get("health_score"), int)
    }

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "scores": scores,
        "avg_score": round(sum(scores.values()) / len(scores)) if scores else None,
        "grids": results,
    }


@router.get("/audit/all")
async def run_audit_all_grids(
    request: Request,
    secret: str = Query(None),
    bust: int = Query(0, include_in_schema=False),
):
    """Run audit across all grids — served from the L2-90 async cache.

    The four-subprocess compute (~25s) was 503ing at the 30s router limit under
    load. The ``precompute_admin_audit_all`` beat keeps a Redis snapshot warm;
    a cold cache or ``?bust=1`` falls back to computing inline and rewarms it.
    """
    _check_admin_secret(secret, request=request)

    import json as _json

    if not bust:
        try:
            from app.tasks.redis_state import get_redis_client
            cached = get_redis_client().get("bainluck:admin:audit_all")
            if cached:
                return _json.loads(cached)
        except Exception:
            pass

    payload = await _compute_audit_all_grids()
    try:
        from app.tasks.redis_state import get_redis_client
        get_redis_client().set(
            "bainluck:admin:audit_all", _json.dumps(payload), ex=3600
        )
    except Exception:
        pass
    return payload


@router.get("/debug/golf-markets")
async def debug_golf_markets(
    request: Request, secret: str = Query(None),
    db: AsyncSession = Depends(get_db),
):
    """List all golf markets from Kalshi/Polymarket/Odds API in the DB.

    Shows market names, sources, outcome counts, and probabilities
    to diagnose tournament matching issues in the golf grid.
    """
    _check_admin_secret(secret, request=request)

    stmt = (
        select(FuturesMarket)
        .where(
            or_(
                FuturesMarket.llm_sport_category == "golf",
                FuturesMarket.external_id.ilike("golf_%"),
            ),
            FuturesMarket.status != "resolved",
            FuturesMarket.source != "datagolf",
        )
        .options(selectinload(FuturesMarket.outcomes))
        .order_by(FuturesMarket.source, FuturesMarket.name)
    )
    result = await db.execute(stmt)
    markets = result.scalars().unique().all()

    market_list = []
    for m in markets:
        outcomes = sorted(
            m.outcomes,
            key=lambda o: float(o.current_probability or 0),
            reverse=True,
        )
        top_outcomes = [
            {
                "name": o.name,
                "probability": float(o.current_probability) if o.current_probability else None,
                "yes_bid": float(o.current_yes_bid) if o.current_yes_bid else None,
                "yes_ask": float(o.current_yes_ask) if o.current_yes_ask else None,
            }
            for o in outcomes[:5]
        ]
        prob_sum = sum(
            float(o.current_probability)
            for o in outcomes
            if o.current_probability
        )
        market_list.append({
            "id": m.id,
            "source": m.source,
            "name": m.name,
            "external_id": m.external_id[:80] if m.external_id else None,
            "category": m.category,
            "market_tier": m.market_tier,
            "mutually_exclusive": m.mutually_exclusive,
            "outcome_count": len(outcomes),
            "prob_sum": round(prob_sum, 3),
            "top_outcomes": top_outcomes,
        })

    return {
        "total_markets": len(market_list),
        "by_source": {
            src: sum(1 for m in market_list if m["source"] == src)
            for src in sorted(set(m["source"] for m in market_list))
        },
        "markets": market_list,
    }


@router.post("/events/backfill-completed-at")
async def backfill_completed_at(
    request: Request, secret: str = Query(None),
    limit: int = Query(5000),
    db: AsyncSession = Depends(get_db_rw),
):
    """Backfill completed_at for historical events using authoritative sources.

    Priority: statpal_end_time > last ESPN snapshot > last stat_model snapshot.
    """
    _check_admin_secret(secret, request=request)

    from app.models.models import Event, ESPNSnapshot, WinProbSnapshot

    result = await db.execute(
        select(Event)
        .where(
            Event.status.in_(["completed", "closed"]),
            Event.completed_at.is_(None),
        )
        .order_by(Event.commence_time.desc())
        .limit(limit)
    )
    events = result.scalars().all()

    stats = {"total": len(events), "from_statpal": 0, "from_espn": 0, "from_stat_model": 0, "unfilled": 0}

    for event in events:
        completed_at = None

        # Priority 1: statpal_end_time (definitive)
        if event.statpal_end_time:
            completed_at = event.statpal_end_time
            stats["from_statpal"] += 1

        # Priority 2: last ESPN snapshot
        if not completed_at:
            espn_result = await db.execute(
                select(ESPNSnapshot.captured_at)
                .where(ESPNSnapshot.event_id == event.id)
                .order_by(ESPNSnapshot.captured_at.desc())
                .limit(1)
            )
            last_espn = espn_result.scalar_one_or_none()
            if last_espn:
                completed_at = last_espn
                stats["from_espn"] += 1

        # Priority 3: last stat_model win_prob_snapshot
        if not completed_at:
            wp_result = await db.execute(
                select(WinProbSnapshot.captured_at)
                .where(
                    WinProbSnapshot.event_id == event.id,
                    WinProbSnapshot.source == "stat_model",
                )
                .order_by(WinProbSnapshot.captured_at.desc())
                .limit(1)
            )
            last_sm = wp_result.scalar_one_or_none()
            if last_sm:
                completed_at = last_sm
                stats["from_stat_model"] += 1

        if completed_at:
            await db.execute(
                Event.__table__.update()
                .where(Event.id == event.id)
                .values(completed_at=completed_at)
            )
        else:
            stats["unfilled"] += 1

    await db.commit()
    return stats


# =============================================================================
# Bug Report Inbox (Rage Shake)
# =============================================================================


#: The ``/calibration-data`` audit population, hoisted to a module constant so the
#: #2098 source-scope guard can EXECUTE the production string rather than a copy of
#: it (``tests/integration/test_calibration_mode_price_source_scope_peers_pg.py``).
#: A guard that re-types the SQL it is guarding cannot see the original regress —
#: which is the whole reason this chain drifted out of step with the producer.
#: ``backend/scripts/audit_golf_hockey_calibration.py`` already carried its copy as a
#: module constant for the same reason; this one now matches.
_CALIBRATION_AUDIT_POPULATION_SQL = """
        WITH market_info AS (
            SELECT fm.id AS market_id, fm.source, fm.event_id, fm.group_id,
                fm.commence_time,
                COALESCE(fm.llm_sport_category, 'uncategorized') AS category,
                fm.mutually_exclusive
            FROM futures_markets fm
            WHERE fm.status = 'resolved'
        ),
        group_sizes AS (
            SELECT group_id, source, COUNT(*) AS group_size
            FROM market_info
            WHERE group_id IS NOT NULL
            GROUP BY group_id, source
        ),
        event_sizes AS (
            SELECT event_id, source, COUNT(*) AS event_size
            FROM market_info
            WHERE event_id IS NOT NULL
            GROUP BY event_id, source
        ),
        virtual_market AS (
            SELECT
                mi.market_id, mi.source, mi.category, mi.event_id,
                CASE WHEN gs.group_size >= 3
                     THEN 'g:' || mi.group_id
                     WHEN es.event_size >= 3
                     THEN 'e:' || mi.event_id::text
                     ELSE 'm:' || mi.market_id::text
                END AS vm_id,
                COALESCE(gs.group_size >= 3, false)
                  OR COALESCE(es.event_size >= 3, false) AS is_grouped,
                mi.mutually_exclusive
            FROM market_info mi
            LEFT JOIN group_sizes gs
              ON gs.group_id = mi.group_id AND gs.source = mi.source
            LEFT JOIN event_sizes es
              ON es.event_id = mi.event_id AND es.source = mi.source
        ),
        -- Compute resolution quality per virtual market
        vm_stats AS (
            SELECT
                vm.vm_id, vm.source, vm.category, vm.is_grouped,
                vm.mutually_exclusive,
                COUNT(DISTINCT vm.market_id) AS market_count,
                COUNT(*) AS total_outcomes,
                COUNT(*) FILTER (WHERE fo.current_probability >= 0.95) AS near_one,
                COUNT(*) FILTER (WHERE fo.current_probability <= 0.05) AS near_zero,
                COUNT(*) FILTER (WHERE fo.opening_probability IS NOT NULL
                                  AND fo.opening_probability > 0
                                  AND fo.opening_probability < 1) AS eligible
            FROM virtual_market vm
            JOIN futures_outcomes fo ON fo.market_id = vm.market_id
            GROUP BY vm.vm_id, vm.source, vm.category, vm.is_grouped,
                     vm.mutually_exclusive
        ),
        clean_vms AS (
            SELECT * FROM vm_stats
            WHERE eligible >= 1
              AND (near_one + near_zero) >= total_outcomes * 0.8
              AND near_one >= 1
        ),
        -- Determine which virtual markets are multi-outcome (keep all outcomes)
        -- vs binary/threshold (keep one outcome)
        ranked_outcomes AS (
            SELECT
                COALESCE(fo.calibration_probability, fo.opening_probability) AS adj_opening_probability,
                (fo.current_probability >= 0.95) AS is_winner,
                cv.vm_id, cv.source, cv.category,
                cv.eligible, cv.is_grouped,
                cv.is_grouped AS is_multi,
                ROW_NUMBER() OVER (
                    PARTITION BY cv.vm_id
                    ORDER BY ABS(fo.opening_probability - 0.5)
                ) AS rn
            FROM futures_outcomes fo
            JOIN virtual_market vm ON vm.market_id = fo.market_id
            JOIN clean_vms cv ON cv.vm_id = vm.vm_id AND cv.source = vm.source
            WHERE fo.opening_probability IS NOT NULL
              AND fo.opening_probability > 0 AND fo.opening_probability < 1
              AND fo.current_probability IS NOT NULL
              AND (fo.current_probability >= 0.95 OR fo.current_probability <= 0.05)
              -- Outcomes without trading activity have opening_probability
              -- set to NULL by the backfill task, so the IS NOT NULL filter
              -- above naturally excludes them.
        ),
        -- #2098 / RULING 125 — the mode is a fact about ONE SOURCE's legs, so it
        -- may only delete THAT source's legs.
        --
        -- `vm_id` above is source-blind on its `e:` arm (`'e:' || mi.event_id`),
        -- while `event_sizes` counts per `(event_id, source)`. So two sources
        -- each carrying >=3 resolved markets on one event are handed the SAME
        -- vm_id. Every neighbouring aggregate in this very chain is
        -- source-scoped on purpose — `group_sizes`/`event_sizes` GROUP BY
        -- `(x, source)`, `virtual_market` joins `AND gs.source = mi.source`,
        -- `vm_stats` GROUPs BY `vm.source`, and `clean_vms` is joined at line 1684
        -- on `cv.vm_id = vm.vm_id AND cv.source = vm.source`. These two were the
        -- exception, and the exception was the defect: a modal price detected
        -- among one source's legs DELETED the other source's legs sitting at the
        -- same price.
        --
        -- Fixed in the producer by CAL-P090 (`precompute_calibration.py`
        -- `_calibration_population_ctes`); this is the same three-line fix at
        -- the second of its three sites, so this endpoint stops disagreeing
        -- with the population it exists to audit. Three lines, not two —
        -- `mode_prices` must also PROJECT `source`, or the join conjunct has
        -- nothing to join on.
        --
        -- Guarded against a real Postgres by
        -- `tests/integration/test_calibration_mode_price_source_scope_peers_pg.py`,
        -- two-armed: it also EXECUTES the reverted SQL and asserts the
        -- suppression comes back.
        mode_prices AS (
            SELECT vm_id, source, adj_opening_probability AS mode_price
            FROM ranked_outcomes
            WHERE is_multi AND eligible >= 3
            GROUP BY vm_id, source, adj_opening_probability, eligible
            HAVING COUNT(*) > GREATEST(eligible * 0.5, 2)
        ),
        deduped AS (
            SELECT ro.* FROM ranked_outcomes ro
            LEFT JOIN mode_prices mp
              ON mp.vm_id = ro.vm_id
              AND mp.source = ro.source
              AND mp.mode_price = ro.adj_opening_probability
            WHERE
                CASE
                    WHEN ro.is_multi
                        THEN ro.adj_opening_probability > 0.005
                         AND ro.adj_opening_probability < 0.98
                         AND mp.vm_id IS NULL
                    ELSE ro.rn = 1
                END
        ),
        bucketed AS (
            SELECT *, LEAST(FLOOR(adj_opening_probability * 10)::int, 9) AS bucket_idx
            FROM deduped
        )
        SELECT bucket_idx, source, category,
            COUNT(*) AS n,
            SUM(CASE WHEN is_winner THEN 1 ELSE 0 END) AS winners,
            AVG(adj_opening_probability) AS avg_prob,
            SUM(adj_opening_probability::float) AS sum_prob,
            SUM((adj_opening_probability::float - CASE WHEN is_winner THEN 1.0 ELSE 0.0 END)^2) AS sum_sq_err
        FROM bucketed
        GROUP BY bucket_idx, source, category
        ORDER BY bucket_idx, source, category
"""


@router.get("/calibration-data")
async def calibration_data(
    request: Request, secret: str = Query(None),
    db: AsyncSession = Depends(get_db),
):
    """Return pre-aggregated calibration buckets for resolved prediction markets."""
    _check_admin_secret(secret, request=request)

    # Calibration methodology (auditable, no ad-hoc exclusions):
    #
    # Step 1: Reconstruct "virtual markets" from the physical market structure.
    #   - A Kalshi championship market with 20 outcomes = 1 virtual market (20 outcomes)
    #   - A Polymarket "Who wins?" event with 10 binary sub-markets sharing a
    #     group_id = 1 virtual market (10 outcomes). This is structurally identical
    #     to a championship market but stored differently.
    #   - A Kalshi binary game market (1 outcome) = 1 virtual market (1 outcome)
    #   - A Kalshi threshold market (10 outcomes, non-ME) = 1 virtual market
    #     but only the most informative outcome (closest to 50%) is used
    #
    # Step 2: Clean resolution filter — only include virtual markets where 80%+
    #   of outcomes resolved to near-0 or near-1.
    #
    # Step 3: For large virtual markets (20+ outcomes), filter inverted Kalshi
    #   field prices (opening_probability > 0.90 that should be 1 - opening).
    sql = text(_CALIBRATION_AUDIT_POPULATION_SQL)

    result = await db.execute(sql)
    rows = result.all()

    # --- Odds API / Events data (ground truth from scores) ---
    # Each completed event with opening odds produces 2 data points:
    # home team (opening_home_probability, won if home_score > away_score)
    # away team (opening_away_probability, won if away_score > home_score)
    # Excludes draws (home_score = away_score) since those are ambiguous.
    events_sql = text("""
        SELECT
            LEAST(FLOOR(prob * 10)::int, 9) AS bucket_idx,
            'odds_api' AS source,
            s.key AS category,
            COUNT(*) AS n,
            SUM(CASE WHEN won THEN 1 ELSE 0 END) AS winners,
            AVG(prob) AS avg_prob,
            SUM(prob::float) AS sum_prob,
            SUM((prob::float - CASE WHEN won THEN 1.0 ELSE 0.0 END)^2) AS sum_sq_err
        FROM (
            SELECT opening_home_probability AS prob,
                   (home_score > away_score) AS won,
                   sport_id
            FROM events
            WHERE status IN ('completed', 'closed')
              AND opening_home_probability IS NOT NULL
              AND opening_home_probability > 0
              AND opening_home_probability < 1
              AND home_score IS NOT NULL
              AND away_score IS NOT NULL
              AND home_score != away_score
            UNION ALL
            SELECT opening_away_probability AS prob,
                   (away_score > home_score) AS won,
                   sport_id
            FROM events
            WHERE status IN ('completed', 'closed')
              AND opening_away_probability IS NOT NULL
              AND opening_away_probability > 0
              AND opening_away_probability < 1
              AND home_score IS NOT NULL
              AND away_score IS NOT NULL
              AND home_score != away_score
        ) outcomes
        JOIN sports s ON s.id = outcomes.sport_id
        GROUP BY bucket_idx, s.key
        ORDER BY bucket_idx, s.key
    """)
    events_result = await db.execute(events_sql)
    events_rows = events_result.all()

    # Merge futures + events rows
    all_rows = list(rows) + list(events_rows)

    total_markets_result = await db.execute(
        select(func.count()).select_from(FuturesMarket).where(FuturesMarket.status == "resolved")
    )
    total_markets = total_markets_result.scalar()

    events_count_result = await db.execute(
        text("SELECT COUNT(*) FROM events WHERE status IN ('completed', 'closed') AND opening_home_probability IS NOT NULL AND home_score IS NOT NULL AND away_score IS NOT NULL AND home_score != away_score")
    )
    total_events = events_count_result.scalar()

    total_outcomes = sum(r.n for r in all_rows)
    total_winners = sum(r.winners for r in all_rows)

    return {
        "buckets": [
            {
                "bucket_idx": r.bucket_idx, "source": r.source, "category": r.category,
                "n": r.n, "winners": r.winners,
                "avg_prob": round(float(r.avg_prob), 4),
                "sum_prob": round(float(r.sum_prob), 4),
                "sum_sq_err": round(float(r.sum_sq_err), 4),
            }
            for r in all_rows
        ],
        "total_markets": total_markets,
        "total_events": total_events,
        "total_outcomes": total_outcomes,
        "total_winners": total_winners,
    }


@router.post("/backfill-winners")
async def trigger_backfill_winners(
    request: Request, secret: str = Query(None),
    dry_run: bool = Query(False, description="Log what would change without writing"),
    limit: int = Query(2000, description="Max Kalshi events to process"),
):
    """Trigger the is_winner backfill task."""
    _check_admin_secret(secret, request=request)
    from app.tasks import celery_app
    result = _safe_send_task(
        "app.tasks.backfill_winners",
        kwargs={"dry_run": dry_run, "limit": limit},
        queue="background",
    )
    return {"status": "queued", "task_id": result.id, "dry_run": dry_run, "limit": limit}


@router.post("/backfill-kalshi-settled")
async def trigger_backfill_kalshi_settled(
    request: Request, secret: str = Query(None),
    limit: int = Query(5000, description="Max snapshots to backfill this run"),
    only_series: list[str] | None = Query(
        None,
        description=(
            "Optional Kalshi series prefixes to pin the scan to, repeatable "
            "(e.g. only_series=KXATP&only_series=KXATPWTA). Bypasses the #230 "
            "boost cap and the rotating cursor so an already-concluded event "
            "settles now instead of waiting out the rotation. Omit it and the "
            "scan is the scheduled full sweep, unchanged."
        ),
    ),
):
    """Trigger the Kalshi settled-events backfill task (status/is_winner/cal_prob
    capture from the settled-events API). #969: bounded by an inner deadline so it
    stays under its 900s soft limit. Use to fast-loop verify, not the 6h cron.

    #227 Item 2: the task has always accepted ``only_series``; this route did not
    pass it, so the targeted trigger was unreachable from the API and a starved
    series needed an attended ``heroku run`` one-off."""
    _check_admin_secret(secret, request=request)
    from app.tasks import celery_app
    # Drop blanks so `?only_series=` cannot become a targeting request; an
    # all-blank value degrades to the scheduled full sweep rather than to a
    # scan pinned on nothing.
    _series = [s.strip() for s in (only_series or []) if s and s.strip()]
    kwargs: dict = {"limit": limit}
    if _series:
        kwargs["only_series"] = _series
    result = _safe_send_task(
        "app.tasks.backfill_kalshi_settled",
        kwargs=kwargs,
        queue="background",
    )
    return {
        "status": "queued", "task_id": result.id, "limit": limit,
        "only_series": _series or None,
    }


@router.post("/calibration/recompute")
async def trigger_calibration_recompute(request: Request, secret: str = Query(None)):
    """Force recompute the public calibration cache."""
    _check_admin_secret(secret, request=request)
    # Route to the dedicated heavy-compute worker (#224) — same lane as the beat.
    # Broker hiccups surface as a retryable 503, never an opaque 500 (#255 Item 3).
    result = _safe_send_task("app.tasks.precompute_calibration_main", queue="heavy")
    return {"status": "queued", "task_id": result.id}


@router.post("/calibration/time-horizon/recompute")
async def trigger_time_horizon_calibration(request: Request, secret: str = Query(None)):
    """Force recompute the time-horizon calibration cache.

    #224/#225 Item 0: the time_horizon task is a 600s-class grinder that runs on
    the dedicated heavy worker via the 6h beat, but there was no manual trigger to
    exercise it on demand (it was unexercised since the #224 deploy). Route to the
    same heavy lane as the beat so manual and scheduled paths agree (#224 pattern).
    """
    _check_admin_secret(secret, request=request)
    result = _safe_send_task(
        "app.tasks.compute_time_horizon_calibration", queue="heavy"
    )
    return {"status": "queued", "task_id": result.id}


@router.post("/backfill-volume-direct")
async def backfill_volume_direct(
    request: Request, secret: str = Query(None),
    series: str = Query("KXNHLGOAL"),
    db: AsyncSession = Depends(get_db_rw),
):
    """Directly populate volume for one series — runs in-request, no Celery."""
    _check_admin_secret(secret, request=request)
    try:
        from app.services.kalshi_api import KalshiAPIService
        svc = KalshiAPIService()
        total_tickers = 0
        total_updated = 0
        total_pages = 0
        cursor = None
        for page in range(50):
            events, cursor = await svc.get_events(
                status="settled", series_ticker=series,
                with_nested_markets=True, limit=200, cursor=cursor,
            )
            if not events:
                break
            total_pages += 1
            tickers = []
            volumes = []
            for ev in events:
                for mkt in (ev.get("markets") or []):
                    tk = mkt.get("ticker", "")
                    vol = mkt.get("volume_fp")
                    if tk and vol is not None:
                        tickers.append(tk)
                        volumes.append(int(float(vol)))
            total_tickers += len(tickers)
            if tickers:
                r = await db.execute(text("""
                    UPDATE futures_outcomes fo
                    SET volume = v.vol
                    FROM unnest(CAST(:tickers AS text[]), CAST(:volumes AS int[])) AS v(tk, vol)
                    WHERE fo.external_id = v.tk
                """), {"tickers": tickers, "volumes": volumes})
                total_updated += r.rowcount
                await db.commit()
            if not cursor:
                break
        await svc.close()
        return {"series": series, "pages": total_pages,
                "tickers": total_tickers, "updated": total_updated}
    except Exception as e:
        return {"error": str(e), "type": type(e).__name__}


@router.post("/backfill-volume")
async def trigger_volume_backfill(request: Request, secret: str = Query(None)):
    """Fast volume-only backfill — skips all phases except volume writes."""
    _check_admin_secret(secret, request=request)
    from app.tasks import celery_app
    # backfills stay on background (#224 — heavy is the calibration lane only).
    result = _safe_send_task("app.tasks.backfill_kalshi_volume", queue="background")
    return {"status": "queued", "task_id": result.id}


@router.post("/backfill-trades")
async def trigger_trade_history_backfill(
    request: Request, secret: str = Query(None),
    limit: int = Query(500),
):
    """Backfill snapshots from Kalshi trade history for outcomes missing cal_prob."""
    _check_admin_secret(secret, request=request)
    from app.tasks import celery_app
    result = _safe_send_task(
        "app.tasks.backfill_kalshi_trades",
        kwargs={"limit": limit},
        queue="background",
    )
    return {"status": "queued", "task_id": result.id, "limit": limit}


@router.post("/backfill-candlestick")
async def trigger_candlestick_backfill(
    request: Request, secret: str = Query(None),
    limit: int = Query(500),
):
    """Backfill hourly snapshots from Kalshi candlestick API for sparse outcomes."""
    _check_admin_secret(secret, request=request)
    from app.tasks import celery_app
    result = _safe_send_task(
        "app.tasks.backfill_kalshi_candlestick",
        kwargs={"limit": limit},
        queue="background",
    )
    return {"status": "queued", "task_id": result.id, "limit": limit}


@router.post("/backfill-winners/score-resolution")
async def trigger_score_resolution(
    request: Request, secret: str = Query(None),
):
    """Run ONLY the score-based resolution phases (Phase 1a).

    Tests the fix for pass2_guess re-resolution. Returns counts of
    resolved moneyline, spread, total, player prop, and period prop
    markets.
    """
    _check_admin_secret(secret, request=request)

    from app.tasks.backfill_winners import (
        _resolve_kalshi_from_scores,
        _resolve_kalshi_spread_total_from_scores,
        _resolve_kalshi_player_props_from_boxscore,
        _resolve_kalshi_period_props,
        _resolve_polymarket_total_from_scores,
    )
    from app.tasks.base import get_task_session

    # Re-null misresolved non-moneyline outcomes first (#755)
    repair_stats = {"nulled": 0, "errors": []}
    try:
        async with get_task_session() as session:
            r = await session.execute(text("""
                UPDATE futures_outcomes fo
                SET is_winner = NULL, resolution_source = NULL
                FROM futures_markets fm
                WHERE fo.market_id = fm.id
                  AND fm.source = 'kalshi'
                  AND fo.resolution_source = 'game_score'
                  AND fm.external_id ~* '(teamtotal|spread|pts|reb|ast|3pt|blk|stl|hrr|hit|tb|ks|1hwinner|2hwinner|1htotal|2htotal|1hspread|mention|rfi|f5)'
            """))
            repair_stats["nulled"] = r.rowcount
            await session.commit()
    except Exception as e:
        repair_stats["errors"].append(str(e))

    # LAT-P154: the two resolvers run the SAME candidate statement (46 s each
    # measured on production); share one execution of it.
    _game_scan: dict = {}
    score_stats = await _resolve_kalshi_from_scores(scan_out=_game_scan)
    spread_total_stats = await _resolve_kalshi_spread_total_from_scores(
        scan_in=_game_scan
    )
    _game_scan.clear()
    # #140: grade ungraded Polymarket full-game Over/Under from linked scores.
    poly_total_stats = await _resolve_polymarket_total_from_scores()
    player_prop_stats = await _resolve_kalshi_player_props_from_boxscore()
    period_prop_stats = await _resolve_kalshi_period_props()

    # Phase 2b: upgrade pass2_guess LOSERS → clean_resolution
    upgrade_stats = {"upgraded": 0, "errors": []}
    try:
        async with get_task_session() as session:
            r = await session.execute(text("""
                UPDATE futures_outcomes fo
                SET resolution_source = 'clean_resolution'
                FROM futures_markets fm
                WHERE fo.market_id = fm.id
                  AND fm.status = 'resolved'
                  AND fo.resolution_source = 'pass2_guess'
                  AND fo.is_winner = false
                  AND fo.current_probability <= 0.05
            """))
            upgrade_stats["upgraded"] = r.rowcount
            await session.commit()
    except Exception as e:
        upgrade_stats["errors"].append(str(e))

    return {
        "ml_repair": repair_stats,
        "guess_upgrade": upgrade_stats,
        "score_resolution": score_stats,
        "spread_total_resolution": spread_total_stats,
        "polymarket_total_resolution": poly_total_stats,
        "player_props": player_prop_stats,
        "period_props": period_prop_stats,
    }


@router.post("/backfill-winners/kalshi-markets")
async def trigger_kalshi_markets_backfill(
    request: Request, secret: str = Query(None),
    limit: int = Query(10000),
):
    """Resolve Kalshi winners via the markets API (not events API).

    Much faster for old events where the per-event API returns empty
    markets. Pages through GET /markets?status=settled with cursor
    persistence, 1000 markets/page.
    """
    _check_admin_secret(secret, request=request)
    from app.tasks.backfill_winners import _backfill_kalshi_winners_via_markets
    stats = await _backfill_kalshi_winners_via_markets(limit=limit)
    return stats


@router.post("/backfill-winners/kalshi-targeted")
async def trigger_kalshi_targeted(
    request: Request, secret: str = Query(None),
    limit: int = Query(200),
):
    """Look up specific event tickers that need resolution via markets API.

    O(events needing work) not O(all settled events). Queries DB for
    event tickers with pass2_guess outcomes, then GET /markets?event_ticker=X
    for each to get the result field.
    """
    _check_admin_secret(secret, request=request)
    from app.tasks.backfill_winners import _backfill_kalshi_winners_targeted
    stats = await _backfill_kalshi_winners_targeted(limit=limit)
    return stats


@router.post("/backfill-winners/gap-creation")
async def trigger_settled_gap_creation(
    request: Request, secret: str = Query(None),
    limit: int = Query(1500),
    series: str = Query(None),
):
    """Create Kalshi markets that opened+settled without ever being ingested.

    #173/#1024: the beat runs this on a 120-series rotation every 6h. This rail
    lets ops pin the scan to specific series (comma-separated, e.g.
    ``?series=KXUFCFIGHT,KXBOXING``) to recover an already-settled card NOW —
    the combat-sports fix's companion to the live rescue-net addition. Idempotent
    (ON CONFLICT DO NOTHING); safe to re-run.
    """
    _check_admin_secret(secret, request=request)
    from app.tasks.kalshi import _backfill_settled_gap_creation
    only = [s for s in (series or "").split(",") if s.strip()] or None
    stats = await _backfill_settled_gap_creation(limit=limit, only_series=only)
    return stats


@router.post("/test-ticker-linking")
async def test_ticker_linking(
    request: Request, secret: str = Query(None),
    limit: int = Query(20),
    db: AsyncSession = Depends(get_db),
):
    """Test name-based event linking for unlinked Kalshi markets."""
    _check_admin_secret(secret, request=request)
    from app.utils.prediction_market_matching import extract_game_date_from_ticker
    from datetime import timedelta
    import re

    _MATCHUP_RE = re.compile(r'^(.+?)\s+(?:at|vs\.?|v)\s+(.+?)(?:\s*:\s*.+)?$', re.IGNORECASE)

    r = await db.execute(text("""
        SELECT fm.id, fm.external_id, fm.name
        FROM futures_markets fm
        WHERE fm.source = 'kalshi' AND fm.event_id IS NULL
          AND fm.name LIKE '%at%:%'
          AND EXISTS (SELECT 1 FROM futures_outcomes fo WHERE fo.market_id = fm.id AND fo.resolution_source = 'pass2_guess')
        ORDER BY random() LIMIT :lim
    """), {"lim": limit})
    markets = r.all()

    results = []
    for mkt in markets:
        game_date = extract_game_date_from_ticker(mkt.external_id)
        m = _MATCHUP_RE.match(mkt.name or "")
        if not game_date or not m:
            results.append({"name": (mkt.name or "")[:50], "parsed": False})
            continue

        team_a, team_b = m.group(1).strip(), m.group(2).strip()
        match = await db.execute(text("""
            SELECT e.id, e.home_team_name, e.away_team_name, e.home_score, e.away_score
            FROM events e
            WHERE e.commence_time BETWEEN :s AND :e
              AND e.status IN ('completed', 'closed')
              AND (
                  (LOWER(e.home_team_name) LIKE :ta AND LOWER(e.away_team_name) LIKE :tb)
                  OR (LOWER(e.home_team_name) LIKE :tb AND LOWER(e.away_team_name) LIKE :ta)
              )
            ORDER BY ABS(EXTRACT(EPOCH FROM e.commence_time - :d))
            LIMIT 1
        """), {"s": game_date - timedelta(hours=28), "e": game_date + timedelta(hours=28),
               "ta": f"%{team_a.lower()}%", "tb": f"%{team_b.lower()}%", "d": game_date})
        event = match.first()
        results.append({
            "name": (mkt.name or "")[:50],
            "date": str(game_date)[:10],
            "team_a": team_a, "team_b": team_b,
            "event_found": event is not None,
            "score": f"{event[3]}-{event[4]}" if event and event[3] else None,
        })

    matched = sum(1 for r in results if r.get("event_found"))
    return {"total": len(results), "matched": matched, "results": results}


@router.post("/run-lean-settled")
async def run_lean_settled(
    request: Request, secret: str = Query(None),
    series: str = Query("KXNCAAMBTOTAL"),
    max_pages: int = Query(10),
):
    """Run the lean settled events scanner for ONE series inline (no Celery).
    Returns immediately with results — bypasses worker queue."""
    _check_admin_secret(secret, request=request)

    from app.services.kalshi_api import KalshiAPIService
    from app.tasks.redis_state import get_redis_client
    from app.tasks.base import get_task_session
    from app.utils.kalshi_market_status import gradeable_winner
    from app.utils.settled_price import (  # #5246 / CERT-2641
        SETTLED_NO_PRICE,
        SETTLED_YES_PRICE,
        settled_price_set_sql,
    )
    import asyncio

    rc = get_redis_client()
    ck = f"bainluck:settled_cursor:{series}"
    cursor = rc.get(ck)
    if cursor:
        cursor = cursor.decode() if isinstance(cursor, bytes) else cursor

    stats = {"pages": 0, "resolved": 0, "events": 0, "empty_pages": 0,
             "undeclared": 0}
    service = KalshiAPIService()
    try:
        for _ in range(max_pages):
            try:
                events, cursor = await service.get_events(
                    status="settled", series_ticker=series,
                    with_nested_markets=True, limit=200, cursor=cursor)
            except Exception as e:
                stats["error"] = str(e)[:200]
                break
            stats["pages"] += 1
            if not events:
                break
            stats["events"] += len(events)
            # CAL-P1004 / #5304. This partitioned on `rs is not None` and sent
            # everything that was not the literal "yes" to `no_t`, so `""` (the
            # venue has not called it) and `"scalar"` (settles on a number, not
            # a side) were written `is_winner=false, api_settlement` — the top
            # authority rung, which `is_downgrade` then protects from any later
            # correction. `gradeable_winner` is three-state and its None means
            # the ticker joins NEITHER list.
            yes_t, no_t = [], []
            for ev in events:
                for mkt in (ev.get("markets") or []):
                    tk = mkt.get("ticker", "")
                    won = gradeable_winner(mkt.get("status"), mkt.get("result"))
                    if not tk or won is None:
                        stats["undeclared"] += 1 if tk else 0
                        continue
                    (yes_t if won else no_t).append(tk)

            page_resolved = 0
            async with get_task_session() as sess:
                # #5246 / CERT-2641: this endpoint is a Kalshi settlement writer
                # like any other and owes the terminal price off the SHARED
                # clause. It stamped `api_settlement` and left the price behind,
                # so a leg it graded kept the last number anyone paid — and the
                # ship's price-refresh refusal then made that unreachable.
                if yes_t:
                    r = await sess.execute(text("""
                        UPDATE futures_outcomes SET is_winner=true, resolution_source='api_settlement',
                        """ + settled_price_set_sql(SETTLED_YES_PRICE, alias="") + """
                        WHERE external_id=ANY(:t) AND (resolution_source IS NULL OR resolution_source IN ('pass2_guess','binary_higher_wins','multi_max_prob','clean_resolution','pass2_loser','pass3_threshold'))
                    """), {"t": yes_t})
                    page_resolved += r.rowcount
                if no_t:
                    r = await sess.execute(text("""
                        UPDATE futures_outcomes SET is_winner=false, resolution_source='api_settlement',
                        """ + settled_price_set_sql(SETTLED_NO_PRICE, alias="") + """
                        WHERE external_id=ANY(:t) AND (resolution_source IS NULL OR resolution_source IN ('pass2_guess','binary_higher_wins','multi_max_prob','clean_resolution','pass2_loser','pass3_threshold'))
                    """), {"t": no_t})
                    page_resolved += r.rowcount
                await sess.commit()

            stats["resolved"] += page_resolved
            if page_resolved == 0:
                stats["empty_pages"] += 1
            else:
                stats["empty_pages"] = 0

            if not cursor:
                rc.delete(ck)
                break
            if stats["empty_pages"] >= max_pages:  # no early exit when testing
                rc.setex(ck, 86400 * 7, cursor)
                break
            rc.setex(ck, 86400 * 7, cursor)
            await asyncio.sleep(0.1)
    finally:
        await service.close()

    # Collect sample tickers for debugging
    if stats["resolved"] == 0 and stats["pages"] > 0:
        # Re-fetch first page to show sample tickers
        try:
            rc.delete(ck)
            events2, _ = await service.get_events(
                status="settled", series_ticker=series,
                with_nested_markets=True, limit=5)
            api_tickers = []
            for ev in (events2 or []):
                for mkt in (ev.get("markets") or []):
                    tk = mkt.get("ticker", "")
                    if tk:
                        api_tickers.append(tk)

            async with get_task_session() as sess:
                r = await sess.execute(text("""
                    SELECT fo.external_id FROM futures_outcomes fo
                    JOIN futures_markets fm ON fo.market_id = fm.id
                    WHERE fo.resolution_source = 'pass2_guess'
                      AND fm.source = 'kalshi'
                      AND fm.external_id LIKE :prefix
                    ORDER BY random() LIMIT 5
                """), {"prefix": series + "%"})
                db_tickers = [row[0] for row in r.fetchall()]

            stats["debug"] = {
                "api_sample": api_tickers[:5],
                "db_sample": db_tickers[:5],
            }
        except Exception:
            pass

    return {"series": series, **stats}


@router.get("/test-kalshi-market-endpoint")
async def test_kalshi_market_endpoint(
    request: Request, secret: str = Query(None),
    db: AsyncSession = Depends(get_db),
):
    """Test if Kalshi GET /markets/{ticker} works for old settled tickers."""
    _check_admin_secret(secret, request=request)

    r = await db.execute(text("""
        SELECT DISTINCT fo.external_id AS outcome_ticker,
               fm.external_id AS market_ticker
        FROM futures_outcomes fo
        JOIN futures_markets fm ON fo.market_id = fm.id
        WHERE fo.resolution_source = 'pass2_guess'
          AND fm.source = 'kalshi' AND fm.status = 'resolved'
          AND fm.event_id IS NULL
        ORDER BY random() LIMIT 5
    """))
    rows = r.fetchall()
    tickers = [(row[0], row[1]) for row in rows]  # (outcome_ticker, market_ticker)

    from app.services.kalshi_api import KalshiAPIService
    service = KalshiAPIService()
    results = []
    try:
        for outcome_ticker, market_ticker in tickers:
            # Try market ticker (the correct one for the API)
            market = await service.get_market(market_ticker)
            results.append({
                "outcome_ticker": outcome_ticker,
                "market_ticker": market_ticker,
                "found": market is not None,
                "result": market.get("result") if market else None,
                "status": market.get("status") if market else None,
            })
    finally:
        await service.close()

    return {"test_results": results}


@router.get("/redis-read")
async def redis_read(
    request: Request, secret: str = Query(None),
    key: str = Query("bainluck:option_c_analysis"),
):
    """Read any bainluck: prefixed Redis key. For diagnostic scripts that
    save results to Redis for retrieval via the API."""
    _check_admin_secret(secret, request=request)
    if not key.startswith("bainluck:"):
        raise HTTPException(status_code=400, detail="Key must start with bainluck:")
    import json as _json
    from app.tasks.redis_state import get_redis_client
    rc = get_redis_client()
    data = rc.get(key)
    if not data:
        raise HTTPException(status_code=404, detail=f"Key {key} not found")
    try:
        return _json.loads(data)
    except Exception:
        return {"raw": data.decode() if isinstance(data, bytes) else str(data)}


@router.get("/option-c-analysis")
async def option_c_analysis(
    request: Request, secret: str = Query(None),
    db: AsyncSession = Depends(get_db),
):
    """Exact numbers for Option C: re-null clean_resolution winners that
    originated from pass2_guess and are blocking score-based resolution."""
    _check_admin_secret(secret, request=request)

    queries = {}

    r = await db.execute(text("""
        SELECT COUNT(*) FROM futures_outcomes fo
        JOIN futures_markets fm ON fo.market_id = fm.id
        WHERE fo.resolution_source = 'clean_resolution'
          AND fo.is_winner = true
          AND fm.source = 'kalshi' AND fm.status = 'resolved'
    """))
    queries["kalshi_clean_winners_total"] = r.scalar()

    r = await db.execute(text("""
        SELECT COUNT(DISTINCT fm.id) FROM futures_markets fm
        JOIN futures_outcomes fo ON fo.market_id = fm.id
        WHERE fm.source = 'kalshi' AND fm.status = 'resolved'
          AND fo.resolution_source = 'clean_resolution' AND fo.is_winner = true
          AND EXISTS (
              SELECT 1 FROM futures_outcomes fo2
              WHERE fo2.market_id = fm.id
                AND fo2.resolution_source = 'pass2_guess'
          )
    """))
    queries["markets_with_clean_winner_AND_pass2guess_sibling"] = r.scalar()

    r = await db.execute(text("""
        SELECT COUNT(fo.id) FROM futures_outcomes fo
        JOIN futures_markets fm ON fo.market_id = fm.id
        JOIN events e ON fm.event_id = e.id
        WHERE fo.resolution_source = 'clean_resolution'
          AND fo.is_winner = true AND fm.source = 'kalshi'
          AND e.home_score IS NOT NULL AND e.status IN ('completed', 'closed')
    """))
    queries["clean_winners_with_game_scores"] = r.scalar()

    r = await db.execute(text("""
        SELECT COUNT(fo.id) FROM futures_outcomes fo
        JOIN futures_markets fm ON fo.market_id = fm.id
        JOIN events e ON fm.event_id = e.id
        WHERE fo.resolution_source = 'pass2_guess'
          AND fm.source = 'kalshi' AND fm.status = 'resolved'
          AND e.home_score IS NOT NULL AND e.status IN ('completed', 'closed')
          AND EXISTS (
              SELECT 1 FROM futures_outcomes fo2
              WHERE fo2.market_id = fm.id
                AND fo2.resolution_source = 'clean_resolution'
                AND fo2.is_winner = true
          )
    """))
    queries["pass2_guess_BLOCKED_by_clean_winner_sibling"] = r.scalar()

    r = await db.execute(text("""
        SELECT regexp_replace(fm.external_id, '-.*', ''), COUNT(fo.id)
        FROM futures_outcomes fo
        JOIN futures_markets fm ON fo.market_id = fm.id
        JOIN events e ON fm.event_id = e.id
        WHERE fo.resolution_source = 'clean_resolution'
          AND fo.is_winner = true AND fm.source = 'kalshi'
          AND e.home_score IS NOT NULL
        GROUP BY 1 ORDER BY 2 DESC LIMIT 15
    """))
    queries["clean_winners_with_scores_by_prefix"] = {
        row[0]: row[1] for row in r.fetchall()
    }

    r = await db.execute(text("""
        SELECT
            CASE
                WHEN fo.current_probability >= 0.95 THEN 'prob>=0.95'
                WHEN fo.current_probability >= 0.50 THEN 'prob 0.50-0.95'
                WHEN fo.current_probability IS NULL THEN 'prob NULL'
                ELSE 'prob<0.50 (LIKELY WRONG)'
            END, COUNT(*)
        FROM futures_outcomes fo
        JOIN futures_markets fm ON fo.market_id = fm.id
        WHERE fo.resolution_source = 'clean_resolution'
          AND fo.is_winner = true AND fm.source = 'kalshi'
        GROUP BY 1 ORDER BY 2 DESC
    """))
    queries["clean_winner_probability_distribution"] = {
        row[0]: row[1] for row in r.fetchall()
    }

    r = await db.execute(text("""
        SELECT fm.source, fo.is_winner, COUNT(*)
        FROM futures_outcomes fo
        JOIN futures_markets fm ON fo.market_id = fm.id
        WHERE fo.resolution_source = 'clean_resolution'
        GROUP BY 1, 2 ORDER BY 3 DESC
    """))
    queries["all_clean_resolution_by_source"] = [
        {"source": row[0], "is_winner": row[1], "count": row[2]}
        for row in r.fetchall()
    ]

    # What Option C would re-null: clean_resolution winners on markets
    # that have game scores AND still have pass2_guess siblings
    r = await db.execute(text("""
        SELECT COUNT(fo.id)
        FROM futures_outcomes fo
        JOIN futures_markets fm ON fo.market_id = fm.id
        JOIN events e ON fm.event_id = e.id
        WHERE fo.resolution_source = 'clean_resolution'
          AND fo.is_winner = true AND fm.source = 'kalshi'
          AND e.home_score IS NOT NULL AND e.status IN ('completed', 'closed')
          AND EXISTS (
              SELECT 1 FROM futures_outcomes fo2
              WHERE fo2.market_id = fm.id
                AND fo2.resolution_source IN ('pass2_guess', 'pass2_loser',
                    'binary_higher_wins', 'multi_max_prob')
          )
    """))
    queries["option_c_re_null_count"] = r.scalar()

    return queries


@router.get("/retrotag-pool")
async def retrotag_pool(
    request: Request, secret: str = Query(None),
    db: AsyncSession = Depends(get_db),
):
    """Count outcomes that retro-tagging would discover on next run."""
    _check_admin_secret(secret, request=request)

    r = await db.execute(text("""
        SELECT
            COUNT(*) FILTER (WHERE fo.resolution_source IS NULL
                AND fo.current_probability IS NOT NULL
                AND (fo.current_probability >= 0.95 OR fo.current_probability <= 0.05)
            ) AS retrotag_clean,
            COUNT(*) FILTER (WHERE fo.resolution_source IS NULL
                AND fo.is_winner = true
                AND (fo.current_probability IS NULL
                     OR (fo.current_probability > 0.05 AND fo.current_probability < 0.95))
            ) AS retrotag_guess,
            COUNT(*) FILTER (WHERE fo.resolution_source IS NULL) AS total_null_source
        FROM futures_outcomes fo
        JOIN futures_markets fm ON fo.market_id = fm.id
        WHERE fm.status = 'resolved'
    """))
    row = r.first()
    return {
        "retrotag_clean_candidates": row[0],
        "retrotag_guess_candidates": row[1],
        "total_null_source": row[2],
    }


@router.post("/backfill-settled/reset-cursors")
async def reset_settled_cursors(
    request: Request, secret: str = Query(None),
):
    """Reset all settled events series cursors to start from page 1."""
    _check_admin_destructive(secret, request=request)
    from app.tasks.redis_state import get_redis_client
    rc = get_redis_client()
    deleted = 0
    for key in rc.scan_iter("bainluck:settled_cursor:*"):
        rc.delete(key)
        deleted += 1
    rc.delete("bainluck:settled_series_cursor")
    return {"cursors_deleted": deleted + 1}


@router.post("/backfill-winners/kalshi-api-only")
async def trigger_kalshi_api_only(
    request: Request, secret: str = Query(None),
    limit: int = Query(500),
):
    """Run ONLY the Kalshi per-event API winner backfill (no other phases).

    Returns detailed stats including api_miss rate, so we can see how
    much of the backlog is actually reachable via the API.
    """
    _check_admin_secret(secret, request=request)
    from app.tasks.backfill_winners import _backfill_kalshi_winners
    stats = await _backfill_kalshi_winners(limit=limit)
    return stats


@router.get("/box-score-gap")
async def box_score_gap(
    request: Request, secret: str = Query(None),
    db: AsyncSession = Depends(get_db),
):
    """Count events missing box_score_data that have Kalshi player props."""
    _check_admin_secret(secret, request=request)

    r = await db.execute(text("""
        SELECT COUNT(DISTINCT e.id) as events_needing,
               COUNT(DISTINCT fm.id) as markets_needing,
               COUNT(fo.id) as outcomes_needing
        FROM events e
        JOIN futures_markets fm ON fm.event_id = e.id
        JOIN futures_outcomes fo ON fo.market_id = fm.id
        WHERE e.status IN ('completed', 'closed')
          AND e.espn_id IS NOT NULL
          AND e.box_score_data IS NULL
          AND fm.source = 'kalshi'
          AND fm.status = 'resolved'
          AND fo.resolution_source = 'pass2_guess'
    """))
    row = r.first()

    r2 = await db.execute(text("""
        SELECT COUNT(DISTINCT e.id)
        FROM events e
        WHERE e.status IN ('completed', 'closed')
          AND e.espn_id IS NOT NULL
          AND e.box_score_data IS NULL
    """))
    total_missing = r2.scalar()

    return {
        "priority_events": row[0],
        "priority_markets": row[1],
        "priority_outcomes": row[2],
        "total_events_missing_box_score": total_missing,
    }


@router.post("/backfill-box-scores")
async def trigger_backfill_box_scores(
    request: Request, secret: str = Query(None),
    limit: int = Query(500),
    priority: bool = Query(True, description="Prioritize events with Kalshi player props"),
):
    """Trigger ESPN box score backfill for events missing box_score_data."""
    _check_admin_secret(secret, request=request)
    from app.tasks import celery_app
    result = _safe_send_task(
        "app.tasks.backfill_box_scores",
        kwargs={"limit": limit, "priority_calibration": priority},
        queue="background",
    )
    return {"status": "queued", "task_id": str(result.id), "limit": limit, "priority_calibration": priority}


@router.get("/backfill-winners/unresolved-samples")
async def unresolved_linked_samples(
    request: Request, secret: str = Query(None),
    db: AsyncSession = Depends(get_db),
):
    """Sample unresolved linked game outcomes for debugging no_parse."""
    _check_admin_secret(secret, request=request)

    r = await db.execute(text("""
        SELECT fo.name AS outcome_name, fm.name AS market_name,
               fm.external_id AS ticker,
               e.home_team_name, e.away_team_name,
               e.home_score, e.away_score
        FROM futures_outcomes fo
        JOIN futures_markets fm ON fo.market_id = fm.id
        JOIN events e ON fm.event_id = e.id
        WHERE fo.resolution_source = 'pass2_guess'
          AND fm.source = 'kalshi'
          AND fm.status = 'resolved'
          AND e.status IN ('completed', 'closed')
          AND e.home_score IS NOT NULL
          AND e.away_score IS NOT NULL
        ORDER BY random()
        LIMIT 30
    """))
    samples = [
        {
            "outcome": row[0], "market": row[1], "ticker": row[2],
            "home": row[3], "away": row[4],
            "home_score": row[5], "away_score": row[6],
        }
        for row in r.fetchall()
    ]
    return {"samples": samples}


@router.post("/backfill-winners/probability-only")
async def trigger_probability_backfill(
    request: Request, secret: str = Query(None),
    db: AsyncSession = Depends(get_db_rw),
):
    """Run the probability-based is_winner passes using the request DB session."""
    _check_admin_secret(secret, request=request)

    stats = {"clean_w": 0, "clean_l": 0, "mutex_w": 0, "mutex_l": 0,
             "thresh_w": 0, "thresh_l": 0, "all_losers": 0, "errors": []}

    try:
        # Pass 1: Clean resolution (all at 0 or 1)
        r1 = await db.execute(text("""
            WITH cleanly_resolved AS (
                SELECT fm.id AS market_id
                FROM futures_markets fm
                JOIN futures_outcomes fo ON fo.market_id = fm.id
                WHERE fm.status = 'resolved'
                GROUP BY fm.id
                HAVING SUM(CASE WHEN fo.is_winner THEN 1 ELSE 0 END) = 0
                   AND COUNT(*) FILTER (
                       WHERE fo.current_probability >= 0.95
                          OR fo.current_probability <= 0.05
                   ) = COUNT(*)
                   AND COUNT(*) >= 1
            )
            UPDATE futures_outcomes fo
            SET is_winner = (fo.current_probability >= 0.95)
            FROM cleanly_resolved cr
            WHERE fo.market_id = cr.market_id
              AND fo.current_probability IS NOT NULL
            RETURNING fo.is_winner
        """))
        rows1 = r1.all()
        stats["clean_w"] = sum(1 for r in rows1 if r[0])
        stats["clean_l"] = sum(1 for r in rows1 if not r[0])
        await db.commit()

        # Pass 2: Mutually exclusive (prob sum 0.5-1.5), max wins
        r2 = await db.execute(text("""
            WITH stuck_markets AS (
                SELECT fm.id AS market_id,
                       MAX(fo.current_probability) AS max_prob
                FROM futures_markets fm
                JOIN futures_outcomes fo ON fo.market_id = fm.id
                WHERE fm.status = 'resolved'
                  AND fo.current_probability IS NOT NULL
                GROUP BY fm.id
                HAVING SUM(CASE WHEN fo.is_winner THEN 1 ELSE 0 END) = 0
                   AND SUM(fo.current_probability) BETWEEN 0.5 AND 1.5
                   AND MAX(fo.current_probability) > 0.05
                   AND COUNT(*) >= 2
                LIMIT 50000
            ),
            ranked AS (
                SELECT fo.id AS outcome_id,
                       ROW_NUMBER() OVER (
                           PARTITION BY fo.market_id
                           ORDER BY fo.current_probability DESC
                       ) AS rn
                FROM futures_outcomes fo
                JOIN stuck_markets sm ON sm.market_id = fo.market_id
                WHERE fo.current_probability IS NOT NULL
            )
            UPDATE futures_outcomes fo
            SET is_winner = (r.rn = 1)
            FROM ranked r
            WHERE fo.id = r.outcome_id
            RETURNING fo.is_winner
        """))
        rows2 = r2.all()
        stats["mutex_w"] = sum(1 for r in rows2 if r[0])
        stats["mutex_l"] = sum(1 for r in rows2 if not r[0])
        await db.commit()

        # Pass 3: Threshold markets (prob sum > 1.5), each > 0.50 wins
        r3 = await db.execute(text("""
            WITH threshold_markets AS (
                SELECT fm.id AS market_id
                FROM futures_markets fm
                JOIN futures_outcomes fo ON fo.market_id = fm.id
                WHERE fm.status = 'resolved'
                  AND fo.current_probability IS NOT NULL
                GROUP BY fm.id
                HAVING SUM(CASE WHEN fo.is_winner THEN 1 ELSE 0 END) = 0
                   AND SUM(fo.current_probability) > 1.5
                   AND COUNT(*) >= 2
                LIMIT 50000
            )
            UPDATE futures_outcomes fo
            SET is_winner = (fo.current_probability > 0.50)
            FROM threshold_markets tm
            WHERE fo.market_id = tm.market_id
              AND fo.current_probability IS NOT NULL
              AND fo.current_probability != 0.50
            RETURNING fo.is_winner
        """))
        rows3 = r3.all()
        stats["thresh_w"] = sum(1 for r in rows3 if r[0])
        stats["thresh_l"] = sum(1 for r in rows3 if not r[0])
        await db.commit()

        # Pass 4: All-losers (max prob <= 0.10)
        r4 = await db.execute(text("""
            WITH all_loser_markets AS (
                SELECT fm.id AS market_id
                FROM futures_markets fm
                JOIN futures_outcomes fo ON fo.market_id = fm.id
                WHERE fm.status = 'resolved'
                  AND fo.current_probability IS NOT NULL
                GROUP BY fm.id
                HAVING SUM(CASE WHEN fo.is_winner THEN 1 ELSE 0 END) = 0
                   AND MAX(fo.current_probability) <= 0.10
                   AND COUNT(*) >= 1
                LIMIT 50000
            )
            UPDATE futures_outcomes fo
            SET is_winner = false
            FROM all_loser_markets al
            WHERE fo.market_id = al.market_id
            RETURNING 1
        """))
        stats["all_losers"] = r4.rowcount
        await db.commit()

        # Pass 6: Binary markets (2 outcomes) — higher probability wins
        r6 = await db.execute(text("""
            WITH binary_unresolved AS (
                SELECT fm.id AS market_id
                FROM futures_markets fm
                JOIN futures_outcomes fo ON fo.market_id = fm.id
                WHERE fm.status = 'resolved'
                  AND fo.current_probability IS NOT NULL
                GROUP BY fm.id
                HAVING SUM(CASE WHEN fo.is_winner THEN 1 ELSE 0 END) = 0
                   AND COUNT(*) = 2
                   AND MAX(fo.current_probability) > 0.10
                   AND MAX(fo.current_probability) != MIN(fo.current_probability)
                LIMIT 50000
            )
            UPDATE futures_outcomes fo
            SET is_winner = (fo.current_probability > 0.50),
                resolution_source = 'binary_higher_wins'
            FROM binary_unresolved bu
            WHERE fo.market_id = bu.market_id
              AND fo.current_probability IS NOT NULL
            RETURNING fo.is_winner
        """))
        rows6 = r6.all()
        stats["binary_w"] = sum(1 for r in rows6 if r[0])
        stats["binary_l"] = sum(1 for r in rows6 if not r[0])
        await db.commit()

        # Pass 7: Multi-outcome (3+) — highest probability wins
        r7 = await db.execute(text("""
            WITH multi_unresolved AS (
                SELECT fm.id AS market_id,
                       MAX(fo.current_probability) AS max_prob
                FROM futures_markets fm
                JOIN futures_outcomes fo ON fo.market_id = fm.id
                WHERE fm.status = 'resolved'
                  AND fo.current_probability IS NOT NULL
                GROUP BY fm.id
                HAVING SUM(CASE WHEN fo.is_winner THEN 1 ELSE 0 END) = 0
                   AND COUNT(*) >= 3
                   AND MAX(fo.current_probability) > 0.10
                LIMIT 50000
            )
            UPDATE futures_outcomes fo
            SET is_winner = (fo.current_probability = mu.max_prob),
                resolution_source = 'multi_max_prob'
            FROM multi_unresolved mu
            WHERE fo.market_id = mu.market_id
              AND fo.current_probability IS NOT NULL
            RETURNING fo.is_winner
        """))
        rows7 = r7.all()
        stats["multi_w"] = sum(1 for r in rows7 if r[0])
        stats["multi_l"] = sum(1 for r in rows7 if not r[0])
        await db.commit()

    except Exception as e:
        stats["errors"].append(str(e))

    return {"status": "completed", "stats": stats}


@router.post("/backfill-polymarket-history")
async def trigger_backfill_polymarket_history(
    request: Request, secret: str = Query(None),
    limit: int = Query(500, description="Max outcomes to process"),
):
    """Trigger Polymarket price history backfill for outcomes with sparse data."""
    _check_admin_secret(secret, request=request)
    from app.tasks import backfill_polymarket_history as task
    result = task.delay(limit=limit)
    return {"status": "queued", "task_id": result.id, "limit": limit}


@router.post("/backfill-polymarket-history/sync")
async def trigger_backfill_polymarket_history_sync(
    request: Request, secret: str = Query(None),
    limit: int = Query(20, description="Max outcomes to process"),
    mode: str = Query("resolved_zero"),
):
    """Run Polymarket price history backfill synchronously (returns stats)."""
    _check_admin_secret(secret, request=request)
    from app.tasks.polymarket import _backfill_polymarket_price_history
    stats = await _backfill_polymarket_price_history(limit=limit, mode=mode)
    return stats


@router.post("/backfill-kalshi-history")
async def trigger_backfill_kalshi_history(
    request: Request, secret: str = Query(None),
    limit: int = Query(500, description="Max outcomes to process"),
    mode: str = Query(
        "resolved_zero",
        description=(
            "resolved_zero | open_sparse | pregame_gap (#5612: give a "
            "late-listed prop a genuinely pregame 'opened at')"
        ),
    ),
):
    """Trigger Kalshi price history backfill for outcomes with sparse data.

    #5612: ``mode`` is forwarded. It was previously dropped on the floor here —
    the task has taken a ``mode`` since ``open_sparse`` shipped, and its
    Polymarket twin directly above already forwards one, so this endpoint could
    only ever run the default. A mode nothing can invoke is a mode that does
    not exist.
    """
    _check_admin_secret(secret, request=request)
    from app.tasks import backfill_kalshi_history as task
    result = task.delay(limit=limit, mode=mode)
    return {"status": "queued", "task_id": result.id, "limit": limit, "mode": mode}


@router.get("/debug-kalshi-settled")
async def debug_kalshi_settled(
    request: Request, secret: str = Query(None),
    series: str = Query("KXNBAPTS"),
    db: AsyncSession = Depends(get_db),
):
    """Debug the settled events backfill — show what it finds."""
    _check_admin_secret(secret, request=request)

    from app.services.kalshi_api import KalshiAPIService
    service = KalshiAPIService()

    try:
        events, cursor = await service.get_events(
            status="settled", series_ticker=series,
            with_nested_markets=True, limit=5,
        )

        page_tickers = []
        for ev in events:
            for mkt in (ev.get("markets") or []):
                t = mkt.get("ticker", "")
                if t:
                    page_tickers.append(t)

        matched = await db.execute(
            text("""
                SELECT fo.id, fo.external_id, fo.opening_probability,
                       fo.calibration_probability,
                       fm.status AS market_status, fm.event_id,
                       (SELECT COUNT(*) FROM futures_odds_snapshots fos
                        WHERE fos.outcome_id = fo.id) AS snapshot_count
                FROM futures_outcomes fo
                JOIN futures_markets fm ON fo.market_id = fm.id
                WHERE fo.external_id = ANY(:tickers)
                  AND fm.source = 'kalshi'
                  AND fo.calibration_probability IS NULL
            """),
            {"tickers": page_tickers},
        )
        rows = [{
            "id": r.id, "ticker": r.external_id,
            "opening": float(r.opening_probability) if r.opening_probability else None,
            "cal": float(r.calibration_probability) if r.calibration_probability else None,
            "market_status": r.market_status,
            "event_id": r.event_id,
            "snapshot_count": r.snapshot_count,
        } for r in matched.fetchall()]

        return {
            "events": len(events),
            "page_tickers": page_tickers[:20],
            "matched_needing_cal": len(rows),
            "sample_matches": rows[:10],
        }
    finally:
        await service.close()


# NOTE: a second `@router.post("/backfill-kalshi-settled")` used to live here. It
# was dead code — Starlette matches routes in registration order, so the handler
# above (registered first) has always served every request — but it was NOT inert:
# FastAPI builds the OpenAPI dict by iterating all routes, so the LATER duplicate
# won the schema and `/docs` documented a signature nobody could reach (it also
# omitted `queue="background"`, so it would have misrouted had it ever won).
# Removed with #227 Item 2's `only_series`, which would otherwise have been
# invisible in `/docs` to the operator who needs it.


@router.post("/precompute-category-pages")
async def trigger_precompute_category_pages(
    request: Request, secret: str = Query(None),
):
    """Force-refresh the category-page Redis caches (weather/politics/economics/
    entertainment/golf). The cache is the only thing gating /api/weather/cities
    from returning the 47+ markets that already exist (Manus #943).

    #12042: the sections run as their own tasks now (the hourly beat sends one a
    minute from :26), and ``precompute_category_pages`` only opens the hour's
    report. So this opens a fresh report and sends all seven section tasks at
    once, and returns each one's id; sending the :25 task alone would refresh
    nothing.
    """
    _check_admin_secret(secret, request=request)
    from app.tasks import CATEGORY_SECTION_BEAT_ORDER
    from app.tasks.precompute_category_pages import start_section_report

    start_section_report()
    task_ids = {}
    for section in CATEGORY_SECTION_BEAT_ORDER:
        result = _safe_send_task(
            "app.tasks.precompute_category_section",
            kwargs={"section": section},
            queue="background",
        )
        task_ids[section] = str(result.id)
    return {"status": "queued", "task_ids": task_ids}


@router.post("/recover-datagolf-participation")
async def trigger_recover_datagolf_participation(
    request: Request, secret: str = Query(None),
    limit: int = Query(150, description="Max DataGolf markets to process"),
):
    """#994: reclassify wrongly-VOIDed DataGolf losers (played-and-lost) back into
    the calibration curve using the historical full field."""
    _check_admin_secret(secret, request=request)
    from app.tasks import celery_app
    result = _safe_send_task(
        "app.tasks.recover_datagolf_participation", args=[limit]
    )
    return {"status": "queued", "task_id": str(result.id), "limit": limit}


@router.post("/regrade-polymarket-under-signflip")
async def trigger_regrade_polymarket_under_signflip(
    request: Request, secret: str = Query(None),
):
    """#145 Item 1: run the #137 Polymarket Under/No sign-flip re-grade on demand.
    Dedicated trigger because the backfill_winners pipeline budget-guards out
    before this phase runs (stopped_before=calibration_prices)."""
    _check_admin_secret(secret, request=request)
    from app.tasks import celery_app
    result = _safe_send_task("app.tasks.regrade_polymarket_under_signflip")
    return {"status": "queued", "task_id": str(result.id)}


@router.post("/unresolve-datagolf-premature")
async def trigger_unresolve_datagolf_premature(
    request: Request, secret: str = Query(None),
):
    """#146 Item 2: run the #137 premature-DataGolf-resolution un-resolve on demand
    (dedicated because backfill_winners budget-guards out before it)."""
    _check_admin_secret(secret, request=request)
    from app.tasks import celery_app
    result = _safe_send_task("app.tasks.unresolve_datagolf_premature")
    return {"status": "queued", "task_id": str(result.id)}


@router.post("/null-impossible-both-sides-openings")
async def trigger_null_impossible_both_sides_openings(
    request: Request, secret: str = Query(None),
):
    """#146 Item 2: run the #137 both-sides=1.0 opening null on demand (dedicated
    because backfill_winners budget-guards out before it)."""
    _check_admin_secret(secret, request=request)
    from app.tasks import celery_app
    result = _safe_send_task("app.tasks.null_impossible_both_sides_openings")
    return {"status": "queued", "task_id": str(result.id)}


@router.post("/correct-both-winner-guess-side")
async def trigger_correct_both_winner_guess_side(
    request: Request, secret: str = Query(None),
):
    """#997: demote the guess side of both-winner mutually-exclusive binaries on
    demand (dedicated because backfill_winners budget-guards out before it)."""
    _check_admin_secret(secret, request=request)
    from app.tasks import celery_app
    result = _safe_send_task("app.tasks.correct_both_winner_guess_side")
    return {"status": "queued", "task_id": str(result.id)}


@router.post("/fix-commence-times")
async def fix_commence_times(
    request: Request,
    secret: str = Query(None),
    dry_run: bool = Query(True),
):
    """Run golf + hockey commence_time fixes synchronously (no Celery).

    Golf defaults to dry_run=True (Queue #189 verify-before-enable, gotcha #21):
    it logs the blast radius / sample without writing. Pass ?dry_run=false to
    actually apply (or set Redis golf_commence_fix:enabled=1 for the scheduled
    callers). Hockey is unaffected by the flag.
    """
    _check_admin_secret(secret, request=request)
    from app.tasks.kalshi import _fix_golf_commence_times, _fix_hockey_commence_times
    golf = await _fix_golf_commence_times(dry_run=dry_run)
    hockey = await _fix_hockey_commence_times()
    return {"golf_fixed": golf, "golf_dry_run": dry_run, "hockey_fixed": hockey}


@router.get("/backfill-winners/kalshi-probe")
async def kalshi_settlement_probe(
    request: Request, secret: str = Query(None),
    sample: int = Query(50, description="Number of tickers to probe"),
    db: AsyncSession = Depends(get_db),
):
    """Probe the Kalshi API for a sample of stuck markets to diagnose Phase 2 failures."""
    _check_admin_secret(secret, request=request)

    try:
        from app.services.kalshi_api import KalshiAPIService
    except Exception as e:
        return {"error": f"import failed: {e}"}

    stuck = await db.execute(text("""
        SELECT fm.external_id, fm.category, fm.llm_sport_category
        FROM futures_markets fm
        JOIN futures_outcomes fo ON fo.market_id = fm.id
        WHERE fm.source = 'kalshi'
          AND fm.status = 'resolved'
          AND fo.current_probability IS NOT NULL
          AND fo.current_probability > 0.10
        GROUP BY fm.external_id, fm.category, fm.llm_sport_category
        HAVING SUM(CASE WHEN fo.is_winner THEN 1 ELSE 0 END) = 0
        ORDER BY RANDOM()
        LIMIT :sample
    """), {"sample": sample})
    tickers = stuck.all()

    if not tickers:
        return {"probed": 0, "message": "No stuck Kalshi markets found"}

    service = KalshiAPIService()
    results = {"api_miss": [], "no_result": [], "has_result": [], "errors": []}
    try:
        for row in tickers:
            ticker = row[0]  # external_id
            cat = row[2] or row[1]  # llm_sport_category or category
            try:
                event_data = await service.get_event(ticker)
                if not event_data:
                    results["api_miss"].append({"ticker": ticker, "category": cat})
                    continue

                nested = event_data.get("markets") or []
                any_result = any(m.get("result") is not None for m in nested)

                if any_result:
                    results["has_result"].append({
                        "ticker": ticker, "category": cat,
                        "n_markets": len(nested),
                        "sample_result": nested[0].get("result") if nested else None,
                    })
                else:
                    results["no_result"].append({
                        "ticker": ticker, "category": cat,
                        "n_markets": len(nested),
                    })
            except Exception as e:
                results["errors"].append({"ticker": ticker, "error": str(e)[:100]})
    finally:
        await service.close()

    return {
        "probed": len(tickers),
        "api_miss": len(results["api_miss"]),
        "no_result": len(results["no_result"]),
        "has_result": len(results["has_result"]),
        "errors": len(results["errors"]),
        "api_miss_samples": results["api_miss"][:10],
        "no_result_samples": results["no_result"][:10],
        "has_result_samples": results["has_result"][:5],
        "error_samples": results["errors"][:5],
        "by_category": _count_by_cat(results),
    }


def _count_by_cat(results: dict) -> dict:
    cats: dict = {}
    for bucket in ["api_miss", "no_result", "has_result"]:
        for item in results[bucket]:
            cat = item.get("category", "unknown")
            if cat not in cats:
                cats[cat] = {"api_miss": 0, "no_result": 0, "has_result": 0}
            cats[cat][bucket] += 1
    return cats


@router.get("/backfill-winners/golf-debug")
async def golf_cross_ref_debug(
    request: Request, secret: str = Query(None),
    db: AsyncSession = Depends(get_db),
):
    """Debug the golf cross-reference: what DataGolf leaderboards exist, what Kalshi markets match."""
    _check_admin_secret(secret, request=request)

    try:
        from app.routes.golf import _normalize_tournament
    except Exception as e:
        return {"error": f"import failed: {e}"}

    # DataGolf win markets
    dg = await db.execute(text("""
        SELECT name, external_id, market_metadata IS NOT NULL AS has_meta
        FROM futures_markets
        WHERE source = 'datagolf' AND status = 'resolved'
          AND external_id LIKE :pattern
        ORDER BY name
    """), {"pattern": "%:win"})

    dg_tournaments = []
    for r in dg.all():
        key = _normalize_tournament(r[0])
        dg_tournaments.append({"name": r[0], "ext": r[1], "key": key, "has_meta": r[2]})

    # Kalshi golf markets — full breakdown by ticker prefix
    kalshi = await db.execute(text("""
        SELECT fm.external_id, fm.name,
               COUNT(fo.id) AS n_outcomes
        FROM futures_markets fm
        JOIN futures_outcomes fo ON fo.market_id = fm.id
        WHERE fm.source = 'kalshi' AND fm.status = 'resolved'
          AND fm.llm_sport_category = 'golf'
        GROUP BY fm.id, fm.external_id, fm.name
    """))

    import re as _re
    kalshi_samples = []
    prefix_counts: dict[str, int] = {}
    prefix_outcomes: dict[str, int] = {}
    for r in kalshi.all():
        key = _normalize_tournament(r[0])
        ticker = r[1] or ""
        m = _re.match(r"(kx[a-z0-9]+)", ticker.lower())
        prefix = m.group(1) if m else "unknown"
        prefix_counts[prefix] = prefix_counts.get(prefix, 0) + 1
        prefix_outcomes[prefix] = prefix_outcomes.get(prefix, 0) + r[2]
        kalshi_samples.append({"name": r[0], "ticker": ticker, "key": key})

    # Show which keys overlap
    dg_keys = set(t["key"] for t in dg_tournaments)
    kalshi_keys = set(s["key"] for s in kalshi_samples)
    overlap = dg_keys & kalshi_keys

    return {
        "datagolf_count": len(dg_tournaments),
        "datagolf_tournaments": dg_tournaments,
        "kalshi_total_markets": len(kalshi_samples),
        "kalshi_by_prefix": sorted(
            [{"prefix": p, "markets": prefix_counts[p], "outcomes": prefix_outcomes[p]}
             for p in prefix_counts],
            key=lambda x: x["outcomes"], reverse=True,
        ),
        "matching_keys": sorted(overlap),
        "dg_only_keys": sorted(dg_keys - kalshi_keys),
        "kalshi_only_keys": sorted(kalshi_keys - dg_keys)[:10],
        "kalshi_ticker_samples": [s["ticker"] for s in kalshi_samples[:20]],
        "cross_ref_dry_run": await _golf_cross_ref_dry_run(db, _normalize_tournament),
    }


async def _golf_cross_ref_dry_run(db, _normalize_tournament):
    """Dry-run the golf cross-reference to show what would match."""
    from app.routes.golf import _match_key

    # Get DataGolf leaderboards
    dg = await db.execute(text("""
        SELECT name, market_metadata FROM futures_markets
        WHERE source = 'datagolf' AND status = 'resolved'
          AND external_id LIKE :p AND market_metadata IS NOT NULL
    """), {"p": "%:win"})

    tournament_lbs = {}
    for r in dg.all():
        meta = r[1] or {}
        lb = meta.get("leaderboard", [])
        if lb:
            key = _normalize_tournament(r[0])
            tournament_lbs[key] = lb

    # Get a sample Kalshi golf market and try to match
    kalshi = await db.execute(text("""
        SELECT fm.id, fm.name, fm.external_id
        FROM futures_markets fm
        WHERE fm.source = 'kalshi' AND fm.status = 'resolved'
          AND fm.llm_sport_category = 'golf'
        LIMIT 5
    """))

    results = []
    for row in kalshi.all():
        t_key = _normalize_tournament(row[1] or row[2] or "")
        lb = tournament_lbs.get(t_key)
        market_type = None
        lower = (row[1] or "").lower()
        if "winner" in lower or "champion" in lower:
            market_type = "win"
        elif "top 5" in lower:
            market_type = "top_5"
        elif "make" in lower and "cut" in lower:
            market_type = "make_cut"

        # Get outcome names
        outs = await db.execute(text(
            "SELECT name FROM futures_outcomes WHERE market_id = :mid LIMIT 5"
        ), {"mid": row[0]})
        outcome_names = [o[0] for o in outs.all()]

        matched_players = 0
        if lb:
            lb_keys = {_match_key(e.get("name", "")): e.get("position") for e in lb if e.get("name")}
            for oname in outcome_names:
                if _match_key(oname) in lb_keys:
                    matched_players += 1

        results.append({
            "market_name": row[1],
            "tournament_key": t_key,
            "market_type": market_type,
            "lb_found": lb is not None,
            "lb_size": len(lb) if lb else 0,
            "outcome_samples": outcome_names[:3],
            "matched_players": matched_players,
            "total_outcomes": len(outcome_names),
        })

    return {
        "tournaments_with_leaderboards": len(tournament_lbs),
        "tournament_keys": sorted(tournament_lbs.keys()),
        "samples": results,
    }


@router.post("/backfill-winners/golf-cross-ref")
async def trigger_golf_cross_ref(
    request: Request, secret: str = Query(None),
):
    """Run the golf cross-reference synchronously and return stats."""
    _check_admin_secret(secret, request=request)

    from app.tasks.backfill_winners import _resolve_kalshi_golf_from_datagolf
    stats = await _resolve_kalshi_golf_from_datagolf()
    return stats


@router.post("/backfill-winners/golf-outrights")
async def trigger_golf_outrights(
    request: Request, secret: str = Query(None),
):
    """Resolve DataGolf golf outcomes using historical outrights settlement data.

    Uses bet_outcome_numeric (1=won, 0=lost) from the DataGolf historical
    outrights API. More authoritative than leaderboard inference. Covers
    win, top_5, top_10, top_20, and make_cut markets across all tours.
    """
    _check_admin_secret(secret, request=request)

    from app.tasks.backfill_winners import _resolve_golf_from_historical_outrights
    stats = await _resolve_golf_from_historical_outrights()
    return stats


@router.get("/backfill-winners/stuck-diagnosis")
async def stuck_diagnosis(
    request: Request, secret: str = Query(None),
    db: AsyncSession = Depends(get_db),
):
    """Lightweight diagnosis of stuck outcomes by source and bucket."""
    _check_admin_secret(secret, request=request)

    await db.execute(text("SET LOCAL statement_timeout = '15s'"))
    result = await db.execute(text("""
        SELECT source, bucket, COUNT(*) AS markets, SUM(outcomes) AS outcomes FROM (
            SELECT fm.source,
                   CASE
                       WHEN MAX(fo.current_probability) > 0.95 THEN 'clean_but_unmarked'
                       WHEN MAX(fo.current_probability) BETWEEN 0.05 AND 0.95 THEN 'midrange'
                       WHEN MAX(fo.current_probability) <= 0.05 THEN 'all_near_zero'
                       ELSE 'null_prob'
                   END AS bucket,
                   COUNT(*) AS outcomes
            FROM futures_markets fm
            JOIN futures_outcomes fo ON fo.market_id = fm.id
            WHERE fm.status = 'resolved'
            GROUP BY fm.id, fm.source
            HAVING SUM(CASE WHEN fo.is_winner THEN 1 ELSE 0 END) = 0
        ) sub
        GROUP BY source, bucket
        ORDER BY source, markets DESC
    """))
    rows = [{"source": r[0], "bucket": r[1], "markets": r[2], "outcomes": r[3]} for r in result.all()]

    sample = await db.execute(text("""
        SELECT fm.source, fm.id, fm.name, fm.external_id,
               MAX(fo.current_probability) AS max_prob,
               COUNT(*) AS outcomes,
               fm.market_metadata->>'polymarket_event_id' AS poly_eid
        FROM futures_markets fm
        JOIN futures_outcomes fo ON fo.market_id = fm.id
        WHERE fm.status = 'resolved'
          AND fm.source IN ('polymarket', 'kalshi')
        GROUP BY fm.id
        HAVING SUM(CASE WHEN fo.is_winner THEN 1 ELSE 0 END) = 0
        ORDER BY COUNT(*) DESC
        LIMIT 10
    """))
    samples = [{"source": r[0], "id": r[1], "name": r[2][:80], "external_id": r[3][:50],
                "max_prob": float(r[4]) if r[4] else None, "outcomes": r[5],
                "poly_event_id": r[6]} for r in sample.all()]

    # Also check orphan outcomes: individual outcomes with is_winner=NULL
    # on markets that DO have other resolved outcomes
    orphan = await db.execute(text("""
        SELECT fm.source,
               COUNT(*) AS orphan_outcomes,
               COUNT(DISTINCT fm.id) AS affected_markets
        FROM futures_outcomes fo
        JOIN futures_markets fm ON fm.id = fo.market_id
        WHERE fm.status = 'resolved'
          AND fo.is_winner IS NULL
        GROUP BY fm.source
        ORDER BY orphan_outcomes DESC
    """))
    orphans = [{"source": r[0], "orphan_outcomes": r[1], "affected_markets": r[2]} for r in orphan.all()]

    # Sample orphan outcomes
    orphan_sample = await db.execute(text("""
        SELECT fm.source, fm.id, fm.name, fo.external_id AS outcome_ext,
               fo.name AS outcome_name, fo.current_probability
        FROM futures_outcomes fo
        JOIN futures_markets fm ON fm.id = fo.market_id
        WHERE fm.status = 'resolved'
          AND fo.is_winner IS NULL
        ORDER BY fm.id DESC
        LIMIT 10
    """))
    orphan_samples = [{"source": r[0], "market_id": r[1], "market": r[2][:60],
                       "outcome_ext": r[3][:50] if r[3] else None,
                       "outcome": r[4][:50] if r[4] else None,
                       "prob": float(r[5]) if r[5] else None} for r in orphan_sample.all()]

    # Reproduce the exact status endpoint logic to see the breakdown
    status_breakdown = await db.execute(text("""
        WITH market_status AS (
            SELECT fm.id, fm.source,
                BOOL_OR(fo.is_winner) AS has_winner,
                MAX(fo.current_probability) AS max_prob,
                BOOL_AND(fo.calibration_probability IS NULL
                         AND fo.opening_probability IS NULL) AS all_cal_null
            FROM futures_markets fm
            JOIN futures_outcomes fo ON fo.market_id = fm.id
            WHERE fm.status = 'resolved'
            GROUP BY fm.id, fm.source
        )
        SELECT source,
            COUNT(*) AS resolved,
            COUNT(*) FILTER (WHERE has_winner) AS real_winner,
            COUNT(*) FILTER (WHERE NOT has_winner AND max_prob <= 0.10) AS all_losers,
            COUNT(*) FILTER (WHERE NOT has_winner AND NOT all_cal_null AND max_prob > 0.10) AS needs_backfill,
            COUNT(*) FILTER (WHERE all_cal_null) AS untradeable
        FROM market_status
        GROUP BY source
        ORDER BY resolved DESC
    """))
    status_rows = [{"source": r[0], "resolved": r[1], "real_winner": r[2],
                    "all_losers": r[3], "needs_backfill": r[4], "untradeable": r[5]}
                   for r in status_breakdown.all()]

    # Sample untradeables — 5 per major category for diversity
    untrade_sample = await db.execute(text("""
        WITH ranked AS (
            SELECT fm.source, fm.id, fm.name, fm.external_id,
                   COALESCE(fm.llm_sport_category, fm.category) AS cat,
                   COUNT(*) AS outcomes,
                   fm.commence_time::text AS commence,
                   fm.volume, fm.volume_24h, fm.open_interest,
                   (SELECT COUNT(*) FROM futures_odds_snapshots fos
                    JOIN futures_outcomes fo2 ON fo2.id = fos.outcome_id
                    WHERE fo2.market_id = fm.id) AS total_snapshots,
                   ROW_NUMBER() OVER (
                       PARTITION BY fm.source, COALESCE(fm.llm_sport_category, fm.category)
                       ORDER BY RANDOM()
                   ) AS rn
            FROM futures_markets fm
            JOIN futures_outcomes fo ON fo.market_id = fm.id
            WHERE fm.status = 'resolved'
            GROUP BY fm.id
            HAVING BOOL_AND(fo.calibration_probability IS NULL AND fo.opening_probability IS NULL)
        )
        SELECT source, id, name, external_id, cat, outcomes, commence,
               volume, volume_24h, open_interest, total_snapshots
        FROM ranked
        WHERE rn <= 3
        ORDER BY source, cat
    """))
    untrade_samples = [{"source": r[0], "id": r[1], "name": r[2],
                        "external_id": r[3], "category": r[4],
                        "outcomes": r[5], "commence": r[6][:10] if r[6] else None,
                        "volume": r[7], "volume_24h": r[8],
                        "open_interest": r[9], "total_snapshots": r[10]}
                       for r in untrade_sample.all()]

    # Needs_backfill breakdown by category (lightweight)
    needs_cats = await db.execute(text("""
        WITH needs AS (
            SELECT fm.id, fm.source,
                   COALESCE(fm.llm_sport_category, fm.category, 'unknown') AS cat,
                   fm.name
            FROM futures_markets fm
            JOIN futures_outcomes fo ON fo.market_id = fm.id
            WHERE fm.status = 'resolved'
            GROUP BY fm.id, fm.source, COALESCE(fm.llm_sport_category, fm.category, 'unknown'), fm.name
            HAVING SUM(CASE WHEN fo.is_winner THEN 1 ELSE 0 END) = 0
               AND NOT BOOL_AND(fo.calibration_probability IS NULL AND fo.opening_probability IS NULL AND fm.source != 'datagolf')
               AND (MAX(fo.current_probability) IS NULL OR MAX(fo.current_probability) > 0.10)
        )
        SELECT source, cat, COUNT(*) AS markets,
               (array_agg(name ORDER BY id DESC))[1:3] AS sample_names,
               (array_agg(external_id ORDER BY id DESC))[1:3] AS sample_ext_ids
        FROM needs
        GROUP BY source, cat
        ORDER BY markets DESC
    """))
    needs_by_cat = [{"source": r[0], "category": r[1], "markets": r[2],
                     "samples": [n[:60] for n in (r[3] or [])],
                     "ext_ids": [e[:50] for e in (r[4] or [])]}
                    for r in needs_cats.all()]

    return {"buckets": rows, "sample_stuck": samples,
            "orphan_outcomes": orphans, "orphan_samples": orphan_samples,
            "status_breakdown": status_rows,
            "untradeable_samples": untrade_samples,
            "needs_backfill_by_category": needs_by_cat}


@router.post("/backfill-winners/datagolf-leaderboards")
async def trigger_datagolf_leaderboard_backfill(
    request: Request, secret: str = Query(None),
):
    """Re-fetch full leaderboards for resolved DataGolf markets with truncated data.

    Fixes the regression from the leaderboard[:50] truncation: markets that
    were resolved before the full-leaderboard fix still have only 50 players,
    causing incorrect make_cut and placement resolution.
    """
    _check_admin_secret(secret, request=request)

    from app.tasks.backfill_winners import _backfill_datagolf_leaderboards
    stats = await _backfill_datagolf_leaderboards()
    return stats


@router.post("/backfill-winners/datagolf-regrade-1152")
async def trigger_datagolf_winner_regrade(
    request: Request, secret: str = Query(None), full: bool = Query(False),
):
    """#1152: run the authoritative DataGolf leaderboard WINNER resolver on the
    worker and return its stats.

    Repairs Winner/Top-N/Make-Cut markets that resolved with the champion graded
    a loser (0 winners) — the resolver previously sat in the budget-starved
    Phase-0g tail and stopped reaching post-2026-07-05 tournaments. Reads each
    market's STORED leaderboard (confirmed re-resolve source → gotcha #21 safe)
    and is idempotent. Exposed as an endpoint because the Heroku one-off dyno
    cannot stream stats (EPERM); this returns them over HTTP.

    Scoped to only-zero-winner markets (the broken set) so it completes well
    under Heroku's 30s request limit — the full-population scan 503'd and only
    made progress via incremental per-market commits across retries. Pass
    ?full=1 to force a full re-scan (idempotent; may 503 on the 30s limit but
    still commits per market).
    """
    _check_admin_secret(secret, request=request)

    from app.tasks.backfill_winners import _backfill_datagolf_winners
    stats = await _backfill_datagolf_winners(only_zero_winner=not full)
    return stats


@router.get("/backfill-winners/status")
async def backfill_winners_status(
    request: Request, secret: str = Query(None),
    bust: bool = Query(False, description="Bypass cache and trigger async recompute"),
):
    """Check how many markets still need is_winner backfill.

    Returns a precomputed response from Redis (refreshed once a day at 10:35
    UTC by the precompute_backfill_winners_status Celery task, #10090; the
    payload's `computed_at` says how old it is).  Pass bust=true to
    trigger an immediate async recompute and return the current cache.
    """
    _check_admin_secret(secret, request=request)

    import json as _json
    from app.tasks.redis_state import get_redis_client

    _cache_key = "bainluck:backfill_winners_status"

    if bust:
        # Queue an immediate recompute on the background worker
        from app.tasks import celery_app
        _safe_send_task(
            "app.tasks.precompute_backfill_winners_status",
            queue="background",
        )

    try:
        _rc = get_redis_client()
        _cached = _rc.get(_cache_key)
        if _cached:
            return _json.loads(_cached)
    except Exception:
        pass

    raise HTTPException(
        status_code=202,
        detail="No cached result yet. The precompute_backfill_winners_status task "
               "runs daily at 10:35 UTC, or use bust=true to trigger an immediate recompute. "
               "Retry in a few minutes.",
    )


@router.get("/backfill-progress")
async def backfill_progress(
    request: Request, secret: str = Query(None),
    bust: bool = Query(False, description="Trigger an immediate async census recompute"),
):
    """Unified backfill/calibration progress — the answer to "#1052 unmeasurable".

    Combines five tiles (Queue #179):
      - phase_throughput: backfill_winners last-run per-phase timing + which phase
        the budget guard stopped before, and the dedicated calibration_prices task.
      - gamma_cursor: where the Polymarket winner rail's ascending cursor sits and
        how far the last run moved it (#6564). Liveness was already observable;
        PROGRESS was not, and a rail can be perfectly alive and still not advance.
      - worker_load: realtime/background/celery queue depths + heartbeat age.
      - census: the heavy sampled DENSITY + JUNE-GAP ledger, served from the Redis
        cache written every 15 min by precompute_backfill_progress (pass bust=true
        to trigger an immediate recompute).
      - cal_coverage: global + recent-cohort calibration_probability coverage from
        the backfill-winners/status cache.

    Phase throughput and worker load are read live (near-instant); the census is
    cached because its per-outcome snapshot probes exceed the request timeout.
    """
    _check_admin_secret(secret, request=request)

    import json as _json
    from app.tasks.redis_state import get_redis_client, get_task_metrics

    result: dict = {
        "tiles": [
            "phase_throughput",
            "gamma_cursor",
            "worker_load",
            "census",
            "cal_coverage",
        ]
    }

    if bust:
        from app.tasks import celery_app
        _safe_send_task("app.tasks.precompute_backfill_progress", queue="background")

    rc = None
    try:
        rc = get_redis_client()
    except Exception as e:
        result["redis_error"] = str(e)[:200]

    # ── phase throughput (live) ─────────────────────────────────────────────
    phase: dict = {}
    try:
        if rc is not None:
            raw = rc.get("bainluck:backfill_phase_timing")
            phase["phase_timing"] = _json.loads(raw) if raw else None
        for tname in ("backfill_winners", "calibration_prices", "precompute_backfill_progress"):
            try:
                phase[tname] = get_task_metrics(tname)
            except Exception as e:
                phase[tname] = {"error": str(e)[:150]}
    except Exception as e:
        phase["error"] = str(e)[:200]
    result["phase_throughput"] = phase

    # ── gamma cursor (live) ─────────────────────────────────────────────────
    # #6564. The Polymarket winner rail is cursor-paced ascending by market id,
    # and how far that cursor moves per run is the difference between a drain
    # that keeps up with arrivals and one that never will. Until now the only
    # emission was a dyno log line, so the question was unanswerable a few
    # hours after the fact and the rail's liveness — which is fine — was the
    # only thing anyone could check.
    #
    # Both halves are published because they can disagree and the disagreement
    # is the interesting case: `live` is what the next run will actually resume
    # from, `last_run` is what the previous run decided. A `last_run.cursor_op`
    # of "set" beside an absent `live` means the key expired or was wrapped
    # between the two, which reads as a full restart of a 275k-row backlog.
    from app.tasks.backfill_winners import _POLY_API_RUN_RECEIPT_KEY

    cursor: dict = {}
    try:
        if rc is not None:
            raw_cursor = rc.get("bainluck:pm_winner_backfill_offset")
            if isinstance(raw_cursor, bytes):
                raw_cursor = raw_cursor.decode()
            cursor["live"] = int(raw_cursor) if raw_cursor else None
            # An absent key is not an error: the rail deletes it to wrap back
            # to the oldest row, so None legitimately means "starts at 0".
            cursor["live_present"] = raw_cursor is not None
            raw_receipt = rc.get(_POLY_API_RUN_RECEIPT_KEY)
            cursor["last_run"] = _json.loads(raw_receipt) if raw_receipt else None
            if cursor["last_run"] is None:
                cursor["detail"] = (
                    "No receipt banked yet. The scheduled sweep fires at :45 on "
                    "hours 5/11/17/23 UTC; the first run after deploy writes one."
                )
    except Exception as e:
        # Type only, never the message: the sibling tiles' `str(e)[:200]` is a
        # `py/stack-trace-exposure` sink, and a new line has no reason to add
        # another instance of it. The distinctions a reader of THIS tile needs
        # — Redis unreachable vs. a receipt that would not parse — are carried
        # by the class name; the detail belongs in the log, not the response.
        logger.warning("backfill-progress gamma_cursor tile failed: %s", e)
        cursor["error"] = type(e).__name__
    result["gamma_cursor"] = cursor

    # ── worker load (live) ──────────────────────────────────────────────────
    worker: dict = {}
    try:
        if rc is not None:
            worker["queue_depths"] = {
                q: int(rc.llen(q) or 0) for q in ("realtime", "background", "celery")
            }
            hb = rc.get("bainluck:heartbeat")
            worker["heartbeat"] = hb.decode() if isinstance(hb, bytes) else hb
    except Exception as e:
        worker["error"] = str(e)[:200]
    result["worker_load"] = worker

    # ── census (cached heavy census: density + June ledger) ─────────────────
    try:
        if rc is not None:
            raw = rc.get("bainluck:backfill_progress")
            if raw:
                result["census"] = _json.loads(raw)
            else:
                result["census"] = {
                    "status": "pending",
                    "detail": "No cached census yet. precompute_backfill_progress "
                              "runs every 15 min, or pass bust=true.",
                }
    except Exception as e:
        result["census"] = {"error": str(e)[:200]}

    # ── cal coverage (from the sibling status cache) ────────────────────────
    try:
        if rc is not None:
            raw = rc.get("bainluck:backfill_winners_status")
            if raw:
                st = _json.loads(raw)
                result["cal_coverage"] = st.get("calibration_probability_coverage")
                result["cal_coverage_computed_at"] = st.get("computed_at")
    except Exception as e:
        result["cal_coverage"] = {"error": str(e)[:200]}

    return result


@router.post("/calibration/graded-share-census")
async def run_calibration_graded_share_census(
    request: Request,
    secret: str = Query(None),
    max_pages: int = Query(200, ge=1, le=2000, description="Ceiling on pages; the deadline usually binds first"),
    deadline_s: float = Query(18.0, ge=1.0, le=25.0, description="Wall-clock budget for this call"),
    reset: bool = Query(False, description="Discard the prior partial and restart at cursor 0"),
    db: AsyncSession = Depends(get_db),
):
    """Advance the graded-share census, the selection-bias rule's denominator.

    CAL-P069. CAL-P068 shipped ``run_graded_share_census`` as a resumable
    cursor rail and recorded that running it was "one bounded admin call away".
    It was not: the function had **no caller** — not an endpoint, not a Celery
    task, not a script. So the selection-bias rule it feeds could never render,
    and the gap was invisible because a rule with no denominator reports
    ``provability_census: {measured: false}``, which is exactly what it also
    reports while working correctly on an unmeasured population. This endpoint
    is the missing call.

    Attended and bounded on purpose, and the binding bound is **wall clock, not
    pages**. Measured in production 2026-08-18, one 400-market page costs
    ~562 ms — but the rail allows a single pathological page 20 s under its own
    ``statement_timeout``, so a page count cannot bound a request that has to
    return. ``deadline_s`` defaults to 18 s, inside the 30 s router limit;
    ``max_pages`` stays as a ceiling and normally does not fire. The response's
    ``stopped_on`` says which bound did, because "raise the limit" and "just
    call again" are opposite responses to identically-shaped results.

    The returned ``cursor`` is the input to the next call, so a full pass is a
    handful of curls rather than one request that must not time out. The census
    is built as a cursor rail precisely because the whole-population aggregate
    times out (CAL-P066's Seq Scan finding) — re-confirmed this window, where a
    SINGLE category still hit ``statement_timeout`` while a 400-market page
    returned in 562 ms. Nothing here re-attempts the aggregate.

    **Composes rather than replaces.** Each call merges into the persisted
    partial, so an interrupted pass resumes instead of restarting. ``reset=true``
    is the explicit way to throw that away — needed when the population predicate
    changes, and dangerous enough to require asking.

    The artifact is written on EVERY call including an incomplete one, carrying
    ``usable_as_denominator``. That flag is what
    :func:`app.routes.calibration.load_provability_census` gates on: a partial
    denominator is smaller than the truth, which inflates every graded share and
    would flip cells from NOT-PROVABLE to *provable* — the one direction this
    rule must never fail in. So a partial census is persisted (to resume from)
    and still refused (as a divisor). Read-only against market data: it writes
    one Redis key and mutates nothing (gotcha #21).
    """
    _check_admin_secret(secret, request=request)

    import json as _json
    from app.tasks.calibration_graded_share import run_graded_share_census
    from app.tasks.redis_state import get_redis_client
    from app.routes.calibration import GRADED_SHARE_CACHE_KEY

    prior = None
    start_cursor = 0
    rc = None
    try:
        rc = get_redis_client()
        raw = None if reset else rc.get(GRADED_SHARE_CACHE_KEY)
        if raw:
            prior = _json.loads(raw)
            start_cursor = int(prior.get("cursor") or 0)
    except Exception as exc:  # noqa: BLE001
        # A prior we could not read is a prior we must not silently drop: say so
        # in the response rather than restarting from 0 and reporting a smaller
        # census as if it were a fresh full one.
        return {
            "status": "error",
            "stage": "read_prior",
            "detail": str(exc)[:200],
            "hint": "pass reset=true to deliberately start a new census from cursor 0",
        }

    payload = await run_graded_share_census(
        db,
        max_pages=max_pages,
        start_cursor=start_cursor,
        prior=prior,
        deadline_s=deadline_s,
    )

    write = "ok"
    try:
        if rc is None:
            rc = get_redis_client()
        # 14 days: long enough that a multi-call pass cannot expire mid-flight,
        # short enough that an abandoned partial does not become permanent.
        rc.setex(GRADED_SHARE_CACHE_KEY, 14 * 24 * 3600, _json.dumps(payload))
    except Exception as exc:  # noqa: BLE001 — reported, never swallowed
        write = f"failed: {str(exc)[:160]}"

    return {
        "status": "ok" if write == "ok" else "computed_not_persisted",
        "artifact_write": write,
        "resumed_from": start_cursor,
        "cursor": payload.get("cursor"),
        "complete": payload.get("complete"),
        "usable_as_denominator": payload.get("usable_as_denominator"),
        "reason": payload.get("reason"),
        "stopped_on": payload.get("stopped_on"),
        "pages_ok": payload.get("pages_ok"),
        "pages_failed": payload.get("pages_failed"),
        "failed_ranges": payload.get("failed_ranges"),
        "elapsed_s": payload.get("elapsed_s"),
        "categories": len(payload.get("by_category") or {}),
        "by_category": payload.get("by_category"),
        # The next call, spelled out — an attended rail whose operator has to
        # reconstruct its own resume argument gets run once and abandoned.
        "next_call": (
            None
            if payload.get("exhausted")
            else (
                "POST /api/admin/calibration/graded-share-census"
                f"?max_pages={max_pages}&deadline_s={deadline_s}"
            )
        ),
    }


@router.get("/calibration/mce")
async def calibration_mce_summary(
    request: Request,
    secret: str = Query(None),
    bust: bool = Query(False, description="Queue an async calibration recompute, then serve the cache"),
    threshold: float = Query(5.0, description="pp threshold for the by-category high-MCE count"),
):
    """Fast poly / by-category calibration MCE read (L2-70, #145 follow-up).

    The sync coverage-audit 503s at the 30s router limit. This serves the MCE
    breakdown that ``precompute_calibration_main`` already computes and caches in
    Redis (``bainluck:calibration:main``, hourly) — so poly / by-category MCE is
    readable in seconds. Pass ``bust=true`` to queue an immediate recompute right
    after a regrade (instead of waiting for the hourly precompute), then re-GET in
    a couple of minutes. Read-only: no calibration logic here, just a focused view
    over the cached buckets.
    """
    _check_admin_secret(secret, request=request)

    import json as _json
    from datetime import datetime, timezone
    from app.tasks.redis_state import get_redis_client

    if bust:
        # Queue an immediate recompute on the dedicated heavy-compute worker (#224)
        # — same lane the /calibration/recompute trigger and the hourly beat use.
        from app.tasks import celery_app
        _safe_send_task("app.tasks.precompute_calibration_main", queue="heavy")

    payload = None
    try:
        _rc = get_redis_client()
        cached = _rc.get("bainluck:calibration:main")
        if cached:
            payload = _json.loads(cached)
    except Exception:
        payload = None

    if not payload:
        raise HTTPException(
            status_code=202,
            detail="No cached calibration yet. precompute_calibration_main runs "
                   "hourly; use bust=true to queue an immediate recompute and retry "
                   "in a couple of minutes.",
        )

    by_source = payload.get("by_source") or []
    by_category = payload.get("by_category") or []
    poly = next(
        (s for s in by_source if (s.get("source") or "").lower() == "polymarket"),
        None,
    )

    # L2-77 (ops r125): the ship-gate ">5pp" list is keyed to ECE (n-weighted, the
    # honest metric), NOT equal-weighted MCE — a thin bucket must not count like a
    # 20K-outcome one (the r108 artifact class). `ece` is the by_category field
    # (falls back to the legacy `mce` field, which already held the weighted value).
    # Rows carry n + both metrics so the gate is unambiguous and n is never None.
    def _ece(c):
        v = c.get("ece")
        if v is None:
            v = c.get("mce")  # pre-L2-73 payloads: `mce` held the weighted value
        return v if isinstance(v, (int, float)) else None

    def _mce_worst(c):
        v = c.get("mce_worst")
        if v is None:
            v = c.get("mce_unweighted")
        return v if isinstance(v, (int, float)) else None

    high = [
        {
            "category": c.get("category"),
            "ece": _ece(c),
            "mce_worst": _mce_worst(c),
            "n": c.get("n") if c.get("n") is not None else c.get("outcomes"),
        }
        for c in by_category
        if (_ece(c) or 0) > threshold
    ]
    high.sort(key=lambda x: x["ece"] if isinstance(x["ece"], (int, float)) else 0, reverse=True)

    # Transition/comparison: how many categories the OLD equal-weighted MCE gate
    # would flag (the artifact set — e.g. baseball_mlb worst-bucket 15pp but ECE
    # ~2pp). Kept so the shift ECE-vs-MCE is visible, never silent.
    high_mce_unweighted_count = sum(1 for c in by_category if (_mce_worst(c) or 0) > threshold)

    # L2-77 Item 2: D5-prep chart index — every rendered calibration chart (each
    # source + each category) with its ECE + n + thin-bucket share, the checklist
    # the screenshot ceremony walks. thin_share = fraction of a group's probability
    # buckets below the chart's n-floor (30, matching CalibrationChart).
    _THIN_FLOOR = 30
    _buckets = payload.get("buckets") or []

    def _thin_share(match) -> float | None:
        agg: dict = {}
        for b in _buckets:
            if not match(b):
                continue
            idx = b.get("bucket_idx")
            agg[idx] = agg.get(idx, 0) + (b.get("n") or 0)
        if not agg:
            return None
        return round(sum(1 for v in agg.values() if v < _THIN_FLOOR) / len(agg), 3)

    chart_index = []
    for s in by_source:
        src = s.get("source")
        chart_index.append({
            "chart": "source", "key": src, "ece": _ece(s),
            "n": s.get("n") if s.get("n") is not None else s.get("outcomes"),
            "thin_share": _thin_share(lambda b, k=src: b.get("source") == k),
        })
    for c in by_category:
        cat = c.get("category")
        chart_index.append({
            "chart": "category", "key": cat, "ece": _ece(c),
            "n": c.get("n") if c.get("n") is not None else c.get("outcomes"),
            "thin_share": _thin_share(lambda b, k=cat: b.get("category") == k),
        })

    generated_at = payload.get("generated_at")
    age_seconds = None
    if generated_at:
        try:
            ts = datetime.fromisoformat(str(generated_at).replace("Z", "+00:00"))
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=timezone.utc)
            age_seconds = round((datetime.now(timezone.utc) - ts).total_seconds())
        except (ValueError, TypeError, AttributeError):
            age_seconds = None

    return {
        "poly_mce": poly.get("mce") if poly else None,
        "poly_outcomes": poly.get("outcomes") if poly else None,
        "by_source": by_source,
        "by_category": by_category,
        "high_mce_categories": high,
        "high_mce_count": len(high),  # ECE-keyed (the honest ship-gate)
        "high_mce_unweighted_count": high_mce_unweighted_count,  # equal-weighted (artifact) — transition
        "gate_metric": "ece",
        "chart_index": chart_index,  # L2-77 Item 2: D5 screenshot checklist
        "threshold_pp": threshold,
        "total_outcomes": payload.get("total_outcomes"),
        "generated_at": generated_at,
        "cache_age_seconds": age_seconds,
        "queued_recompute": bool(bust),
    }


async def _diagnose_stuck_winners(db: AsyncSession) -> dict:
    """Why are is_winner backfills stuck? Categorize the blockers."""
    # Polymarket: check current_probability distribution on stuck markets
    poly_diag = await db.execute(text("""
        WITH stuck AS (
            SELECT fm.id AS market_id, fm.source
            FROM futures_markets fm
            WHERE fm.status = 'resolved'
              AND NOT EXISTS (
                  SELECT 1 FROM futures_outcomes fo
                  WHERE fo.market_id = fm.id AND fo.is_winner = true
              )
        ),
        outcome_status AS (
            SELECT s.source, fo.market_id,
                COUNT(*) AS total,
                COUNT(*) FILTER (WHERE fo.current_probability >= 0.95) AS at_one,
                COUNT(*) FILTER (WHERE fo.current_probability <= 0.05) AS at_zero,
                COUNT(*) FILTER (WHERE fo.current_probability IS NULL) AS null_prob,
                COUNT(*) FILTER (WHERE fo.current_probability > 0.05
                                   AND fo.current_probability < 0.95) AS midrange
            FROM stuck s
            JOIN futures_outcomes fo ON fo.market_id = s.market_id
            GROUP BY s.source, fo.market_id
        )
        SELECT source,
            COUNT(*) AS stuck_markets,
            COUNT(*) FILTER (WHERE at_one >= 1 AND midrange = 0 AND null_prob = 0) AS cleanly_resolved,
            COUNT(*) FILTER (WHERE midrange > 0) AS has_midrange_probs,
            COUNT(*) FILTER (WHERE null_prob > 0 AND midrange = 0) AS has_null_probs,
            COUNT(*) FILTER (WHERE total = at_zero AND at_one = 0) AS all_losers_no_winner,
            ROUND(AVG(total), 1) AS avg_outcomes
        FROM outcome_status
        GROUP BY source
        ORDER BY source
    """))
    poly_rows = poly_diag.all()

    # Sample stuck Polymarket markets with midrange probabilities
    sample = await db.execute(text("""
        WITH stuck AS (
            SELECT fm.id, fm.name, fm.source
            FROM futures_markets fm
            WHERE fm.status = 'resolved'
              AND fm.source IN ('polymarket', 'kalshi')
              AND NOT EXISTS (
                  SELECT 1 FROM futures_outcomes fo
                  WHERE fo.market_id = fm.id AND fo.is_winner = true
              )
            LIMIT 5000
        )
        SELECT s.source, s.name,
            ARRAY_AGG(
                fo.name || '=' || ROUND(fo.current_probability::numeric, 3)
                ORDER BY fo.current_probability DESC NULLS LAST
            ) AS outcome_probs
        FROM stuck s
        JOIN futures_outcomes fo ON fo.market_id = s.id
        WHERE fo.current_probability > 0.05 AND fo.current_probability < 0.95
        GROUP BY s.source, s.name, s.id
        ORDER BY RANDOM()
        LIMIT 10
    """))

    # Snapshot distribution for stuck midrange markets — how much trading actually happened?
    snap_dist = await db.execute(text("""
        WITH stuck AS (
            SELECT fm.id AS mid, fm.source
            FROM futures_markets fm
            JOIN futures_outcomes fo ON fo.market_id = fm.id
            WHERE fm.status = 'resolved' AND fo.current_probability IS NOT NULL
            GROUP BY fm.id, fm.source
            HAVING SUM(CASE WHEN fo.is_winner THEN 1 ELSE 0 END) = 0
               AND MAX(fo.current_probability) BETWEEN 0.10 AND 0.95
        ),
        outcome_snaps AS (
            SELECT st.source, fo.id AS oid,
                   fo.calibration_probability AS cp,
                   fo.opening_probability AS op,
                   (SELECT COUNT(*) FROM futures_odds_snapshots fos
                    WHERE fos.outcome_id = fo.id) AS snaps
            FROM stuck st JOIN futures_outcomes fo ON fo.market_id = st.mid
        )
        SELECT source, COUNT(*) AS total_outcomes,
               COUNT(*) FILTER(WHERE snaps = 0) AS snap_0,
               COUNT(*) FILTER(WHERE snaps BETWEEN 1 AND 2) AS snap_1_2,
               COUNT(*) FILTER(WHERE snaps BETWEEN 3 AND 5) AS snap_3_5,
               COUNT(*) FILTER(WHERE snaps BETWEEN 6 AND 20) AS snap_6_20,
               COUNT(*) FILTER(WHERE snaps BETWEEN 21 AND 100) AS snap_21_100,
               COUNT(*) FILTER(WHERE snaps > 100) AS snap_100_plus,
               COUNT(*) FILTER(WHERE cp IS NULL) AS cal_null,
               COUNT(*) FILTER(WHERE cp IS NOT NULL AND op IS NOT NULL AND cp = op) AS cal_eq_open,
               ROUND(AVG(snaps)::numeric, 1) AS avg_snaps,
               PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY snaps) AS median_snaps
        FROM outcome_snaps GROUP BY source ORDER BY source
    """))

    # Category breakdown for stuck markets
    cat_breakdown = await db.execute(text("""
        WITH stuck AS (
            SELECT fm.id, fm.source, fm.category, fm.llm_sport_category
            FROM futures_markets fm
            JOIN futures_outcomes fo ON fo.market_id = fm.id
            WHERE fm.status = 'resolved' AND fo.current_probability IS NOT NULL
            GROUP BY fm.id, fm.source, fm.category, fm.llm_sport_category
            HAVING SUM(CASE WHEN fo.is_winner THEN 1 ELSE 0 END) = 0
               AND MAX(fo.current_probability) BETWEEN 0.10 AND 0.95
        )
        SELECT source, COALESCE(llm_sport_category, category, 'null') AS cat,
               COUNT(*) AS markets
        FROM stuck GROUP BY source, cat ORDER BY source, markets DESC
    """))

    return {
        "by_source": [
            {
                "source": r.source,
                "stuck_markets": r.stuck_markets,
                "cleanly_resolved_but_missed": r.cleanly_resolved,
                "has_midrange_probs": r.has_midrange_probs,
                "has_null_probs": r.has_null_probs,
                "all_losers_no_winner": r.all_losers_no_winner,
                "avg_outcomes": float(r.avg_outcomes),
            }
            for r in poly_rows
        ],
        "midrange_samples": [
            {"source": r.source, "name": r.name, "probs": r.outcome_probs}
            for r in sample.all()
        ],
        "snapshot_distribution": [
            {
                "source": r.source,
                "total_outcomes": r.total_outcomes,
                "snap_0": r.snap_0,
                "snap_1_2": r.snap_1_2,
                "snap_3_5": r.snap_3_5,
                "snap_6_20": r.snap_6_20,
                "snap_21_100": r.snap_21_100,
                "snap_100_plus": r.snap_100_plus,
                "cal_null": r.cal_null,
                "cal_eq_open": r.cal_eq_open,
                "avg_snaps": float(r.avg_snaps) if r.avg_snaps else 0,
                "median_snaps": float(r.median_snaps) if r.median_snaps else 0,
            }
            for r in snap_dist.all()
        ],
        "category_breakdown": [
            {"source": r.source, "category": r.cat, "markets": r.markets}
            for r in cat_breakdown.all()
        ],
    }


@router.get("/calibration/resolution-status")
async def calibration_resolution_status(
    request: Request, secret: str = Query(None),
    db: AsyncSession = Depends(get_db),
):
    """Quick status: how many markets can we resolve, by type?"""
    _check_admin_secret(secret, request=request)

    # Box score coverage
    bs = await db.execute(text("""
        SELECT
            COUNT(*) FILTER (WHERE espn_id IS NOT NULL) AS has_espn_id,
            COUNT(*) FILTER (WHERE box_score_data IS NOT NULL
                AND box_score_data->>'error' IS NULL) AS has_real_boxscore,
            COUNT(*) FILTER (WHERE box_score_data IS NOT NULL
                AND box_score_data->>'error' IS NOT NULL) AS marked_unavailable,
            COUNT(*) FILTER (WHERE espn_id IS NOT NULL AND box_score_data IS NULL) AS needs_backfill,
            COUNT(*) AS total
        FROM events WHERE status IN ('completed', 'closed')
    """))
    bs_row = bs.one()

    # Kalshi markets — simple counts by category
    res = await db.execute(text("""
        SELECT
            fm.llm_sport_category AS cat,
            COUNT(*) AS markets,
            COUNT(*) FILTER (WHERE fm.event_id IS NOT NULL) AS linked
        FROM futures_markets fm
        WHERE fm.source = 'kalshi' AND fm.status = 'resolved'
        GROUP BY fm.llm_sport_category
        ORDER BY markets DESC
    """))

    return {
        "espn_box_score_coverage": {
            "has_espn_id": bs_row.has_espn_id,
            "has_real_boxscore": bs_row.has_real_boxscore,
            "marked_unavailable": bs_row.marked_unavailable,
            "needs_backfill": bs_row.needs_backfill,
            "total_completed": bs_row.total,
        },
        "kalshi_by_category": [
            {"category": r.cat or "null", "markets": r.markets, "linked": r.linked}
            for r in res.all()
        ],
        "espn_unavailable_breakdown": await _espn_unavailable_breakdown(db),
    }


async def _espn_unavailable_breakdown(db):
    """Why are ESPN box scores unavailable? Retention or coverage?"""
    result = await db.execute(text("""
        SELECT s.key AS sport,
               COUNT(*) AS total,
               MIN(e.commence_time) AS earliest,
               MAX(e.commence_time) AS latest
        FROM events e
        JOIN sports s ON s.id = e.sport_id
        WHERE e.status IN ('completed', 'closed')
          AND e.espn_id IS NOT NULL
          AND e.box_score_data IS NOT NULL
          AND e.box_score_data->>'error' = 'not_available'
        GROUP BY s.key
        ORDER BY total DESC
    """))
    rows = result.all()
    return [
        {
            "sport": r.sport,
            "count": r.total,
            "earliest": str(r.earliest)[:10] if r.earliest else None,
            "latest": str(r.latest)[:10] if r.latest else None,
        }
        for r in rows
    ]


@router.get("/calibration/coverage-audit")
async def calibration_coverage_audit(
    request: Request, secret: str = Query(None),
    db: AsyncSession = Depends(get_db),
):
    """Complete audit of what's in the DB vs what enters calibration.

    Shows every (source, category) combination with outcome counts at each
    filter gate, so we can see exactly what's being dropped and why.
    """
    _check_admin_secret(secret, request=request)

    # Gate-by-gate funnel for futures outcomes
    futures_funnel = await db.execute(text("""
        SELECT
            fm.source,
            COALESCE(fm.llm_sport_category, fm.category, 'uncategorized') AS cat,
            COUNT(*) AS total_resolved_outcomes,
            COUNT(*) FILTER (
                WHERE fo.opening_probability IS NOT NULL
                  AND fo.opening_probability > 0 AND fo.opening_probability < 1
            ) AS has_opening_prob,
            COUNT(*) FILTER (
                WHERE fo.current_probability IS NOT NULL
                  AND (fo.current_probability >= 0.95 OR fo.current_probability <= 0.05)
            ) AS has_current_extreme,
            COUNT(*) FILTER (
                WHERE fo.opening_probability IS NOT NULL
                  AND fo.opening_probability > 0 AND fo.opening_probability < 1
                  AND fo.current_probability IS NOT NULL
                  AND (fo.current_probability >= 0.95 OR fo.current_probability <= 0.05)
            ) AS passes_both_gates,
            COUNT(*) FILTER (
                WHERE fo.opening_probability IS NULL
                  OR fo.opening_probability <= 0 OR fo.opening_probability >= 1
            ) AS dropped_no_opening,
            COUNT(*) FILTER (
                WHERE fo.opening_probability IS NOT NULL
                  AND fo.opening_probability > 0 AND fo.opening_probability < 1
                  AND (fo.current_probability IS NULL
                       OR (fo.current_probability > 0.05 AND fo.current_probability < 0.95))
            ) AS dropped_current_midrange,
            COUNT(*) FILTER (
                WHERE fo.is_winner = true
            ) AS has_is_winner
        FROM futures_markets fm
        JOIN futures_outcomes fo ON fo.market_id = fm.id
        WHERE fm.status = 'resolved'
        GROUP BY fm.source, cat
        ORDER BY total_resolved_outcomes DESC
    """))

    # Events table coverage (Odds API moneyline/spreads/totals)
    events_coverage = await db.execute(text("""
        SELECT
            s.key AS sport,
            COUNT(*) AS completed_events,
            COUNT(*) FILTER (
                WHERE COALESCE(e.closing_home_probability, e.opening_home_probability) IS NOT NULL
            ) AS has_moneyline,
            COUNT(*) FILTER (
                WHERE e.closing_home_spread IS NOT NULL
                  AND e.closing_home_spread_odds IS NOT NULL
                  AND e.closing_away_spread_odds IS NOT NULL
            ) AS has_spread,
            COUNT(*) FILTER (
                WHERE e.closing_over_under IS NOT NULL
                  AND e.closing_over_odds IS NOT NULL
                  AND e.closing_under_odds IS NOT NULL
            ) AS has_total,
            COUNT(*) FILTER (
                WHERE e.home_score IS NOT NULL AND e.away_score IS NOT NULL
            ) AS has_scores
        FROM events e
        JOIN sports s ON s.id = e.sport_id
        WHERE e.status IN ('completed', 'closed')
        GROUP BY s.key
        ORDER BY completed_events DESC
    """))

    # Per-bookmaker odds_snapshot coverage — lightweight estimate
    bookmaker_coverage = await db.execute(text("""
        SELECT
            (SELECT COUNT(*) FROM events WHERE status IN ('completed', 'closed')) AS completed_events,
            (SELECT COUNT(DISTINCT bookmaker) FROM odds_snapshots LIMIT 100) AS unique_bookmakers
    """))
    bm_row = bookmaker_coverage.one()

    return {
        "futures_funnel": [
            {
                "source": r.source,
                "category": r.cat,
                "total_resolved": r.total_resolved_outcomes,
                "has_opening_prob": r.has_opening_prob,
                "has_current_extreme": r.has_current_extreme,
                "passes_both_gates": r.passes_both_gates,
                "dropped_no_opening": r.dropped_no_opening,
                "dropped_current_midrange": r.dropped_current_midrange,
                "has_is_winner": r.has_is_winner,
                "drop_pct": round(100 * (1 - r.passes_both_gates / max(r.total_resolved_outcomes, 1)), 1),
            }
            for r in futures_funnel.all()
        ],
        "events_coverage": [
            {
                "sport": r.sport,
                "completed_events": r.completed_events,
                "has_moneyline": r.has_moneyline,
                "has_spread": r.has_spread,
                "has_total": r.has_total,
                "has_scores": r.has_scores,
                "moneyline_cal_points": r.has_moneyline * 2,
                "spread_cal_points": r.has_spread,
                "total_cal_points": r.has_total,
            }
            for r in events_coverage.all()
        ],
        "odds_snapshot_potential": {
            "completed_events": bm_row.completed_events,
            "unique_bookmakers": bm_row.unique_bookmakers,
            "estimated_per_book_cal_points": bm_row.completed_events * bm_row.unique_bookmakers * 2,
            "note": "Per-bookmaker closing lines NOT yet in calibration.",
        },
    }


@router.post("/calibration/tag-guesses")
async def tag_guesses(
    request: Request, secret: str = Query(None),
    db: AsyncSession = Depends(get_db_rw),
):
    """Tag midrange untagged outcomes as pass2_guess."""
    _check_admin_secret(secret, request=request)

    count = await db.execute(text("""
        SELECT COUNT(*) FROM futures_outcomes fo
        JOIN futures_markets fm ON fo.market_id = fm.id
        WHERE fm.status = 'resolved'
          AND fo.resolution_source IS NULL
          AND fo.is_winner = true
          AND (fo.current_probability IS NULL
               OR (fo.current_probability > 0.05 AND fo.current_probability < 0.95))
    """))
    should_match = count.scalar()

    try:
        r = await db.execute(text("""
            UPDATE futures_outcomes fo
            SET resolution_source = 'pass2_guess'
            WHERE fo.id IN (
                SELECT fo2.id FROM futures_outcomes fo2
                JOIN futures_markets fm ON fo2.market_id = fm.id
                WHERE fm.status = 'resolved'
                  AND fo2.resolution_source IS NULL
                  AND fo2.is_winner = true
                  AND (fo2.current_probability IS NULL
                       OR (fo2.current_probability > 0.05 AND fo2.current_probability < 0.95))
                LIMIT 50000
            )
        """))
        await db.commit()
        return {"should_match": should_match, "updated": r.rowcount, "error": None}
    except Exception as e:
        return {"should_match": should_match, "updated": 0, "error": str(e)}


@router.post("/calibration/test-retrotag")
async def test_retrotag(
    request: Request, secret: str = Query(None),
    db: AsyncSession = Depends(get_db_rw),
):
    """Test the retroactive tagging query directly."""
    _check_admin_secret(secret, request=request)

    # First count how many SHOULD match
    count = await db.execute(text("""
        SELECT COUNT(*) FROM futures_outcomes fo
        JOIN futures_markets fm ON fo.market_id = fm.id
        WHERE fm.status = 'resolved'
          AND fo.resolution_source IS NULL
          AND fo.current_probability IS NOT NULL
          AND (fo.current_probability >= 0.95 OR fo.current_probability <= 0.05)
    """))
    should_match = count.scalar()

    # Now try the actual update (small batch)
    try:
        r = await db.execute(text("""
            UPDATE futures_outcomes fo
            SET resolution_source = 'clean_resolution'
            WHERE fo.id IN (
                SELECT fo2.id FROM futures_outcomes fo2
                JOIN futures_markets fm ON fo2.market_id = fm.id
                WHERE fm.status = 'resolved'
                  AND fo2.resolution_source IS NULL
                  AND fo2.current_probability IS NOT NULL
                  AND (fo2.current_probability >= 0.95 OR fo2.current_probability <= 0.05)
                LIMIT 50000
            )
        """))
        await db.commit()
        return {
            "should_match": should_match,
            "actually_updated": r.rowcount,
            "error": None,
        }
    except Exception as e:
        return {
            "should_match": should_match,
            "actually_updated": 0,
            "error": str(e),
        }


@router.get("/calibration/decomposition")
async def calibration_decomposition(
    request: Request, secret: str = Query(None),
    db: AsyncSession = Depends(get_db),
):
    """Full quality funnel by source × league × market_type × age.

    Shows N, opening derivation, resolution source breakdown, and
    whether we're capturing forward for each cell.
    """
    _check_admin_secret(secret, request=request)

    result = await db.execute(text("""
        SELECT
            fm.source,
            COALESCE(fm.llm_sport_category, 'uncategorized') AS sport,
            COALESCE(
                CASE WHEN fm.llm_league IS NOT NULL THEN fm.llm_league
                     WHEN s.key IS NOT NULL THEN s.key
                     ELSE NULL END,
                'unknown'
            ) AS league,
            CASE
                WHEN fm.updated_at >= NOW() - INTERVAL '7 days' THEN '7d'
                WHEN fm.updated_at >= NOW() - INTERVAL '30 days' THEN '30d'
                WHEN fm.updated_at >= NOW() - INTERVAL '90 days' THEN '90d'
                ELSE '91d+'
            END AS age,
            COUNT(*) AS total_outcomes,
            COUNT(*) FILTER (
                WHERE fo.opening_probability IS NOT NULL
                  AND fo.opening_probability > 0 AND fo.opening_probability < 1
            ) AS has_opening,
            COUNT(*) FILTER (WHERE fo.is_winner = true) AS has_winner,
            COUNT(*) FILTER (WHERE fo.resolution_source IS NOT NULL) AS has_resolution_tag,
            COUNT(*) FILTER (WHERE fo.resolution_source = 'api_settlement') AS res_api,
            COUNT(*) FILTER (WHERE fo.resolution_source = 'game_score') AS res_score,
            COUNT(*) FILTER (WHERE fo.resolution_source = 'box_score') AS res_boxscore,
            COUNT(*) FILTER (WHERE fo.resolution_source = 'scoring_plays') AS res_plays,
            COUNT(*) FILTER (WHERE fo.resolution_source = 'leaderboard') AS res_leaderboard,
            COUNT(*) FILTER (WHERE fo.resolution_source = 'clean_resolution') AS res_clean,
            COUNT(*) FILTER (WHERE fo.resolution_source = 'pass2_guess') AS res_guess,
            COUNT(*) FILTER (WHERE fo.resolution_source = 'pass3_threshold') AS res_threshold,
            COUNT(*) FILTER (WHERE fo.resolution_source = 'settlement_sync') AS res_sync,
            COUNT(*) FILTER (WHERE fo.resolution_source IS NULL AND fo.is_winner = true) AS res_untagged,
            COUNT(*) FILTER (WHERE fo.opening_source = 'bid_ask_midpoint') AS open_bidask,
            COUNT(*) FILTER (WHERE fo.opening_source = 'first_snapshot') AS open_snapshot,
            COUNT(*) FILTER (WHERE fo.opening_source IS NULL AND fo.opening_probability IS NOT NULL) AS open_untagged
        FROM futures_outcomes fo
        JOIN futures_markets fm ON fm.id = fo.market_id
        LEFT JOIN events e ON e.id = fm.event_id
        LEFT JOIN sports s ON s.id = e.sport_id
        WHERE fm.status = 'resolved'
        GROUP BY fm.source, sport, league, age
        HAVING COUNT(*) >= 20
        ORDER BY total_outcomes DESC
    """))

    rows = result.all()
    cells = []
    for r in rows:
        authoritative = r.res_api + r.res_score + r.res_boxscore + r.res_plays + r.res_leaderboard + r.res_clean
        guess = r.res_guess + r.res_threshold
        guess_pct = round(100 * guess / max(r.has_winner, 1), 1) if r.has_winner > 0 else 0
        cells.append({
            "source": r.source,
            "sport": r.sport,
            "league": r.league,
            "age": r.age,
            "total": r.total_outcomes,
            "has_opening": r.has_opening,
            "has_winner": r.has_winner,
            "resolution": {
                "api_settlement": r.res_api,
                "game_score": r.res_score,
                "box_score": r.res_boxscore,
                "scoring_plays": r.res_plays,
                "leaderboard": r.res_leaderboard,
                "clean_resolution": r.res_clean,
                "pass2_guess": r.res_guess,
                "pass3_threshold": r.res_threshold,
                "settlement_sync": r.res_sync,
                "untagged": r.res_untagged,
            },
            "opening": {
                "bid_ask_midpoint": r.open_bidask,
                "first_snapshot": r.open_snapshot,
                "untagged": r.open_untagged,
            },
            "authoritative_pct": round(100 * authoritative / max(r.has_winner, 1), 1) if r.has_winner > 0 else 0,
            "guess_pct": guess_pct,
            "flag": guess_pct > 20,
        })

    # Summary stats
    total = sum(c["total"] for c in cells)
    total_winners = sum(c["has_winner"] for c in cells)
    total_auth = sum(c["resolution"]["api_settlement"] + c["resolution"]["game_score"] + c["resolution"]["box_score"] + c["resolution"]["scoring_plays"] + c["resolution"]["leaderboard"] + c["resolution"]["clean_resolution"] for c in cells)
    total_guess = sum(c["resolution"]["pass2_guess"] + c["resolution"]["pass3_threshold"] for c in cells)
    flagged = [c for c in cells if c["flag"]]

    # MCE per source × sport (for outcomes actually in calibration)
    mce_result = await db.execute(text("""
        SELECT
            fm.source,
            COALESCE(fm.llm_sport_category, 'uncategorized') AS sport,
            LEAST(FLOOR(COALESCE(fo.calibration_probability, fo.opening_probability) * 10)::int, 9) AS bucket,
            COUNT(*) AS n,
            SUM(CASE WHEN fo.is_winner THEN 1 ELSE 0 END) AS winners,
            AVG(COALESCE(fo.calibration_probability, fo.opening_probability)) AS avg_prob
        FROM futures_outcomes fo
        JOIN futures_markets fm ON fm.id = fo.market_id
        WHERE fm.status = 'resolved'
          AND fo.opening_probability IS NOT NULL
          AND fo.opening_probability > 0 AND fo.opening_probability < 1
          AND (fo.resolution_source IS NULL
               OR fo.resolution_source NOT IN ('pass2_guess', 'pass3_threshold'))
        GROUP BY fm.source, sport, bucket
        HAVING COUNT(*) >= 10
    """))
    mce_rows = mce_result.all()

    # Compute MCE per source × sport
    mce_cells: dict = {}
    for r in mce_rows:
        key = f"{r.source}|{r.sport}"
        if key not in mce_cells:
            mce_cells[key] = {"source": r.source, "sport": r.sport, "buckets": {}, "total_n": 0}
        mce_cells[key]["buckets"][r.bucket] = {
            "n": r.n, "winners": r.winners, "avg_prob": float(r.avg_prob),
        }
        mce_cells[key]["total_n"] += r.n

    mce_by_cell = []
    for key, cell in sorted(mce_cells.items(), key=lambda x: -x[1]["total_n"]):
        ae = 0; nb = 0
        for b in cell["buckets"].values():
            if b["n"] < 5:
                continue
            actual = b["winners"] / b["n"]
            ae += abs(actual - b["avg_prob"])
            nb += 1
        if nb > 0:
            mce_by_cell.append({
                "source": cell["source"],
                "sport": cell["sport"],
                "mce_pp": round(ae / nb * 100, 1),
                "n": cell["total_n"],
                "buckets_used": nb,
            })

    return {
        "summary": {
            "total_outcomes": total,
            "total_with_winner": total_winners,
            "authoritative_resolutions": total_auth,
            "guess_resolutions": total_guess,
            "flagged_cells": len(flagged),
        },
        "cells": cells[:100],
        "flagged": flagged[:20],
        "mce_by_source_sport": mce_by_cell[:30],
    }


@router.post("/backfill-calibration-prices")
async def trigger_calibration_prices(
    request: Request, secret: str = Query(None),
):
    """Queue the calibration_probability computation as a background Celery task."""
    _check_admin_secret(secret, request=request)

    from app.tasks import celery_app
    result = _safe_send_task("app.tasks.compute_calibration_prices")
    return {"status": "queued", "task_id": str(result.id)}


import re as _re

from app.utils.sql_read_guard import MUTATING_RE as _MUTATING_RE  # still used by GET /query
from app.utils.sql_read_guard import (
    SqlGuardError,
    assert_executable_for_analyze,
    assert_no_operational_functions,
    assert_read_only,
    build_explain_sql,
    cap_plan_payload,
    classify_db_error,
    explain_mode_label,
    fingerprint_statement,
    needs_limit_wrap,
    resolve_explain_timeout_ms,
    resolve_row_cap,
)


class _DbQueryRequest(BaseModel):
    # LAT-P020: an unknown field must be a HARD ERROR, never a silent 200.
    #
    # Pydantic's default is extra="ignore", and that default made this endpoint
    # lie about its own capabilities. Before the rail below existed, a caller
    # sending `explain: true` got HTTP 200 with the field DROPPED and the query
    # EXECUTED ANYWAY — indistinguishable, by status code, from a server that
    # honoured the request. LAT-P020's Phase-0 gate checked the status code,
    # read the rail as present, and sent the lane down a scope it could not run.
    # It took discriminating with `timeout_ms`/`analyze` — which must error when
    # the rail is live and instead returned rows — to see the truth.
    #
    # This is gotcha #53 in request clothing: the same response shape for "I did
    # what you asked" and "I ignored what you asked" lets a caller infer a
    # capability that is not there. A capability probe is only meaningful if the
    # server refuses what it cannot do.
    model_config = ConfigDict(extra="forbid")

    sql: str
    limit: int = 500
    # LAT-P019 (#1619): plan support. `explain` never appears in `sql` — the caller
    # supplies a plain SELECT and the server composes the EXPLAIN around it, so the
    # SELECT/WITH allowlist is untouched by this addition. See app/utils/sql_read_guard.
    explain: bool = False
    analyze: bool = False
    timeout_ms: Optional[int] = None


@router.post("/db-query")
async def admin_db_query(
    request: Request,
    body: _DbQueryRequest,
    secret: str = Query(None),
    db: AsyncSession = Depends(get_db),
):
    """Run a read-only SQL query via POST (SQL stays out of URL/access logs).

    Safety layers (all of them pure functions in `app/utils/sql_read_guard`):
    1. Must start with SELECT or WITH (no mutations)
    2. No semicolons except trailing (no multi-statement)
    3. READ ONLY transaction
    4. 10s statement timeout
    5. Server-side row cap (min of request limit, 1000)

    `explain: true` returns a query PLAN instead of rows (LAT-P019, #1619). The plan
    path adds no way to reach the database that the row path did not already have:
    the same guards run first, the same READ ONLY transaction wraps it, and the
    EXPLAIN keyword is composed server-side rather than accepted from the caller.

    Plan-without-ANALYZE is the useful mode and the safe one: it does not execute the
    statement, which is exactly why it works on the queries worth investigating — a
    statement that always hits the timeout still yields a plan, because planning it
    costs nothing. `analyze: true` DOES execute, and is gated accordingly.

    LAT-P027 (#1641) — three changes to what EXECUTES and what comes BACK:

    * Every executing path (rows AND `analyze`) refuses operational functions such as
      `pg_cancel_backend` and the advisory locks. `SET TRANSACTION READ ONLY` does not
      prevent those: their effects are not transactional. `analyze` additionally
      requires every call to be on a pure-function allowlist.
    * No response echoes the caller's SQL. `explain_sql` is replaced by
      `explain_mode` (server-composed) plus `sql_fingerprint`.
    * Plans are capped at `RESPONSE_CAP_BYTES` with an explicit `truncated` verdict,
      and errors return a typed `reason` plus a `correlation_id` — the full error is
      logged server-side, never returned.

    Plan-only remains ungated by the function allowlist, because it does not execute.
    Planning can constant-fold IMMUTABLE functions, but an immutable function is by
    definition side-effect free, and the volatile ones that matter here are never
    pre-evaluated by the planner.
    """
    # Function-local, matching this file's prevailing idiom (there are ~10 other
    # local `import json as _json` sites). A module-level `_json` here would be the
    # only one, and would sit under every function that already rebinds the name
    # locally — gotcha #7 territory for no benefit.
    import json as _json
    import time as _t
    import uuid as _uuid

    _check_admin_secret(secret, request=request)

    # Queue 315 Item 3. Logged AFTER auth (an unauthenticated probe is the rate
    # limiter's business, not the audit log's) and BEFORE the guards, so a query
    # rejected by sql_read_guard still leaves a trace — a rejected read attempt is
    # exactly the kind of thing an audit log exists to have recorded.
    audit_admin_call(request, kind="db_query", sql=body.sql)

    try:
        if body.analyze and not body.explain:
            raise SqlGuardError("`analyze` requires `explain: true`")
        # Refused rather than ignored: a timeout the caller set and the server
        # silently dropped is worse than an error, because the caller reads the
        # resulting duration as if the bound had applied.
        if body.timeout_ms is not None and not body.explain:
            raise SqlGuardError("`timeout_ms` is only supported with `explain: true`")

        if body.analyze:
            sql_stripped = assert_executable_for_analyze(body.sql)
        else:
            sql_stripped = assert_read_only(body.sql)
            # The row path EXECUTES too, and predates the plan rail. #1641 was
            # written up as an ANALYZE defect; gating only ANALYZE would leave the
            # same hole one JSON field away.
            if not body.explain:
                assert_no_operational_functions(sql_stripped)
    except SqlGuardError as e:
        raise HTTPException(status_code=400, detail=e.detail)

    row_cap = resolve_row_cap(body.limit)
    _start = _t.monotonic()
    fingerprint = fingerprint_statement(sql_stripped)

    def _fail(exc: Exception) -> HTTPException:
        """Typed, bounded refusal. The detail never quotes the caller or the DB.

        The correlation id is the whole mechanism: an operator who needs the real
        message reads it out of the logs by id, so the response can afford to say
        nothing. Truncating `str(e)` disclosed the first 500 characters, which is
        exactly where the failing statement fragment and its literals sit.
        """
        correlation_id = _uuid.uuid4().hex[:12]
        reason = classify_db_error(exc)
        logger.exception(
            "admin db-query failed: correlation_id=%s reason=%s fingerprint=%s",
            correlation_id,
            reason,
            fingerprint,
        )
        return HTTPException(
            status_code=400,
            detail={
                "error": "query_failed",
                "reason": reason,
                "correlation_id": correlation_id,
                "sql_fingerprint": fingerprint,
            },
        )

    if body.explain:
        timeout_ms = resolve_explain_timeout_ms(body.timeout_ms)
        explain_sql = build_explain_sql(sql_stripped, analyze=body.analyze)
        try:
            await db.execute(text("SET TRANSACTION READ ONLY"))
            await db.execute(text(f"SET LOCAL statement_timeout = '{timeout_ms}ms'"))
            # No LIMIT is appended here, deliberately. The row path wraps the
            # statement to cap the result set; doing that on the plan path would
            # return the plan of a DIFFERENT query than the one production runs,
            # which is the single way this rail could quietly mislead.
            raw = (await db.execute(text(explain_sql))).scalar()
            plan = _json.loads(raw) if isinstance(raw, (str, bytes)) else raw
            return {
                "explain": True,
                "analyzed": body.analyze,
                # `explain_sql` is GONE: it echoed the caller's complete statement,
                # literals included, into browser state and screenshots, and told the
                # caller nothing they did not already have. The mode is
                # server-composed; the fingerprint is what ties a plan to a
                # statement and one response to another.
                "explain_mode": explain_mode_label(analyze=body.analyze),
                "sql_fingerprint": fingerprint,
                "statement_timeout_ms": timeout_ms,
                "duration_ms": round((_t.monotonic() - _start) * 1000, 1),
                **cap_plan_payload(plan),
            }
        except Exception as e:
            raise _fail(e)

    try:
        await db.execute(text("SET TRANSACTION READ ONLY"))
        await db.execute(text("SET LOCAL statement_timeout = '10s'"))

        bounded = f"{sql_stripped} LIMIT {row_cap}" if needs_limit_wrap(sql_stripped) else sql_stripped
        result = await db.execute(text(bounded))
        columns = list(result.keys())
        raw_rows = result.fetchmany(row_cap)
        truncated = len(raw_rows) >= row_cap

        def _serialize(v):
            if v is None:
                return None
            if isinstance(v, (int, float, bool)):
                return v
            return str(v)

        rows = [[_serialize(c) for c in row] for row in raw_rows]
        duration_ms = round((_t.monotonic() - _start) * 1000, 1)

        return {
            "columns": columns,
            "rows": rows,
            "row_count": len(rows),
            "truncated": truncated,
            "duration_ms": duration_ms,
            "sql_fingerprint": fingerprint,
        }
    except Exception as e:
        raise _fail(e)


# RETIRED (Queue 332 Item 5, from C279 P1): ``GET /api/admin/query``.
#
# It was a SECOND read rail into the same database, and every hardening that landed
# on ``POST /api/admin/db-query`` had to be remembered here separately — which it was
# not. Two rails is the disease (the C1 lesson); the cure is one door, not two doors
# kept in sync by discipline.
#
# What it was missing, concretely, at the time of retirement:
#   * No ``assert_no_operational_functions``. ``SELECT pg_terminate_backend(...)`` /
#     ``pg_cancel_backend(...)`` / ``nextval(...)`` is refused BY NAME on the POST
#     rail (#1641 — ``SET TRANSACTION READ ONLY`` forbids writing tables and
#     sequences, and cancelling a backend is neither) and sailed through this route's
#     two string checks unexamined.
#   * No ``assert_read_only`` — just ``_MUTATING_RE`` plus ``startswith("SELECT")``.
#   * The token came in the QUERY STRING (``?secret=``), i.e. in URLs, shell history
#     and every proxy log — the disclosure Queue #252 Item 3 removed.
#   * Its ``except`` returned HTTP **200** with ``{"error": str(e)[:500]}``, echoing
#     the raw database message the POST rail deliberately replaced with
#     ``{reason, correlation_id}``. To a caller, that error and an empty result set
#     are the same shape — gotcha #53.
#
# Callers use ``POST /api/admin/db-query``. ``backend/scripts/db_query.py`` was ported
# to it here; note that script had in fact been dead since #252 removed query-param
# auth, so this route's only live code consumer was already 403ing.
#
# The retirement is asserted at the ROUTE BOUNDARY in
# ``tests/test_admin_query_rail_retired.py`` — no route with this path may exist.


@router.get("/debug-cal-prob")
async def debug_cal_prob(
    request: Request, secret: str = Query(None),
    outcome_id: int = Query(...),
    db: AsyncSession = Depends(get_db),
):
    """Debug why calibration_probability is NULL for a specific outcome."""
    _check_admin_secret(secret, request=request)

    result = await db.execute(
        text("""
            SELECT fo.id, fo.external_id, fo.opening_probability,
                   fo.calibration_probability, fo.is_winner,
                   fm.status AS market_status, fm.event_id,
                   e.commence_time AS event_commence_time,
                   fm.commence_time AS market_commence_time,
                   (SELECT COUNT(*) FROM futures_odds_snapshots fos
                    WHERE fos.outcome_id = fo.id) AS total_snapshots,
                   (SELECT COUNT(*) FROM futures_odds_snapshots fos
                    WHERE fos.outcome_id = fo.id
                      AND fos.captured_at < e.commence_time) AS pre_game_snapshots,
                   (SELECT MIN(fos.captured_at) FROM futures_odds_snapshots fos
                    WHERE fos.outcome_id = fo.id) AS earliest_snapshot,
                   (SELECT MAX(fos.captured_at) FROM futures_odds_snapshots fos
                    WHERE fos.outcome_id = fo.id) AS latest_snapshot
            FROM futures_outcomes fo
            JOIN futures_markets fm ON fm.id = fo.market_id
            LEFT JOIN events e ON e.id = fm.event_id
            WHERE fo.id = :oid
        """),
        {"oid": outcome_id},
    )
    row = result.fetchone()
    if not row:
        return {"error": "outcome not found"}

    return {
        "outcome_id": row.id,
        "ticker": row.external_id,
        "opening_probability": float(row.opening_probability) if row.opening_probability else None,
        "calibration_probability": float(row.calibration_probability) if row.calibration_probability else None,
        "is_winner": row.is_winner,
        "market_status": row.market_status,
        "event_id": row.event_id,
        "event_commence_time": str(row.event_commence_time) if row.event_commence_time else None,
        "market_commence_time": str(row.market_commence_time) if row.market_commence_time else None,
        "total_snapshots": row.total_snapshots,
        "pre_game_snapshots": row.pre_game_snapshots,
        "earliest_snapshot": str(row.earliest_snapshot) if row.earliest_snapshot else None,
        "latest_snapshot": str(row.latest_snapshot) if row.latest_snapshot else None,
    }


@router.post("/debug-compute-cal-prob")
async def debug_compute_cal_prob(
    request: Request, secret: str = Query(None),
    outcome_ids: str = Query("125766040,125766041"),
    db: AsyncSession = Depends(get_db_rw),
):
    """Run Part A calibration computation for specific outcomes and return results."""
    _check_admin_secret(secret, request=request)

    ids = [int(x.strip()) for x in outcome_ids.split(",") if x.strip().isdigit()]

    result = await db.execute(
        text("""
            WITH needs_cal AS (
                SELECT fo.id AS outcome_id, e.commence_time,
                       fo.opening_probability
                FROM futures_outcomes fo
                JOIN futures_markets fm ON fm.id = fo.market_id
                JOIN events e ON e.id = fm.event_id
                WHERE fm.status = 'resolved'
                  AND fo.calibration_probability IS NULL
                  AND fm.event_id IS NOT NULL
                  AND e.commence_time IS NOT NULL
                  AND fo.id = ANY(:ids)
            ),
            closing AS (
                SELECT DISTINCT ON (nc.outcome_id)
                    nc.outcome_id,
                    fos.probability
                FROM needs_cal nc
                JOIN futures_odds_snapshots fos ON fos.outcome_id = nc.outcome_id
                WHERE fos.captured_at < nc.commence_time
                  AND fos.probability > 0 AND fos.probability < 1
                ORDER BY nc.outcome_id, fos.captured_at DESC
            ),
            final_price AS (
                SELECT nc.outcome_id,
                       COALESCE(cl.probability, nc.opening_probability) AS cal_prob
                FROM needs_cal nc
                LEFT JOIN closing cl ON cl.outcome_id = nc.outcome_id
            )
            SELECT fp.outcome_id, fp.cal_prob
            FROM final_price fp
            WHERE fp.cal_prob IS NOT NULL
        """),
        {"ids": ids},
    )
    rows = [{"outcome_id": r.outcome_id, "cal_prob": float(r.cal_prob)} for r in result.fetchall()]

    if rows:
        for row in rows:
            await db.execute(
                text("UPDATE futures_outcomes SET calibration_probability = :p WHERE id = :id"),
                {"p": row["cal_prob"], "id": row["outcome_id"]},
            )
        await db.commit()

    return {"outcomes_found": len(rows), "results": rows}


@router.post("/fix-market-status")
async def fix_market_status(
    request: Request, secret: str = Query(None),
    outcome_ids: str = Query(...),
    db: AsyncSession = Depends(get_db_rw),
):
    """Fix market status to 'resolved' for markets containing specific outcomes."""
    _check_admin_secret(secret, request=request)

    ids = [int(x.strip()) for x in outcome_ids.split(",") if x.strip().isdigit()]

    result = await db.execute(
        text("""
            UPDATE futures_markets
            SET status = 'resolved',
                settled_at = COALESCE(settled_at, NOW())
            WHERE id IN (
                SELECT DISTINCT fm.id
                FROM futures_outcomes fo
                JOIN futures_markets fm ON fo.market_id = fm.id
                WHERE fo.id = ANY(:ids)
                  AND fm.source = 'kalshi'
                  AND fm.status != 'resolved'
            )
        """),
        {"ids": ids},
    )
    await db.commit()
    return {"markets_resolved": result.rowcount}


@router.post("/fix-datagolf-market-status")
async def fix_datagolf_market_status(
    request: Request, secret: str = Query(None),
    dry_run: bool = Query(False, description="Preview without writing"),
    db: AsyncSession = Depends(get_db_rw),
):
    """Resolve stuck DataGolf markets: transition closed -> resolved.

    DataGolf markets carry their own leaderboard metadata for resolution,
    so 'closed' is the wrong terminal status — the backfill_winners
    pipeline only processes status='resolved'.
    """
    _check_admin_secret(secret, request=request)

    # Find all DataGolf markets stuck at 'closed'
    stuck = await db.execute(
        text("""
            SELECT fm.id, fm.name, fm.external_id, fm.status,
                   (SELECT COUNT(*) FROM futures_outcomes fo
                    WHERE fo.market_id = fm.id) AS outcome_count,
                   (SELECT COUNT(*) FROM futures_outcomes fo
                    WHERE fo.market_id = fm.id AND fo.is_winner IS NOT NULL) AS has_winner_count
            FROM futures_markets fm
            WHERE fm.source = 'datagolf'
              AND fm.status = 'closed'
            ORDER BY fm.id
        """)
    )
    rows = stuck.all()

    if not dry_run and rows:
        result = await db.execute(
            text("""
                UPDATE futures_markets
                SET status = 'resolved',
                    settled_at = COALESCE(settled_at, NOW())
                WHERE source = 'datagolf'
                  AND status = 'closed'
            """)
        )
        await db.commit()
        updated = result.rowcount
    else:
        updated = 0

    return {
        "dry_run": dry_run,
        "stuck_markets": len(rows),
        "resolved": updated,
        "markets": [
            {
                "id": r.id,
                "name": r.name,
                "external_id": r.external_id,
                "outcomes": r.outcome_count,
                "has_winner": r.has_winner_count,
            }
            for r in rows
        ],
    }


@router.post("/sync-polymarket-resolved")
async def trigger_sync_polymarket_resolved(
    request: Request, secret: str = Query(None),
):
    """Scan closed Polymarket events and update stuck market statuses to 'resolved'."""
    _check_admin_secret(secret, request=request)
    from app.tasks import celery_app
    result = _safe_send_task("app.tasks.sync_polymarket_resolved")
    return {"status": "queued", "task_id": str(result.id)}


@router.post("/backfill-espn-win-prob")
async def trigger_backfill_espn_win_prob(
    request: Request, secret: str = Query(None),
    limit: int = Query(200),
):
    """Backfill ESPN win probability history for completed events with sparse snapshots.

    Processes ALL historical events with espn_id that have fewer than 10 ESPN
    win probability snapshots. No time-window limit -- targets 100% coverage.
    """
    _check_admin_secret(secret, request=request)
    from app.tasks import celery_app
    result = _safe_send_task(
        "app.tasks.backfill_espn_win_prob", args=[limit]
    )
    return {"status": "queued", "task_id": str(result.id), "limit": limit}


@router.post("/backfill-event-chart")
async def trigger_backfill_event_chart(
    request: Request, secret: str = Query(None),
    event_ids: str = Query(None, description="Comma-separated event ids"),
    limit: int = Query(40),
    queue: bool = Query(False, description="Dispatch to Celery instead of running inline"),
    dry_run: bool = Query(False),
):
    """live/035: redraw an event's win-prob chart from the venues' own price history.

    Runs INLINE by default and returns the per-source verdict, because the point
    of a named repair is to see whether it worked. `_safe_send_task` would hand
    back a task id and nothing else, and the background queue is a known
    congestion point — a repair you cannot read the result of is a repair you
    cannot certify.

    Inline runs are bounded to `_INLINE_EVENT_CAP` events so the request cannot
    outlive the dyno's request timeout; pass `queue=true` for anything larger.
    """
    _check_admin_secret(secret, request=request)

    ids: list[int] = []
    if event_ids:
        for chunk in str(event_ids).split(","):
            chunk = chunk.strip()
            if chunk:
                try:
                    ids.append(int(chunk))
                except ValueError:
                    raise HTTPException(
                        status_code=400, detail=f"not an event id: {chunk}"
                    )

    if queue or len(ids) > _INLINE_EVENT_CAP or (not ids and limit > _INLINE_EVENT_CAP):
        result = _safe_send_task(
            "app.tasks.backfill_event_chart_history",
            kwargs={"event_ids": ids or None, "limit": limit, "dry_run": dry_run},
        )
        return {"status": "queued", "task_id": str(result.id), "event_ids": ids}

    from app.tasks.event_chart_backfill import run_event_chart_backfill

    return await run_event_chart_backfill(
        ids or None, limit=min(limit, _INLINE_EVENT_CAP), dry_run=dry_run
    )


@router.post("/backfill-30d-charts")
async def trigger_backfill_thirty_day_charts(
    request: Request, secret: str = Query(None),
    limit: int = Query(200, description="Fillable events to drain this call"),
    queue: bool = Query(True, description="Dispatch to Celery (default) or run inline"),
    dry_run: bool = Query(False),
    min_period_minutes: int = Query(
        None, description="Force a granularity floor; omit to derive from event age"
    ),
    only_tier: str = Query(None, description="us_open | reachable | remainder"),
    reset: bool = Query(False, description="Forget every tier checkpoint first"),
):
    """live/039: the one-time 30-day drain. Re-call until the verdict is terminal.

    Two verdicts end the loop and they are NOT the same: `drained` means every
    event in scope was asked and answered, and `drained_with_failures` means it
    gave up on events the venue would not serve after `MAX_EVENT_RETRIES`
    attempts each (`gave_up` per tier names how many). Anything else — including
    `awaiting_retries`, which is a tier that reached the end of its scan while
    still owing retries — means re-call.

    Queued by DEFAULT, the opposite of `/backfill-event-chart` above, and for the
    opposite reason: that one is a named repair whose whole point is reading the
    verdict, and this one is a network sweep over thousands of events that cannot
    fit inside a request. `queue=false` runs a small page inline for a spot check.

    `reset=true` clears the per-tier checkpoints so the next call starts from the
    top of the window. It writes nothing itself — re-drained events are skipped
    minute-by-minute inside `backfill_event_chart`, so a reset costs scan time
    rather than duplicate rows.
    """
    _check_admin_secret(secret, request=request)

    from app.tasks.chart_backfill_thirty_day import (
        TIERS, reset_checkpoints, run_thirty_day_chart_drain,
    )

    if only_tier and only_tier not in {tier.name for tier in TIERS}:
        raise HTTPException(
            status_code=400,
            detail=f"unknown tier {only_tier!r}; expected one of "
                   f"{sorted(tier.name for tier in TIERS)}",
        )

    reset_report = reset_checkpoints() if reset else None

    if queue:
        result = _safe_send_task(
            "app.tasks.backfill_thirty_day_charts",
            kwargs={
                "limit": limit, "dry_run": dry_run,
                "min_period_minutes": min_period_minutes, "only_tier": only_tier,
            },
        )
        return {
            "status": "queued", "task_id": str(result.id),
            "limit": limit, "only_tier": only_tier, "reset": reset_report,
        }

    verdict = await run_thirty_day_chart_drain(
        limit=min(limit, _INLINE_EVENT_CAP), dry_run=dry_run,
        min_period_minutes=min_period_minutes, only_tier=only_tier,
    )
    if reset_report:
        verdict["reset"] = reset_report
    return verdict


@router.get("/coverage-trends")
async def get_coverage_trends(
    request: Request, secret: str = Query(None),
    days: int = Query(30, description="Number of days of history"),
):
    """Get daily coverage metric snapshots for tracking progress over time."""
    _check_admin_secret(secret, request=request)

    from app.tasks.redis_state import get_redis_client
    import json as _json

    rc = get_redis_client()
    all_snapshots = rc.hgetall("bainluck:coverage_snapshots")

    snapshots = []
    for date_key, snapshot_json in sorted(all_snapshots.items()):
        try:
            snap = _json.loads(snapshot_json)
            snapshots.append(snap)
        except Exception:
            pass

    if days and len(snapshots) > days:
        snapshots = snapshots[-days:]

    return {
        "days": len(snapshots),
        "snapshots": [
            {"date": s["date"], "totals": s.get("totals", {})}
            for s in snapshots
        ],
        "latest": snapshots[-1] if snapshots else None,
    }


@router.post("/coverage-trends/snapshot")
async def trigger_coverage_snapshot(
    request: Request, secret: str = Query(None),
):
    """Take a coverage metrics snapshot right now."""
    _check_admin_secret(secret, request=request)
    from app.tasks import celery_app
    result = _safe_send_task("app.tasks.snapshot_coverage_metrics")
    return {"status": "queued", "task_id": str(result.id)}


@router.get("/debug-winner-backfill")
async def debug_winner_backfill(
    request: Request, secret: str = Query(None),
    db: AsyncSession = Depends(get_db),
):
    """Debug: show what the Kalshi winner backfill query would select."""
    _check_admin_secret(secret, request=request)

    result = await db.execute(
        text("""
            SELECT fm.external_id, COUNT(*) AS outcome_count,
                   COUNT(*) FILTER (WHERE fo.is_winner IS NULL) AS null_winners,
                   COUNT(*) FILTER (WHERE fo.is_winner = true) AS winners,
                   COUNT(*) FILTER (WHERE fo.is_winner = false) AS losers,
                   COUNT(*) FILTER (WHERE fo.resolution_source = 'api_settlement') AS api_settled,
                   COUNT(*) FILTER (WHERE fo.resolution_source IS NULL) AS null_source,
                   array_agg(DISTINCT fo.resolution_source) FILTER (WHERE fo.resolution_source IS NOT NULL) AS sources
            FROM futures_markets fm
            JOIN futures_outcomes fo ON fo.market_id = fm.id
            WHERE fm.source = 'kalshi'
              AND fm.status = 'resolved'
              AND fm.updated_at >= NOW() - INTERVAL '90 days'
              AND COALESCE(fo.resolution_source, '') != 'api_settlement'
            GROUP BY fm.external_id
            ORDER BY MAX(fm.updated_at) ASC
            LIMIT 10
        """)
    )
    rows = [
        {
            "ticker": r.external_id,
            "outcomes": r.outcome_count,
            "null_winners": r.null_winners,
            "winners": r.winners,
            "losers": r.losers,
            "api_settled": r.api_settled,
            "null_source": r.null_source,
            "sources": r.sources,
        }
        for r in result.fetchall()
    ]
    return {"tickers": len(rows), "sample": rows}


@router.get("/debug-phase3")
async def debug_phase3(
    request: Request, secret: str = Query(None),
    ticker: str = Query("KXNBASPREAD-26MAY28OKCSAS-SAS26"),
    db: AsyncSession = Depends(get_db),
):
    """Debug Phase 3: check if a ticker would be updated."""
    _check_admin_secret(secret, request=request)

    # Check what exists in DB for this ticker
    result = await db.execute(
        text("""
            SELECT fo.id, fo.external_id, fo.is_winner, fo.resolution_source,
                   fm.source, fm.external_id AS market_ext
            FROM futures_outcomes fo
            JOIN futures_markets fm ON fo.market_id = fm.id
            WHERE fo.external_id = :ticker
        """),
        {"ticker": ticker},
    )
    rows = [{"id": r.id, "ext": r.external_id, "winner": r.is_winner,
             "res_src": r.resolution_source, "fm_src": r.source, "mkt_ext": r.market_ext}
            for r in result.fetchall()]

    # Check what Phase 3's UPDATE would match
    match_result = await db.execute(
        text("""
            SELECT COUNT(*) FROM futures_outcomes
            WHERE external_id = :ticker
              AND COALESCE(resolution_source, '') != 'api_settlement'
              AND market_id IN (SELECT id FROM futures_markets WHERE source = 'kalshi')
        """),
        {"ticker": ticker},
    )
    would_update = match_result.scalar()

    return {"ticker": ticker, "db_rows": rows, "would_update": would_update}


@router.get("/task-metrics")
async def get_task_metrics(
    request: Request, secret: str = Query(None),
    task: str = Query(None),
    task_name: str = Query(None),
):
    """Read task execution metrics from Redis for ONE named task.

    #1008. This endpoint used to take `task_name` with a default of
    `"kalshi_settled"`, and every known caller asks for `?task=`. FastAPI drops
    unknown query params silently, so **every** `?task=<anything>` call fell
    through to the default and answered about `kalshi_settled` — while the
    response body carried no task name to give it away.

    That is the whole of #1008's reported symptom. Four different `?task=` values
    returned a byte-identical record in July because all four were reading
    `kalshi_settled`, whose key then held a 437803ms SoftTimeLimitExceeded run.
    Ops read that as a poll_kalshi soft-limit and filed a round-120 alarm on it.
    Today the same four return a byte-identical `{}` for the same reason.

    Three things make that unrepeatable:
      1. `task` is accepted (and `task_name` kept, so nothing already written
         against it breaks).
      2. There is NO default. A call that names no task is a 400 listing the
         valid names — it can never be mistaken for an answer about a task.
      3. The reply always echoes the task it describes.

    The body now comes from the canonical ``redis_state.get_task_metrics`` — the
    same reader behind ``/celery/task-metrics/{name}`` and the cockpit tile —
    instead of a hand-rolled ``hgetall`` that skipped the 24h counters, the byte
    decoding, the retired-task label and the explicit ``no_data`` marker. One
    definition of "task metrics", so these surfaces cannot drift apart.
    """
    _check_admin_secret(secret, request=request)

    from app.tasks.redis_state import get_all_task_metrics, get_task_metrics as _read

    resolved = task or task_name
    if not resolved:
        # Deliberately an error, not a default. A silent default is exactly what
        # made this endpoint answer confidently about the wrong task for a month.
        try:
            known = sorted(
                m.get("task") for m in get_all_task_metrics() if m.get("task")
            )
        except Exception:
            known = []
        raise HTTPException(
            status_code=400,
            detail={
                "error": "task is required",
                "hint": "pass ?task=<name>; this endpoint no longer defaults to "
                        "kalshi_settled (#1008)",
                "known_tasks": known,
            },
        )

    try:
        return _read(resolved)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/debug-settled-precheck")
async def debug_settled_precheck(
    request: Request, secret: str = Query(None),
    db: AsyncSession = Depends(get_db),
):
    """Run the settled events needs_work pre-check and return which series need work."""
    _check_admin_secret(secret, request=request)

    # Discover series
    series_result = await db.execute(
        text("""
            SELECT DISTINCT regexp_replace(external_id, '-.*', '') AS series_prefix
            FROM futures_markets
            WHERE source = 'kalshi'
              AND status IN ('open', 'resolved')
              AND external_id ~ '^KX'
            ORDER BY 1
        """)
    )
    all_series = [r[0] for r in series_result.all()]

    # Check priority series + first 50 alphabetical
    priority = ["KXNBAGAME", "KXNBASPREAD", "KXNBAPTS", "KXNBA3PT",
                "KXNBAREB", "KXNBAAST", "KXNHLGAME", "KXMLBSTGAME"]
    check_list = priority + [s for s in all_series if s not in priority][:50]

    needing_work = []
    not_needing = []
    for candidate in check_list:
        needs = await db.execute(
            text("""
                SELECT EXISTS (
                    SELECT 1 FROM futures_markets fm
                    WHERE fm.source = 'kalshi'
                      AND fm.external_id LIKE :prefix || '%'
                      AND (
                          fm.status != 'resolved'
                          OR EXISTS (
                              SELECT 1 FROM futures_outcomes fo
                              WHERE fo.market_id = fm.id
                                AND COALESCE(fo.resolution_source, '') != 'api_settlement'
                          )
                      )
                    LIMIT 1
                )
            """),
            {"prefix": candidate},
        )
        if needs.scalar():
            needing_work.append(candidate)
        else:
            not_needing.append(candidate)

    return {
        "total_series": len(all_series),
        "needing_work": len(needing_work),
        "not_needing": len(not_needing),
        "series_needing_work": needing_work[:20],
        "series_not_needing": not_needing[:10],
    }


@router.post("/backfill-polymarket-winners")
async def trigger_backfill_polymarket_winners(
    request: Request, secret: str = Query(None),
    limit: int = Query(10000),
):
    """Resolve Polymarket winners from Gamma API settlement data."""
    _check_admin_secret(secret, request=request)
    from app.tasks import celery_app
    result = _safe_send_task("app.tasks.backfill_polymarket_winners", args=[limit])
    return {"status": "queued", "task_id": str(result.id), "limit": limit}


@router.post("/clob-resolve-sample")
async def clob_resolve_sample_endpoint(
    request: Request, secret: str = Query(None),
    limit: int = Query(25, description="Sample size (kept small to run inline)"),
):
    """#989 Batch 0 (VERIFY-BEFORE-REGRADE, dry-run): fetch CLOB authoritative
    winners for a sample of the curve-dropped cohort and report the
    winner->outcome mapping. Writes NOTHING — used to hand-verify the resolver
    before any writing drain is built."""
    _check_admin_secret(secret, request=request)
    from app.tasks.clob_resolve import clob_resolve_sample
    return await clob_resolve_sample(limit=limit)


@router.post("/clob-never-graded-batch0")
async def clob_never_graded_batch0_endpoint(
    request: Request, secret: str = Query(None),
    limit: int = Query(120, description="Vintage-stratified sample size"),
):
    """CAL-P003 Batch 0 (dry-run): can CLOB authoritatively grade the NEVER-GRADED
    cohort — resolved Polymarket markets whose outcomes carry no resolution_source
    at all, currently held off the calibration curve as UNKNOWN truth?

    Writes NOTHING. This is the evidence the Amendment-1 precedent requires before
    the cohort is granted any write authority; the drain cannot touch it today."""
    _check_admin_secret(secret, request=request)
    from app.tasks.clob_resolve import clob_never_graded_batch0
    return await clob_never_graded_batch0(limit=limit)


@router.post("/clob-resolve-drain")
async def clob_resolve_drain_endpoint(
    request: Request, secret: str = Query(None),
    limit: int = Query(300, description="Markets to process this run"),
    dry_run: bool = Query(True, description="True = report only, no writes"),
    enable_ordinal: bool = Query(False, description="Amendment 1: resolve the Yes/No-stored ordinal class"),
    ordinal_cap: int = Query(2000, description="First-batch cap for ordinal writes"),
    enqueue: bool = Query(False, description="Dispatch to the Celery worker (soft 840s) instead of running inline"),
):
    """#989 writing drain: authoritatively re-resolve the curve-dropped
    Polymarket cohort via CLOB. Defaults to dry_run=True (safe). Set
    dry_run=false to write is_winner for the confident tiers. Pass
    enable_ordinal=true to also resolve the ordinal class (clob_ordinal,
    capped by ordinal_cap).

    enqueue=true dispatches the Celery task (soft 840s budget) and returns its
    id immediately — use this for bulk drains: the inline path 503s past the 30s
    Heroku router because concurrency=2 + Retry-After backoff (#989 Item 1) makes
    it slow, so the documented INLINE bound is limit<=80. The enqueued task uses
    the beat's config (capped-ordinal per Amendment 1); enable_ordinal/ordinal_cap
    apply to the inline path only."""
    _check_admin_secret(secret, request=request)
    if enqueue:
        from app.tasks import clob_resolve_drain as _celery_drain
        result = _celery_drain.delay(limit=limit, dry_run=dry_run)
        return {"enqueued": True, "task_id": result.id, "limit": limit,
                "dry_run": dry_run, "note": "runs on the Celery worker (soft 840s); "
                "poll /api/admin/celery/task-metrics/clob_resolve_drain for the result"}
    from app.tasks.clob_resolve import clob_resolve_drain, _DEFAULT_WRITE_TIERS
    tiers = _DEFAULT_WRITE_TIERS + (("resolved_ordinal",) if enable_ordinal else ())
    return await clob_resolve_drain(limit=limit, dry_run=dry_run, write_tiers=tiers,
                                    enable_ordinal=enable_ordinal, ordinal_cap=ordinal_cap)


@router.post("/clob-ordinal-batch0")
async def clob_ordinal_batch0_endpoint(
    request: Request, secret: str = Query(None),
    limit: int = Query(120, description="Vintage-stratified sample size (>=100)"),
):
    """#989 Amendment 1 Batch-0 (dry-run): vintage-stratified proof of the ordinal
    invariant (ordinal==label per ingestion vintage). Writes NOTHING. Post the
    result on #989 before enabling ordinal writes."""
    _check_admin_secret(secret, request=request)
    from app.tasks.clob_resolve import clob_ordinal_batch0
    return await clob_ordinal_batch0(limit=limit)


@router.get("/audit-pass2-guess")
async def audit_pass2_guess(
    request: Request, secret: str = Query(None),
    db: AsyncSession = Depends(get_db),
):
    """Deep audit of remaining pass2_guess outcomes."""
    _check_admin_secret(secret, request=request)

    r = await db.execute(text("""
        SELECT fm.source, COUNT(*) as cnt
        FROM futures_outcomes fo
        JOIN futures_markets fm ON fo.market_id = fm.id
        WHERE fo.resolution_source = 'pass2_guess'
        GROUP BY fm.source ORDER BY 2 DESC
    """))
    by_source = {row[0]: row[1] for row in r.fetchall()}

    r = await db.execute(text("""
        SELECT
            regexp_replace(fm.external_id, E'-[0-9]{2}[A-Z]{3}[0-9]{2,4}.*', '') as prefix,
            fm.status, COUNT(*) as cnt
        FROM futures_outcomes fo
        JOIN futures_markets fm ON fo.market_id = fm.id
        WHERE fo.resolution_source = 'pass2_guess' AND fm.source = 'kalshi'
        GROUP BY 1, 2 ORDER BY 3 DESC LIMIT 40
    """))
    kalshi_prefixes = [
        {"prefix": row[0], "status": row[1], "count": row[2]}
        for row in r.fetchall()
    ]

    r = await db.execute(text("""
        SELECT COALESCE(fm.llm_sport_category, 'null'), fm.status, COUNT(*)
        FROM futures_outcomes fo
        JOIN futures_markets fm ON fo.market_id = fm.id
        WHERE fo.resolution_source = 'pass2_guess' AND fm.source = 'polymarket'
        GROUP BY 1, 2 ORDER BY 3 DESC LIMIT 20
    """))
    poly_categories = [
        {"category": row[0], "status": row[1], "count": row[2]}
        for row in r.fetchall()
    ]

    r = await db.execute(text("""
        SELECT fm.source, fm.status, COUNT(DISTINCT fm.id) as markets, COUNT(*) as outcomes
        FROM futures_outcomes fo
        JOIN futures_markets fm ON fo.market_id = fm.id
        WHERE fo.resolution_source = 'pass2_guess'
        GROUP BY 1, 2 ORDER BY 4 DESC
    """))
    status_breakdown = [
        {"source": row[0], "status": row[1], "markets": row[2], "outcomes": row[3]}
        for row in r.fetchall()
    ]

    r = await db.execute(text("""
        SELECT
            CASE WHEN fm.event_id IS NOT NULL THEN 'linked' ELSE 'no_event' END,
            COUNT(DISTINCT fm.id), COUNT(*)
        FROM futures_outcomes fo
        JOIN futures_markets fm ON fo.market_id = fm.id
        WHERE fo.resolution_source = 'pass2_guess' AND fm.source = 'kalshi'
        GROUP BY 1
    """))
    kalshi_linkage = {row[0]: {"markets": row[1], "outcomes": row[2]} for row in r.fetchall()}

    r = await db.execute(text("""
        SELECT fm.source, fo.is_winner, COUNT(*)
        FROM futures_outcomes fo
        JOIN futures_markets fm ON fo.market_id = fm.id
        WHERE fo.resolution_source = 'pass2_guess'
        GROUP BY 1, 2 ORDER BY 1, 2
    """))
    winner_dist = [
        {"source": row[0], "is_winner": row[1], "count": row[2]}
        for row in r.fetchall()
    ]

    r = await db.execute(text("""
        SELECT
            fm.source,
            CASE
                WHEN fo.calibration_probability >= 0.90 THEN 'cal>=0.90'
                WHEN fo.calibration_probability >= 0.50 THEN 'cal>=0.50'
                WHEN fo.calibration_probability IS NULL THEN 'cal_null'
                ELSE 'cal<0.50'
            END as bucket,
            COUNT(*)
        FROM futures_outcomes fo
        JOIN futures_markets fm ON fo.market_id = fm.id
        WHERE fo.resolution_source = 'pass2_guess' AND fo.is_winner = true
        GROUP BY 1, 2 ORDER BY 1, 3 DESC
    """))
    winner_accuracy = [
        {"source": row[0], "bucket": row[1], "count": row[2]}
        for row in r.fetchall()
    ]

    r = await db.execute(text("""
        SELECT
            fm.source,
            CASE
                WHEN fm.commence_time > NOW() - INTERVAL '30 days' THEN '0-30d'
                WHEN fm.commence_time > NOW() - INTERVAL '90 days' THEN '30-90d'
                WHEN fm.commence_time > NOW() - INTERVAL '180 days' THEN '90-180d'
                WHEN fm.commence_time > NOW() - INTERVAL '365 days' THEN '180-365d'
                ELSE '365d+'
            END as age_bucket,
            COUNT(*) as cnt
        FROM futures_outcomes fo
        JOIN futures_markets fm ON fo.market_id = fm.id
        WHERE fo.resolution_source = 'pass2_guess'
        GROUP BY 1, 2 ORDER BY 1, MIN(fm.commence_time)
    """))
    age_dist = [
        {"source": row[0], "age": row[1], "count": row[2]}
        for row in r.fetchall()
    ]

    r = await db.execute(text("""
        SELECT
            CASE WHEN e.home_score IS NOT NULL THEN 'has_scores' ELSE 'no_scores' END,
            COUNT(DISTINCT fm.id), COUNT(*)
        FROM futures_outcomes fo
        JOIN futures_markets fm ON fo.market_id = fm.id
        JOIN events e ON fm.event_id = e.id
        WHERE fo.resolution_source = 'pass2_guess' AND fm.source = 'kalshi'
        GROUP BY 1
    """))
    game_score_fixable = {
        row[0]: {"markets": row[1], "outcomes": row[2]} for row in r.fetchall()
    }

    return {
        "by_source": by_source,
        "total": sum(by_source.values()),
        "kalshi_prefixes": kalshi_prefixes,
        "poly_categories": poly_categories,
        "status_breakdown": status_breakdown,
        "kalshi_linkage": kalshi_linkage,
        "winner_distribution": winner_dist,
        "winner_accuracy_check": winner_accuracy,
        "age_distribution": age_dist,
        "game_score_fixable": game_score_fixable,
    }


@router.get("/calibration/price-audit")
async def calibration_price_audit(
    request: Request,
    secret: str = Query(None, description="Admin secret for authorization"),
    category: str = Query("golf", description="Sport category to audit (golf, hockey, etc.)"),
    db: AsyncSession = Depends(get_db),
):
    """Audit calibration_probability accuracy for a given sport category.

    Diagnoses inverted calibration curves by showing:
    - Distribution of cal_prob values in 10% buckets
    - How many outcomes have cal_prob == opening_probability (Part A2 didn't improve)
    - Average divergence between cal_prob and opening_probability
    - Sample outcomes where cal_prob > 0.7 but is_winner = false (inverted bucket)
    """
    _check_admin_secret(secret, request=request)

    # Total outcomes with calibration_probability set
    r = await db.execute(text("""
        SELECT COUNT(*)
        FROM futures_outcomes fo
        JOIN futures_markets fm ON fo.market_id = fm.id
        WHERE fm.llm_sport_category = :category
          AND fo.calibration_probability IS NOT NULL
    """), {"category": category})
    total_with_cal = r.scalar() or 0

    # How many have cal_prob == opening_probability
    r = await db.execute(text("""
        SELECT COUNT(*)
        FROM futures_outcomes fo
        JOIN futures_markets fm ON fo.market_id = fm.id
        WHERE fm.llm_sport_category = :category
          AND fo.calibration_probability IS NOT NULL
          AND fo.opening_probability IS NOT NULL
          AND fo.calibration_probability = fo.opening_probability
    """), {"category": category})
    cal_equals_opening = r.scalar() or 0

    # Distribution in 10% buckets
    r = await db.execute(text("""
        SELECT
            CASE
                WHEN fo.calibration_probability < 0.1 THEN '0-10%'
                WHEN fo.calibration_probability < 0.2 THEN '10-20%'
                WHEN fo.calibration_probability < 0.3 THEN '20-30%'
                WHEN fo.calibration_probability < 0.4 THEN '30-40%'
                WHEN fo.calibration_probability < 0.5 THEN '40-50%'
                WHEN fo.calibration_probability < 0.6 THEN '50-60%'
                WHEN fo.calibration_probability < 0.7 THEN '60-70%'
                WHEN fo.calibration_probability < 0.8 THEN '70-80%'
                WHEN fo.calibration_probability < 0.9 THEN '80-90%'
                ELSE '90-100%'
            END AS bucket,
            COUNT(*) AS cnt,
            SUM(CASE WHEN fo.is_winner THEN 1 ELSE 0 END) AS winners,
            ROUND(AVG(CASE WHEN fo.is_winner THEN 1.0 ELSE 0.0 END)::numeric, 3) AS win_rate
        FROM futures_outcomes fo
        JOIN futures_markets fm ON fo.market_id = fm.id
        WHERE fm.llm_sport_category = :category
          AND fo.calibration_probability IS NOT NULL
        GROUP BY 1
        ORDER BY MIN(fo.calibration_probability)
    """), {"category": category})
    distribution = [
        {"bucket": row[0], "count": row[1], "winners": row[2], "win_rate": float(row[3]) if row[3] is not None else None}
        for row in r.fetchall()
    ]

    # Average abs(cal_prob - opening_probability)
    r = await db.execute(text("""
        SELECT
            ROUND(AVG(ABS(fo.calibration_probability - fo.opening_probability))::numeric, 4) AS avg_shift,
            ROUND(MAX(ABS(fo.calibration_probability - fo.opening_probability))::numeric, 4) AS max_shift,
            ROUND(PERCENTILE_CONT(0.5) WITHIN GROUP (
                ORDER BY ABS(fo.calibration_probability - fo.opening_probability)
            )::numeric, 4) AS median_shift
        FROM futures_outcomes fo
        JOIN futures_markets fm ON fo.market_id = fm.id
        WHERE fm.llm_sport_category = :category
          AND fo.calibration_probability IS NOT NULL
          AND fo.opening_probability IS NOT NULL
    """), {"category": category})
    shift_row = r.fetchone()
    price_shift = {
        "avg": float(shift_row[0]) if shift_row and shift_row[0] is not None else None,
        "max": float(shift_row[1]) if shift_row and shift_row[1] is not None else None,
        "median": float(shift_row[2]) if shift_row and shift_row[2] is not None else None,
    }

    # Sample outcomes where cal_prob > 0.7 but is_winner = false (inverted bucket)
    r = await db.execute(text("""
        SELECT
            fo.id AS outcome_id,
            fo.name AS outcome_name,
            fm.name AS market_name,
            fm.source,
            fm.external_id,
            ROUND(fo.calibration_probability::numeric, 4) AS cal_prob,
            ROUND(fo.opening_probability::numeric, 4) AS opening_prob,
            ROUND(fo.current_probability::numeric, 4) AS current_prob,
            fm.commence_time,
            fm.llm_sport_category
        FROM futures_outcomes fo
        JOIN futures_markets fm ON fo.market_id = fm.id
        WHERE fm.llm_sport_category = :category
          AND fo.calibration_probability > 0.7
          AND fo.is_winner = false
          AND fo.calibration_probability IS NOT NULL
        ORDER BY fo.calibration_probability DESC
        LIMIT 20
    """), {"category": category})
    inverted_samples = [
        {
            "outcome_id": row[0],
            "outcome_name": row[1],
            "market_name": row[2],
            "source": row[3],
            "external_id": row[4],
            "cal_prob": float(row[5]) if row[5] is not None else None,
            "opening_prob": float(row[6]) if row[6] is not None else None,
            "current_prob": float(row[7]) if row[7] is not None else None,
            "commence_time": str(row[8]) if row[8] else None,
            "category": row[9],
        }
        for row in r.fetchall()
    ]

    # Outcomes with large divergence (> 0.40) between cal_prob and opening
    r = await db.execute(text("""
        SELECT COUNT(*)
        FROM futures_outcomes fo
        JOIN futures_markets fm ON fo.market_id = fm.id
        WHERE fm.llm_sport_category = :category
          AND fo.calibration_probability IS NOT NULL
          AND fo.opening_probability IS NOT NULL
          AND ABS(fo.calibration_probability - fo.opening_probability) > 0.40
    """), {"category": category})
    large_divergence_count = r.scalar() or 0

    return {
        "category": category,
        "total_with_calibration_probability": total_with_cal,
        "cal_equals_opening": cal_equals_opening,
        "cal_equals_opening_pct": round(cal_equals_opening / total_with_cal * 100, 1) if total_with_cal > 0 else None,
        "large_divergence_count": large_divergence_count,
        "price_shift_from_opening": price_shift,
        "distribution": distribution,
        "inverted_samples_high_cal_not_winner": inverted_samples,
    }


@router.get("/audit-clean-resolution-candidates")
async def audit_clean_resolution_candidates(
    request: Request, secret: str = Query(None),
    db: AsyncSession = Depends(get_db),
):
    """Count markets that WOULD be fixed by the widened clean resolution guard.

    These are resolved markets where:
    - All outcomes have current_probability at extremes (>= 0.95 or <= 0.05)
    - But pass2_guess already set is_winner, blocking clean resolution
    """
    _check_admin_secret(secret, request=request)

    r = await db.execute(text("""
        SELECT fm.source, COUNT(*) as market_count,
               SUM(outcome_count) as outcome_count
        FROM (
            SELECT fm.id, fm.source, COUNT(*) as outcome_count
            FROM futures_markets fm
            JOIN futures_outcomes fo ON fo.market_id = fm.id
            WHERE fm.status = 'resolved'
            GROUP BY fm.id, fm.source
            HAVING SUM(CASE WHEN fo.is_winner
                       AND fo.resolution_source IN
                           ('pass2_guess', 'binary_higher_wins', 'multi_max_prob')
                       THEN 1 ELSE 0 END) > 0
               AND SUM(CASE WHEN fo.is_winner
                       AND fo.resolution_source NOT IN
                           ('pass2_guess', 'binary_higher_wins', 'multi_max_prob')
                       THEN 1 ELSE 0 END) = 0
               AND COUNT(*) FILTER (
                   WHERE fo.current_probability >= 0.95
                      OR fo.current_probability <= 0.05
               ) = COUNT(*)
        ) sub
        JOIN futures_markets fm ON fm.id = sub.id
        GROUP BY fm.source
        ORDER BY 3 DESC
    """))
    candidates = [
        {"source": row[0], "markets": row[1], "outcomes": row[2]}
        for row in r.fetchall()
    ]
    return {"clean_resolution_candidates": candidates,
            "total_outcomes": sum(c["outcomes"] for c in candidates)}


#: The calibration-by-type split's "game" bucket: every Kalshi game-winner
#: series, not one league's (#1529). The CASE named only `KXNHLGAME`, so MLB, NBA
#: and NFL winners (`KXMLBGAME-…`, `KXNBAGAME-…`, `KXNFLGAME-…`) were counted as
#: `prop`, and the three prop read-outs below mixed their outcomes in. The test
#: is the SERIES token ending in GAME, the rule `routes/events.py::
#: _is_kalshi_game_winner_series` reads in Python (80 of 80 such series are the
#: game's winner, measured 2026-10-02), never "game" anywhere in the ticker.
#: Plain SQL with no bind parameter and no colon, so `text()` reads it verbatim.
_KALSHI_GAME_WINNER_SERIES_SQL = (
    "(fm.source = 'kalshi' AND split_part(fm.external_id, '-', 1) LIKE 'KX%GAME')"
)


@router.get("/calibration-mce-by-sport")
async def calibration_mce_by_sport(
    request: Request, secret: str = Query(None),
    db: AsyncSession = Depends(get_db),
):
    """Lightweight per-sport MCE computation for calibration monitoring."""
    _check_admin_secret(secret, request=request)

    result = await db.execute(text("""
        WITH cal_data AS (
            SELECT
                fo.calibration_probability,
                fo.is_winner,
                CASE
                    WHEN fo.calibration_probability < 0.05 THEN 0.025
                    WHEN fo.calibration_probability < 0.15 THEN 0.10
                    WHEN fo.calibration_probability < 0.25 THEN 0.20
                    WHEN fo.calibration_probability < 0.35 THEN 0.30
                    WHEN fo.calibration_probability < 0.45 THEN 0.40
                    WHEN fo.calibration_probability < 0.55 THEN 0.50
                    WHEN fo.calibration_probability < 0.65 THEN 0.60
                    WHEN fo.calibration_probability < 0.75 THEN 0.70
                    WHEN fo.calibration_probability < 0.85 THEN 0.80
                    WHEN fo.calibration_probability < 0.95 THEN 0.90
                    ELSE 0.975
                END AS bucket_mid,
                fm.llm_sport_category AS sport
            FROM futures_outcomes fo
            JOIN futures_markets fm ON fm.id = fo.market_id
            WHERE fm.status = 'resolved'
              AND fo.calibration_probability IS NOT NULL
              AND fo.is_winner IS NOT NULL
        ),
        buckets AS (
            SELECT sport, bucket_mid,
                   AVG(CASE WHEN is_winner THEN 1.0 ELSE 0.0 END) AS actual_rate,
                   COUNT(*) AS n
            FROM cal_data
            GROUP BY sport, bucket_mid
        )
        SELECT sport,
            ROUND((SUM(ABS(actual_rate - bucket_mid) * n) / SUM(n) * 100)::numeric, 2) AS mce_pp,
            SUM(n) AS total_outcomes
        FROM buckets
        GROUP BY sport
        ORDER BY mce_pp DESC
    """))
    sports = [
        {"sport": row.sport, "mce_pp": float(row.mce_pp), "outcomes": int(row.total_outcomes)}
        for row in result.fetchall()
    ]

    detail_sport = None
    for q_sport in ("hockey", "golf"):
        for s in sports:
            if s["sport"] == q_sport and s["mce_pp"] > 6:
                detail_sport = q_sport
                break
        if detail_sport:
            break

    detail_buckets = []
    if detail_sport:
        br = await db.execute(text("""
            WITH cal_data AS (
                SELECT
                    CASE
                        WHEN fo.calibration_probability < 0.05 THEN '00-05'
                        WHEN fo.calibration_probability < 0.15 THEN '05-15'
                        WHEN fo.calibration_probability < 0.25 THEN '15-25'
                        WHEN fo.calibration_probability < 0.35 THEN '25-35'
                        WHEN fo.calibration_probability < 0.45 THEN '35-45'
                        WHEN fo.calibration_probability < 0.55 THEN '45-55'
                        WHEN fo.calibration_probability < 0.65 THEN '55-65'
                        WHEN fo.calibration_probability < 0.75 THEN '65-75'
                        WHEN fo.calibration_probability < 0.85 THEN '75-85'
                        WHEN fo.calibration_probability < 0.95 THEN '85-95'
                        ELSE '95-100'
                    END AS bucket,
                    fo.is_winner
                FROM futures_outcomes fo
                JOIN futures_markets fm ON fm.id = fo.market_id
                WHERE fm.status = 'resolved'
                  AND fm.llm_sport_category = :sport
                  AND fo.calibration_probability IS NOT NULL
                  AND fo.is_winner IS NOT NULL
            )
            SELECT bucket,
                   ROUND(AVG(CASE WHEN is_winner THEN 1.0 ELSE 0.0 END) * 100, 1) AS actual_pct,
                   COUNT(*) AS n
            FROM cal_data
            GROUP BY bucket
            ORDER BY bucket
        """), {"sport": detail_sport})
        detail_buckets = [
            {"bucket": r.bucket, "actual_pct": float(r.actual_pct), "n": int(r.n)}
            for r in br.fetchall()
        ]

    bad_samples = []
    if detail_sport:
        sr = await db.execute(text("""
            SELECT fo.id, fo.name AS outcome_name, fm.name AS market_name,
                   fm.external_id, fm.event_id, fm.source,
                   fo.calibration_probability, fo.opening_probability,
                   fo.is_winner, fo.resolution_source,
                   e.commence_time AS event_commence,
                   fm.commence_time AS market_commence,
                   (SELECT COUNT(*) FROM futures_odds_snapshots fos WHERE fos.outcome_id = fo.id) AS snaps,
                   (SELECT COUNT(*) FROM futures_outcomes fo2
                    WHERE fo2.market_id = fm.id AND fo2.is_winner = true
                      AND fo2.resolution_source NOT IN ('pass2_guess','binary_higher_wins','multi_max_prob')
                   ) AS sibling_winners
            FROM futures_outcomes fo
            JOIN futures_markets fm ON fm.id = fo.market_id
            LEFT JOIN events e ON e.id = fm.event_id
            WHERE fm.status = 'resolved'
              AND fm.llm_sport_category = :sport
              AND fo.calibration_probability >= 0.75
              AND fo.calibration_probability < 0.85
              AND fo.is_winner IS NOT NULL
              AND NOT fo.is_winner
              AND fo.calibration_probability IS NOT NULL
            ORDER BY RANDOM()
            LIMIT 20
        """), {"sport": detail_sport})
        bad_samples = [
            {
                "outcome": r.outcome_name, "market": r.market_name,
                "external_id": r.external_id, "event_id": r.event_id,
                "source": r.source,
                "cal_prob": round(float(r.calibration_probability), 4),
                "opening_prob": round(float(r.opening_probability), 4) if r.opening_probability else None,
                "resolution_source": r.resolution_source,
                "snaps": r.snaps,
                "sibling_winners": r.sibling_winners,
                "event_commence": str(r.event_commence) if r.event_commence else None,
            }
            for r in sr.fetchall()
        ]
        null_ct = await db.execute(text("""
            SELECT
                COUNT(*) FILTER (WHERE e.commence_time IS NULL AND fm.event_id IS NOT NULL) AS linked_no_ct,
                COUNT(*) FILTER (WHERE fm.event_id IS NULL) AS unlinked,
                COUNT(*) FILTER (WHERE e.commence_time IS NOT NULL AND fm.event_id IS NOT NULL) AS linked_with_ct,
                COUNT(*) AS total,
                COUNT(*) FILTER (WHERE fm.source = 'kalshi') AS kalshi,
                COUNT(*) FILTER (WHERE fm.source = 'polymarket') AS polymarket,
                COUNT(*) FILTER (WHERE fm.source = 'datagolf') AS datagolf
            FROM futures_markets fm
            LEFT JOIN events e ON e.id = fm.event_id
            WHERE fm.status = 'resolved'
              AND fm.llm_sport_category = :sport
        """), {"sport": detail_sport})
        ct_row = null_ct.first()
        ct_debug = {
            "linked_no_commence_time": ct_row.linked_no_ct,
            "unlinked": ct_row.unlinked,
            "linked_with_commence_time": ct_row.linked_with_ct,
            "total": ct_row.total,
            "kalshi": ct_row.kalshi,
            "polymarket": ct_row.polymarket,
            "datagolf": ct_row.datagolf,
        } if ct_row else {}

    snapshot_debug = []
    if detail_sport:
        sd = await db.execute(text("""
            WITH cal_data AS (
                SELECT fo.calibration_probability, fo.is_winner,
                    fm.source,
                    CASE
                        WHEN """ + _KALSHI_GAME_WINNER_SERIES_SQL + """ THEN 'game'
                        WHEN fm.external_id LIKE 'KX%' AND fm.source = 'kalshi' THEN 'prop'
                        WHEN fm.source = 'polymarket' AND fm.event_id IS NOT NULL THEN 'pm_game'
                        ELSE 'pm_futures'
                    END AS market_type,
                    CASE
                        WHEN fo.calibration_probability < 0.05 THEN 0.025
                        WHEN fo.calibration_probability < 0.15 THEN 0.10
                        WHEN fo.calibration_probability < 0.25 THEN 0.20
                        WHEN fo.calibration_probability < 0.35 THEN 0.30
                        WHEN fo.calibration_probability < 0.45 THEN 0.40
                        WHEN fo.calibration_probability < 0.55 THEN 0.50
                        WHEN fo.calibration_probability < 0.65 THEN 0.60
                        WHEN fo.calibration_probability < 0.75 THEN 0.70
                        WHEN fo.calibration_probability < 0.85 THEN 0.80
                        WHEN fo.calibration_probability < 0.95 THEN 0.90
                        ELSE 0.975
                    END AS bucket_mid
                FROM futures_outcomes fo
                JOIN futures_markets fm ON fm.id = fo.market_id
                WHERE fm.status = 'resolved'
                  AND fm.llm_sport_category = :sport
                  AND fo.calibration_probability IS NOT NULL
                  AND fo.is_winner IS NOT NULL
            ),
            buckets AS (
                SELECT market_type, bucket_mid,
                       AVG(CASE WHEN is_winner THEN 1.0 ELSE 0.0 END) AS actual,
                       COUNT(*) AS n
                FROM cal_data
                GROUP BY market_type, bucket_mid
            )
            SELECT market_type,
                ROUND((SUM(ABS(actual - bucket_mid) * n) / SUM(n) * 100)::numeric, 2) AS mce,
                SUM(n) AS total
            FROM buckets
            GROUP BY market_type
            ORDER BY mce DESC
        """), {"sport": detail_sport})
        snapshot_debug = [
            {"type": r.market_type, "mce_pp": float(r.mce), "outcomes": int(r.total)}
            for r in sd.fetchall()
        ]

    bucket_breakdown = {}
    if detail_sport:
        bb = await db.execute(text("""
            WITH prop_data AS (
                SELECT fo.calibration_probability, fo.opening_probability,
                       fo.is_winner,
                       (SELECT COUNT(*) FROM futures_odds_snapshots fos WHERE fos.outcome_id = fo.id) AS snaps
                FROM futures_outcomes fo
                JOIN futures_markets fm ON fm.id = fo.market_id
                WHERE fm.status = 'resolved'
                  AND fm.llm_sport_category = :sport
                  AND fm.source = 'kalshi'
                  AND NOT """ + _KALSHI_GAME_WINNER_SERIES_SQL + """
                  AND fo.calibration_probability IS NOT NULL
                  AND fo.is_winner IS NOT NULL
            )
            SELECT
                COUNT(*) AS total,
                COUNT(*) FILTER (WHERE calibration_probability != opening_probability) AS cal_moved,
                COUNT(*) FILTER (WHERE calibration_probability != opening_probability AND NOT is_winner AND calibration_probability >= 0.65) AS cal_moved_high_losers,
                COUNT(*) FILTER (WHERE snaps <= 5) AS low_snap_le5,
                AVG(snaps)::numeric(10,1) AS avg_snaps,
                COUNT(*) FILTER (WHERE calibration_probability >= 0.65 AND NOT is_winner) AS high_cal_losers,
                COUNT(*) FILTER (WHERE calibration_probability >= 0.65) AS high_cal_total
            FROM prop_data
        """), {"sport": detail_sport})
        bb_row = bb.first()
        if bb_row:
            bucket_breakdown = {
                "total_props": bb_row.total,
                "cal_moved_from_opening": bb_row.cal_moved,
                "cal_moved_high_losers": bb_row.cal_moved_high_losers,
                "low_snap_le5": bb_row.low_snap_le5,
                "avg_snaps": float(bb_row.avg_snaps) if bb_row.avg_snaps else 0,
                "high_cal_losers": bb_row.high_cal_losers,
                "high_cal_total": bb_row.high_cal_total,
            }
        sim = await db.execute(text("""
            WITH prop_sim AS (
                SELECT fo.opening_probability AS p, fo.is_winner,
                    CASE
                        WHEN fo.opening_probability < 0.05 THEN 0.025
                        WHEN fo.opening_probability < 0.15 THEN 0.10
                        WHEN fo.opening_probability < 0.25 THEN 0.20
                        WHEN fo.opening_probability < 0.35 THEN 0.30
                        WHEN fo.opening_probability < 0.45 THEN 0.40
                        WHEN fo.opening_probability < 0.55 THEN 0.50
                        WHEN fo.opening_probability < 0.65 THEN 0.60
                        WHEN fo.opening_probability < 0.75 THEN 0.70
                        WHEN fo.opening_probability < 0.85 THEN 0.80
                        WHEN fo.opening_probability < 0.95 THEN 0.90
                        ELSE 0.975
                    END AS mid
                FROM futures_outcomes fo
                JOIN futures_markets fm ON fm.id = fo.market_id
                WHERE fm.status = 'resolved'
                  AND fm.llm_sport_category = :sport
                  AND fm.source = 'kalshi'
                  AND NOT """ + _KALSHI_GAME_WINNER_SERIES_SQL + """
                  AND fo.opening_probability IS NOT NULL
                  AND fo.is_winner IS NOT NULL
            ),
            b AS (
                SELECT mid, AVG(CASE WHEN is_winner THEN 1.0 ELSE 0.0 END) AS a, COUNT(*) AS n
                FROM prop_sim GROUP BY mid
            )
            SELECT ROUND((SUM(ABS(a - mid) * n) / SUM(n) * 100)::numeric, 2) AS mce FROM b
        """), {"sport": detail_sport})
        sim_row = sim.first()
        if sim_row and sim_row.mce is not None:
            bucket_breakdown["sim_mce_opening"] = float(sim_row.mce)
        vol_check = await db.execute(text("""
            SELECT
                COUNT(*) AS total,
                COUNT(*) FILTER (WHERE fm.volume > 0) AS has_volume,
                COUNT(*) FILTER (WHERE fm.volume > 10) AS vol_gt_10,
                COUNT(*) FILTER (WHERE fm.volume > 100) AS vol_gt_100,
                AVG(fm.volume) FILTER (WHERE fm.volume > 0) AS avg_vol,
                COUNT(*) FILTER (WHERE fo.calibration_probability >= 0.95
                    AND NOT fo.is_winner) AS top_bucket_losers,
                COUNT(*) FILTER (WHERE fo.calibration_probability >= 0.95
                    AND NOT fo.is_winner AND fm.volume > 0) AS top_losers_with_vol
            FROM futures_outcomes fo
            JOIN futures_markets fm ON fm.id = fo.market_id
            WHERE fm.status = 'resolved'
              AND fm.llm_sport_category = :sport
              AND fm.source = 'kalshi'
              AND NOT """ + _KALSHI_GAME_WINNER_SERIES_SQL + """
              AND fo.calibration_probability IS NOT NULL
              AND fo.is_winner IS NOT NULL
        """), {"sport": detail_sport})
        vr = vol_check.first()
        bucket_breakdown["volume_analysis"] = {
            "total_props": vr.total,
            "has_volume": vr.has_volume,
            "vol_gt_10": vr.vol_gt_10,
            "vol_gt_100": vr.vol_gt_100,
            "avg_vol_where_nonzero": round(float(vr.avg_vol), 1) if vr.avg_vol else 0,
            "top_bucket_losers": vr.top_bucket_losers,
            "top_losers_with_volume": vr.top_losers_with_vol,
        } if vr else {}

        orphan = await db.execute(text("""
            SELECT COUNT(*) AS cnt
            FROM futures_outcomes fo
            JOIN futures_markets fm ON fm.id = fo.market_id
            WHERE fm.status = 'resolved'
              AND fm.llm_sport_category = :sport
              AND fo.is_winner = false
              AND fo.resolution_source IS NULL
              AND EXISTS (
                  SELECT 1 FROM futures_outcomes fo2
                  WHERE fo2.market_id = fm.id AND fo2.is_winner = true
                    AND fo2.resolution_source NOT IN
                        ('pass2_guess', 'binary_higher_wins', 'multi_max_prob')
              )
        """), {"sport": detail_sport})
        orphan_row = orphan.scalar()
        bucket_breakdown["unresolved_in_partial_markets"] = orphan_row or 0

    return {
        "sports": sports, "detail_sport": detail_sport,
        "detail_buckets": detail_buckets, "bad_samples": bad_samples,
        "commence_time_debug": ct_debug if detail_sport else {},
        "snapshot_debug": snapshot_debug,
        "bucket_95_100_breakdown": bucket_breakdown,
    }


@router.get("/volume-stats")
async def volume_stats(
    request: Request, secret: str = Query(None),
    db: AsyncSession = Depends(get_db),
):
    """Check how many outcomes have volume populated."""
    _check_admin_secret(secret, request=request)
    try:
        r = await db.execute(text("""
            SELECT
                COUNT(*) AS total,
                COUNT(*) FILTER (WHERE fo.volume IS NOT NULL) AS has_volume,
                COUNT(*) FILTER (WHERE fo.volume = 0) AS vol_zero,
                COUNT(*) FILTER (WHERE fo.volume > 0) AS vol_positive,
                COUNT(*) FILTER (WHERE fo.volume IS NULL) AS vol_null,
                COUNT(*) FILTER (WHERE fo.external_id LIKE 'KX%%-%%-%%') AS submarket_ext,
                COUNT(*) FILTER (WHERE fo.external_id NOT LIKE 'KX%%-%%-%%') AS other_ext
            FROM futures_outcomes fo
            JOIN futures_markets fm ON fm.id = fo.market_id
            WHERE fm.source = 'kalshi' AND fm.status = 'resolved'
        """))
    except Exception as e:
        return {"error": str(e), "hint": "volume column may not exist — check if migration ran"}
    row = r.first()
    return {
        "total": row.total, "has_volume": row.has_volume,
        "vol_zero": row.vol_zero, "vol_positive": row.vol_positive,
        "vol_null": row.vol_null,
        "submarket_ext_format": row.submarket_ext,
        "other_ext_format": row.other_ext,
    }


@router.get("/calibration-90plus-losers")
async def calibration_90plus_losers(
    request: Request, secret: str = Query(None),
    category: str = Query("hockey"),
    db: AsyncSession = Depends(get_db),
):
    """Show actual outcomes in the 90%+ bucket that are losing."""
    _check_admin_secret(secret, request=request)

    r = await db.execute(text("""
        SELECT fo.name, fm.name AS market_name, fm.source,
               fm.external_id AS market_ext_id, fo.external_id AS outcome_ext_id,
               fo.opening_probability, fo.calibration_probability,
               fo.is_winner, fo.resolution_source,
               (SELECT COUNT(*) FROM futures_odds_snapshots fos WHERE fos.outcome_id = fo.id) AS snaps
        FROM futures_outcomes fo
        JOIN futures_markets fm ON fm.id = fo.market_id
        WHERE fm.status = 'resolved'
          AND COALESCE(fm.llm_sport_category, '') = :cat
          AND COALESCE(fo.calibration_probability, fo.opening_probability) >= 0.90
          AND fo.is_winner = false
          AND fo.opening_probability IS NOT NULL
          AND (fo.resolution_source IS NULL
               OR fo.resolution_source NOT IN ('pass2_guess', 'pass3_threshold',
                                                'did_not_play', 'withdrew'))
        ORDER BY RANDOM()
        LIMIT 25
    """), {"cat": category})
    samples = [
        {
            "outcome": row.name, "market": row.market_name[:50],
            "source": row.source, "mkt_ext": row.market_ext_id[:40],
            "outcome_ext": row.outcome_ext_id[:60] if row.outcome_ext_id else None,
            "open": round(float(row.opening_probability), 4) if row.opening_probability else None,
            "cal": round(float(row.calibration_probability), 4) if row.calibration_probability else None,
            "resolution": row.resolution_source, "snaps": row.snaps,
        }
        for row in r.fetchall()
    ]

    # Count totals
    r2 = await db.execute(text("""
        SELECT COUNT(*) AS total,
               COUNT(*) FILTER (WHERE fo.calibration_probability IS NULL) AS cal_null,
               COUNT(*) FILTER (WHERE fo.calibration_probability IS NOT NULL
                   AND fo.calibration_probability >= 0.90) AS cal_high,
               COUNT(*) FILTER (WHERE fo.calibration_probability IS NULL
                   AND fo.opening_probability >= 0.90) AS cal_null_open_high
        FROM futures_outcomes fo
        JOIN futures_markets fm ON fm.id = fo.market_id
        WHERE fm.status = 'resolved'
          AND COALESCE(fm.llm_sport_category, '') = :cat
          AND COALESCE(fo.calibration_probability, fo.opening_probability) >= 0.90
          AND fo.is_winner = false
          AND fo.opening_probability IS NOT NULL
          AND (fo.resolution_source IS NULL
               OR fo.resolution_source NOT IN ('pass2_guess', 'pass3_threshold',
                                                'did_not_play', 'withdrew'))
    """), {"cat": category})
    counts = r2.first()

    return {
        "category": category,
        "total_90plus_losers": counts.total,
        "breakdown": {
            "cal_null_open_high": counts.cal_null_open_high,
            "cal_high": counts.cal_high,
            "cal_null_total": counts.cal_null,
        },
        "samples": samples,
    }


@router.post("/datagolf-retag")
async def datagolf_retag(
    request: Request, secret: str = Query(None),
    db: AsyncSession = Depends(get_db_rw),
):
    """Retag DataGolf non-authoritative losers as did_not_play."""
    _check_admin_secret(secret, request=request)

    # Fix: restore multi_max_prob winners that were wrongly retagged
    fix = await db.execute(text("""
        UPDATE futures_outcomes fo
        SET resolution_source = 'multi_max_prob'
        FROM futures_markets fm
        WHERE fo.market_id = fm.id
          AND fm.source = 'datagolf'
          AND fo.is_winner = true
          AND fo.resolution_source = 'did_not_play'
    """))

    # Revert wrongly-tagged did_not_play outcomes: those that ARE on the
    # leaderboard (with CUT/MC/WD position) should be 'leaderboard', not
    # 'did_not_play'. Also revert outcomes in markets without leaderboards
    # — those should have NULL resolution_source (we can't determine status).
    revert_on_lb = await db.execute(text("""
        UPDATE futures_outcomes fo
        SET resolution_source = 'leaderboard'
        FROM futures_markets fm
        WHERE fo.market_id = fm.id
          AND fm.source = 'datagolf'
          AND fo.resolution_source = 'did_not_play'
          AND fo.is_winner = false
          AND fm.market_metadata->'leaderboard' IS NOT NULL
          AND jsonb_typeof(fm.market_metadata->'leaderboard') = 'array'
          AND EXISTS (
              SELECT 1
              FROM jsonb_array_elements(fm.market_metadata->'leaderboard') AS lb
              WHERE lb->>'dg_id' = SUBSTRING(fo.external_id FROM 4)
          )
    """))
    revert_no_lb = await db.execute(text("""
        UPDATE futures_outcomes fo
        SET resolution_source = NULL
        FROM futures_markets fm
        WHERE fo.market_id = fm.id
          AND fm.source = 'datagolf'
          AND fo.resolution_source = 'did_not_play'
          AND fo.is_winner = false
          AND (fm.market_metadata IS NULL
               OR fm.market_metadata->'leaderboard' IS NULL
               OR jsonb_typeof(fm.market_metadata->'leaderboard') != 'array')
    """))
    await db.commit()
    return {
        "restored_winners": fix.rowcount,
        "reverted_on_leaderboard": revert_on_lb.rowcount,
        "reverted_no_leaderboard": revert_no_lb.rowcount,
    }


@router.get("/calibration-datagolf-diagnosis")
async def datagolf_calibration_diagnosis(
    request: Request, secret: str = Query(None),
    db: AsyncSession = Depends(get_db),
):
    """Diagnose DataGolf 15.4pp MCE — check NULL is_winner hypothesis."""
    _check_admin_secret(secret, request=request)

    # 1. Resolution coverage by market type
    r1 = await db.execute(text("""
        SELECT SPLIT_PART(fm.external_id, ':', 4) AS mtype,
               COUNT(*) AS total,
               COUNT(*) FILTER (WHERE fo.is_winner = true) AS winners,
               COUNT(*) FILTER (WHERE fo.is_winner = false) AS losers,
               COUNT(*) FILTER (WHERE fo.is_winner IS NULL) AS unresolved
        FROM futures_outcomes fo
        JOIN futures_markets fm ON fm.id = fo.market_id
        WHERE fm.source = 'datagolf' AND fm.status = 'resolved'
        GROUP BY SPLIT_PART(fm.external_id, ':', 4)
        ORDER BY total DESC
    """))
    by_type = [dict(r._mapping) for r in r1.fetchall()]

    # 2. Per-bucket NULL is_winner count
    r2 = await db.execute(text("""
        SELECT LEAST(FLOOR(COALESCE(fo.calibration_probability, fo.opening_probability) * 10)::int, 9) AS bucket,
               COUNT(*) AS total,
               COUNT(*) FILTER (WHERE fo.is_winner = true) AS winners,
               COUNT(*) FILTER (WHERE fo.is_winner IS NULL) AS null_winner,
               ROUND(AVG(COALESCE(fo.calibration_probability, fo.opening_probability))::numeric, 3) AS avg_prob,
               ROUND((COUNT(*) FILTER (WHERE fo.is_winner = true)::numeric
                      / NULLIF(COUNT(*), 0)), 3) AS win_rate
        FROM futures_outcomes fo
        JOIN futures_markets fm ON fm.id = fo.market_id
        WHERE fm.source = 'datagolf' AND fm.status = 'resolved'
          AND fo.opening_probability IS NOT NULL
          AND fo.opening_probability > 0.005 AND fo.opening_probability < 0.98
        GROUP BY bucket ORDER BY bucket
    """))
    by_bucket = [dict(r._mapping) for r in r2.fetchall()]

    # 3. Resolution source distribution
    r3 = await db.execute(text("""
        SELECT COALESCE(fo.resolution_source, 'NULL') AS src,
               COUNT(*) AS n,
               COUNT(*) FILTER (WHERE fo.is_winner = true) AS winners,
               COUNT(*) FILTER (WHERE fo.is_winner IS NULL) AS null_winner
        FROM futures_outcomes fo
        JOIN futures_markets fm ON fm.id = fo.market_id
        WHERE fm.source = 'datagolf' AND fm.status = 'resolved'
        GROUP BY fo.resolution_source ORDER BY n DESC
    """))
    by_source = [dict(r._mapping) for r in r3.fetchall()]

    # 4. Simulated MCE excluding NULL is_winner
    r4 = await db.execute(text("""
        WITH dg AS (
            SELECT COALESCE(fo.calibration_probability, fo.opening_probability) AS p,
                   fo.is_winner,
                   CASE
                       WHEN COALESCE(fo.calibration_probability, fo.opening_probability) < 0.05 THEN 0.025
                       WHEN COALESCE(fo.calibration_probability, fo.opening_probability) < 0.15 THEN 0.10
                       WHEN COALESCE(fo.calibration_probability, fo.opening_probability) < 0.25 THEN 0.20
                       WHEN COALESCE(fo.calibration_probability, fo.opening_probability) < 0.35 THEN 0.30
                       WHEN COALESCE(fo.calibration_probability, fo.opening_probability) < 0.45 THEN 0.40
                       WHEN COALESCE(fo.calibration_probability, fo.opening_probability) < 0.55 THEN 0.50
                       WHEN COALESCE(fo.calibration_probability, fo.opening_probability) < 0.65 THEN 0.60
                       WHEN COALESCE(fo.calibration_probability, fo.opening_probability) < 0.75 THEN 0.70
                       WHEN COALESCE(fo.calibration_probability, fo.opening_probability) < 0.85 THEN 0.80
                       WHEN COALESCE(fo.calibration_probability, fo.opening_probability) < 0.95 THEN 0.90
                       ELSE 0.975
                   END AS mid
            FROM futures_outcomes fo
            JOIN futures_markets fm ON fm.id = fo.market_id
            WHERE fm.source = 'datagolf' AND fm.status = 'resolved'
              AND fo.is_winner IS NOT NULL
              AND fo.opening_probability > 0.005 AND fo.opening_probability < 0.98
        ),
        b AS (
            SELECT mid, AVG(CASE WHEN is_winner THEN 1.0 ELSE 0.0 END) AS a, COUNT(*) AS n
            FROM dg GROUP BY mid
        )
        SELECT ROUND((SUM(ABS(a - mid) * n) / SUM(n) * 100)::numeric, 2) AS mce,
               SUM(n) AS outcomes
        FROM b
    """))
    sim = r4.first()

    # 5. Cal prob vs opening prob
    r5 = await db.execute(text("""
        SELECT
            COUNT(*) AS total,
            COUNT(*) FILTER (WHERE fo.calibration_probability IS NULL) AS cal_null,
            COUNT(*) FILTER (WHERE fo.calibration_probability IS NOT NULL
                AND fo.calibration_probability = fo.opening_probability) AS cal_eq_open,
            COUNT(*) FILTER (WHERE fo.calibration_probability IS NOT NULL
                AND fo.calibration_probability != fo.opening_probability) AS cal_diff,
            ROUND(AVG(fo.opening_probability)::numeric, 4) AS avg_open,
            ROUND(AVG(fo.calibration_probability)::numeric, 4) AS avg_cal
        FROM futures_outcomes fo
        JOIN futures_markets fm ON fm.id = fo.market_id
        WHERE fm.source = 'datagolf' AND fm.status = 'resolved'
          AND fo.opening_probability IS NOT NULL
    """))
    cp = r5.first()

    # 6. Per-bucket using ONLY calibration_probability (no COALESCE)
    r6 = await db.execute(text("""
        WITH dg AS (
            SELECT fo.calibration_probability AS p, fo.is_winner,
                   LEAST(FLOOR(fo.calibration_probability * 10)::int, 9) AS bucket
            FROM futures_outcomes fo
            JOIN futures_markets fm ON fm.id = fo.market_id
            WHERE fm.source = 'datagolf' AND fm.status = 'resolved'
              AND fo.calibration_probability IS NOT NULL
              AND fo.is_winner IS NOT NULL
              AND fo.calibration_probability > 0.005 AND fo.calibration_probability < 0.98
        )
        SELECT bucket, COUNT(*) AS n,
               ROUND(AVG(p)::numeric, 3) AS avg_prob,
               ROUND(AVG(CASE WHEN is_winner THEN 1.0 ELSE 0.0 END)::numeric, 3) AS win_rate
        FROM dg GROUP BY bucket ORDER BY bucket
    """))
    cal_only_buckets = [dict(r._mapping) for r in r6.fetchall()]

    # 7. Sample high-probability losers
    r7 = await db.execute(text("""
        SELECT fo.name, fm.name AS market_name,
               SPLIT_PART(fm.external_id, ':', 4) AS mtype,
               fo.opening_probability, fo.calibration_probability,
               fo.is_winner, fo.resolution_source
        FROM futures_outcomes fo
        JOIN futures_markets fm ON fm.id = fo.market_id
        WHERE fm.source = 'datagolf' AND fm.status = 'resolved'
          AND COALESCE(fo.calibration_probability, fo.opening_probability) >= 0.40
          AND fo.is_winner = false
        ORDER BY COALESCE(fo.calibration_probability, fo.opening_probability) DESC
        LIMIT 10
    """))
    high_losers = [
        {"name": r.name, "market": r.market_name[:40], "type": r.mtype,
         "open": round(float(r.opening_probability), 3) if r.opening_probability else None,
         "cal": round(float(r.calibration_probability), 3) if r.calibration_probability else None,
         "res": r.resolution_source}
        for r in r7.fetchall()
    ]

    # 8. Probability sum check per market
    r8 = await db.execute(text("""
        SELECT fm.name, fm.external_id,
               SPLIT_PART(fm.external_id, ':', 4) AS mtype,
               COUNT(fo.id) AS outcomes,
               ROUND(SUM(COALESCE(fo.calibration_probability, fo.opening_probability))::numeric, 2) AS prob_sum,
               ROUND(SUM(fo.opening_probability)::numeric, 2) AS open_sum,
               COUNT(*) FILTER (WHERE fo.is_winner = true) AS winners
        FROM futures_outcomes fo
        JOIN futures_markets fm ON fm.id = fo.market_id
        WHERE fm.source = 'datagolf' AND fm.status = 'resolved'
          AND fo.opening_probability IS NOT NULL
        GROUP BY fm.id, fm.name, fm.external_id
        ORDER BY prob_sum DESC
        LIMIT 15
    """))
    prob_sums = [dict(r._mapping) for r in r8.fetchall()]

    # 9a. Per-market-type MCE excluding did_not_play/withdrew
    r9a = await db.execute(text("""
        WITH dg AS (
            SELECT SPLIT_PART(fm.external_id, ':', 4) AS mtype,
                   COALESCE(fo.calibration_probability, fo.opening_probability) AS p,
                   fo.is_winner,
                   CASE
                       WHEN COALESCE(fo.calibration_probability, fo.opening_probability) < 0.05 THEN 0.025
                       WHEN COALESCE(fo.calibration_probability, fo.opening_probability) < 0.15 THEN 0.10
                       WHEN COALESCE(fo.calibration_probability, fo.opening_probability) < 0.25 THEN 0.20
                       WHEN COALESCE(fo.calibration_probability, fo.opening_probability) < 0.35 THEN 0.30
                       WHEN COALESCE(fo.calibration_probability, fo.opening_probability) < 0.45 THEN 0.40
                       WHEN COALESCE(fo.calibration_probability, fo.opening_probability) < 0.55 THEN 0.50
                       WHEN COALESCE(fo.calibration_probability, fo.opening_probability) < 0.65 THEN 0.60
                       WHEN COALESCE(fo.calibration_probability, fo.opening_probability) < 0.75 THEN 0.70
                       WHEN COALESCE(fo.calibration_probability, fo.opening_probability) < 0.85 THEN 0.80
                       WHEN COALESCE(fo.calibration_probability, fo.opening_probability) < 0.95 THEN 0.90
                       ELSE 0.975
                   END AS mid
            FROM futures_outcomes fo
            JOIN futures_markets fm ON fm.id = fo.market_id
            WHERE fm.source = 'datagolf' AND fm.status = 'resolved'
              AND fo.is_winner IS NOT NULL
              AND fo.opening_probability > 0.005 AND fo.opening_probability < 0.98
              AND (fo.resolution_source IS NULL
                   OR fo.resolution_source NOT IN ('did_not_play', 'withdrew', 'pass2_guess', 'pass3_threshold'))
        ),
        b AS (
            SELECT mtype, mid,
                   AVG(CASE WHEN is_winner THEN 1.0 ELSE 0.0 END) AS a,
                   COUNT(*) AS n
            FROM dg GROUP BY mtype, mid
        )
        SELECT mtype,
            ROUND((SUM(ABS(a - mid) * n) / SUM(n) * 100)::numeric, 2) AS mce,
            SUM(n) AS outcomes
        FROM b GROUP BY mtype ORDER BY mce DESC
    """))
    per_type_mce = [
        {"type": r.mtype, "mce_pp": float(r.mce), "outcomes": int(r.outcomes)}
        for r in r9a.fetchall()
    ]

    # 9. Leaderboard analysis for make_cut markets
    r9 = await db.execute(text("""
        SELECT fm.name, fm.external_id,
               jsonb_array_length(fm.market_metadata->'leaderboard') AS lb_size,
               (SELECT COUNT(*) FROM jsonb_array_elements(fm.market_metadata->'leaderboard') lb
                WHERE lb->>'position' ~ '^T?[0-9]+$') AS numeric_pos,
               (SELECT COUNT(*) FROM jsonb_array_elements(fm.market_metadata->'leaderboard') lb
                WHERE UPPER(lb->>'position') IN ('CUT','MC','MDF','WD','DQ','DNS','W/D')) AS cut_pos,
               (SELECT COUNT(*) FROM futures_outcomes fo
                WHERE fo.market_id = fm.id AND fo.is_winner = true) AS fo_winners,
               (SELECT COUNT(*) FROM futures_outcomes fo
                WHERE fo.market_id = fm.id AND fo.is_winner = false
                  AND fo.resolution_source NOT IN ('did_not_play','withdrew')) AS fo_losers_in_cal
        FROM futures_markets fm
        WHERE fm.source = 'datagolf' AND fm.status = 'resolved'
          AND SPLIT_PART(fm.external_id, ':', 4) = 'make_cut'
          AND fm.market_metadata->'leaderboard' IS NOT NULL
          AND jsonb_typeof(fm.market_metadata->'leaderboard') = 'array'
        ORDER BY jsonb_array_length(fm.market_metadata->'leaderboard') DESC
        LIMIT 10
    """))
    spot_check = [
        {"name": r.name[:45], "lb_size": r.lb_size, "numeric": r.numeric_pos,
         "cut": r.cut_pos, "fo_winners": r.fo_winners, "fo_losers_in_cal": r.fo_losers_in_cal}
        for r in r9.fetchall()
    ]

    # 10. Sample losers in calibration for a truncated-lb tournament
    r10 = await db.execute(text("""
        SELECT fo.name, fo.opening_probability, fo.is_winner,
               fo.resolution_source,
               (SELECT lb->>'position' FROM jsonb_array_elements(fm.market_metadata->'leaderboard') lb
                WHERE lb->>'dg_id' = SUBSTRING(fo.external_id FROM 4) LIMIT 1) AS lb_position
        FROM futures_outcomes fo
        JOIN futures_markets fm ON fm.id = fo.market_id
        WHERE fm.source = 'datagolf' AND fm.status = 'resolved'
          AND fm.name LIKE '%PLAYERS%Make the Cut%'
          AND fo.is_winner = false
          AND fo.resolution_source NOT IN ('did_not_play', 'withdrew')
        ORDER BY fo.opening_probability DESC
        LIMIT 10
    """))
    truncated_losers = [
        {"name": r.name, "open": round(float(r.opening_probability), 3) if r.opening_probability else None,
         "res": r.resolution_source, "lb_pos": r.lb_position}
        for r in r10.fetchall()
    ]

    # 11. Make_cut breakdown
    r11 = await db.execute(text("""
        SELECT COUNT(*) AS total,
               COUNT(*) FILTER (WHERE fo.is_winner) AS winners,
               COUNT(*) FILTER (WHERE NOT fo.is_winner) AS losers,
               COUNT(*) FILTER (WHERE fo.opening_probability IS NOT NULL) AS has_open,
               COUNT(*) FILTER (WHERE fo.calibration_probability IS NOT NULL) AS has_cal,
               COUNT(*) FILTER (WHERE fo.resolution_source = 'did_not_play') AS dnp,
               COUNT(*) FILTER (WHERE fo.resolution_source = 'leaderboard') AS lb
        FROM futures_outcomes fo
        JOIN futures_markets fm ON fm.id = fo.market_id
        WHERE fm.source = 'datagolf' AND fm.status = 'resolved'
          AND SPLIT_PART(fm.external_id, ':', 4) = 'make_cut'
    """))
    mc_row = r11.first()
    make_cut_detail = {
        "total": mc_row.total, "winners": mc_row.winners, "losers": mc_row.losers,
        "has_open": mc_row.has_open, "has_cal": mc_row.has_cal,
        "did_not_play": mc_row.dnp, "leaderboard": mc_row.lb,
    } if mc_row else {}

    return {
        "by_market_type": by_type,
        "by_bucket": by_bucket,
        "by_resolution_source": by_source,
        "simulated_mce_excluding_null": {
            "mce_pp": float(sim.mce) if sim and sim.mce else None,
            "outcomes": int(sim.outcomes) if sim and sim.outcomes else 0,
        },
        "cal_vs_opening": {
            "total": cp.total, "cal_null": cp.cal_null,
            "cal_eq_open": cp.cal_eq_open, "cal_diff": cp.cal_diff,
            "avg_open": float(cp.avg_open) if cp.avg_open else None,
            "avg_cal": float(cp.avg_cal) if cp.avg_cal else None,
        } if cp else {},
        "cal_only_buckets": cal_only_buckets,
        "high_probability_losers": high_losers,
        "probability_sums": prob_sums,
        "per_type_mce": per_type_mce,
        "leaderboard_analysis": spot_check,
        "truncated_lb_losers": truncated_losers,
        "make_cut_detail": make_cut_detail,
    }
