"""Admin endpoints for discover quality, engagement, bug reports, and feedback."""


import os
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request

from pydantic import BaseModel, Field

from sqlalchemy import select, update, and_, case, text, func

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import or_
from sqlalchemy.orm import selectinload

from app.models import Event, FuturesMarket

from app.models.models import (
    BugReport,
    DiscoverGroundTruthDiagnostic,
    DiscoverInteraction,
    DiscoverLabelEvalRun,
    DiscoverReviewDecision,
    ExternalCuratorGroundTruthItem,
    SearchQueryLog,
)

from app.services import get_db, get_db_rw

from app.routes.admin_utils import _check_admin_secret, _check_admin_auth, _safe_send_task
from app.utils.external_curator_ground_truth import (
    load_external_curator_ground_truth_report_from_env,
)
from app.utils.external_curator_freshness import (
    classify_corpus as classify_external_curator_corpus,
)
from app.utils.feed_quality_debug import stale_root_cause_for_reason
from app.utils.ground_truth_health import (
    assess_ground_truth_report_health,
    summarize_ground_truth_health,
)
from app.utils.persisted_external_curator_ground_truth import (
    import_external_curator_ground_truth_rows,
    load_persisted_external_curator_ground_truth_report,
    merge_external_curator_ground_truth_reports,
)
from app.utils.polymarket_email_ground_truth import (
    load_polymarket_email_ground_truth_report_from_env,
)
from app.utils.discover_label_eval_runs import serialize_eval_run

import logging
logger = logging.getLogger(__name__)


router = APIRouter()


_BUG_FIXED_EMAIL_STATUSES = {"fixed", "actioned"}
_BUG_FIXED_EMAIL_TASK_NAME = "app.tasks.send_bug_fixed_email"
_VALID_BUG_CATEGORIES = {"ui", "data_quality", "performance", "feature_request", "ios", "other"}


@router.get("/search-log/recent")
async def list_recent_search_queries(
    request: Request, secret: str = Query(None),
    limit: int = Query(50, ge=1, le=200),
    zero_only: bool = Query(False, description="Only queries that returned 0 results (search misses)"),
    db: AsyncSession = Depends(get_db),
):
    """#239 Item 4: recent /api/events/search queries — what people search for,
    whether it returned results, and the leading result. ``zero_only=true`` surfaces
    the search-miss tail (the Instant Answers program's #1 target)."""
    _check_admin_secret(secret, request=request)

    from app.tasks.search_query_retention import SEARCH_LOG_AGGREGATE_ORIGIN

    raw_filter = or_(
        SearchQueryLog.origin.is_(None),
        SearchQueryLog.origin != SEARCH_LOG_AGGREGATE_ORIGIN,
    )
    stmt = (
        select(SearchQueryLog)
        .where(raw_filter)
        .order_by(SearchQueryLog.created_at.desc())
    )
    if zero_only:
        stmt = stmt.where(SearchQueryLog.result_count == 0)
    rows = (await db.execute(stmt.limit(limit))).scalars().all()

    # Lightweight 24h aggregate so the ops read shows miss-rate at a glance.
    since = datetime.now(timezone.utc) - timedelta(hours=24)
    total_24h = (await db.execute(
        select(func.count()).select_from(SearchQueryLog)
        .where(raw_filter, SearchQueryLog.created_at >= since)
    )).scalar() or 0
    zero_24h = (await db.execute(
        select(func.count()).select_from(SearchQueryLog)
        .where(raw_filter, SearchQueryLog.created_at >= since, SearchQueryLog.result_count == 0)
    )).scalar() or 0

    return {
        "count": len(rows),
        "total_24h": total_24h,
        "zero_result_24h": zero_24h,
        "queries": [
            {
                "id": r.id,
                "query": r.query,
                "result_count": r.result_count,
                "top_result_id": r.top_result_id,
                "user_id": r.user_id,
                "session_id": r.session_id,
                "created_at": r.created_at.isoformat() if r.created_at else None,
            }
            for r in rows
        ],
    }


@router.get("/discover-label-eval/runs")
async def list_discover_label_eval_runs(
    request: Request, secret: str = Query(None),
    limit: int = Query(20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
):
    """List recent persisted Discover human-label eval runs."""
    _check_admin_secret(secret, request=request)

    result = await db.execute(
        select(DiscoverLabelEvalRun)
        .order_by(DiscoverLabelEvalRun.captured_at.desc())
        .limit(limit)
    )
    return {
        "runs": [
            serialize_eval_run(run, include_details=False)
            for run in result.scalars().all()
        ]
    }


@router.get("/discover-label-eval/trends")
async def list_discover_label_eval_trends(
    request: Request, secret: str = Query(None),
    limit: int = Query(12, ge=2, le=50),
    db: AsyncSession = Depends(get_db),
):
    """Return recent label eval runs with run-over-run metric deltas."""
    _check_admin_secret(secret, request=request)

    result = await db.execute(
        select(DiscoverLabelEvalRun)
        .order_by(DiscoverLabelEvalRun.captured_at.desc())
        .limit(limit)
    )
    runs = [serialize_eval_run(run, include_details=False) for run in result.scalars().all()]
    metric_keys = [
        "tapworthy_at_k",
        "boring_rate_at_k",
        "duplicate_family_rate_at_k",
        "unclear_rate_at_k",
        "bad_explanation_rate_at_k",
        "bad_image_rate_at_k",
        "broad_appeal_at_k",
        "fixable_interest_rate_at_k",
        "tapworthy_recall_at_k",
    ]
    for index, run in enumerate(runs):
        previous = runs[index + 1] if index + 1 < len(runs) else None
        deltas = {}
        if previous:
            for key in metric_keys:
                current = run.get(key)
                old = previous.get(key)
                if current is not None and old is not None:
                    deltas[key] = round(float(current) - float(old), 6)
        run["deltas"] = deltas
    return {"runs": runs}


# Position-normalized engagement (#142/RANK-2). Raw open/dismiss/like counts are
# confounded by feed position — cards near the top get more of every action. The
# only honest comparison is rate-per-rank-bucket: action count / impressions at
# the same rank. rank is stored on every interaction row (feed.py:347).
_ENGAGEMENT_RANK_BUCKETS = ["01-03", "04-06", "07-10", "11-20", "21-50", "51+"]
_OPEN_ACTIONS = ("open", "detail_click")
_LIKE_ACTIONS = ("like",)
_DISMISS_ACTIONS = ("dismiss",)


def _rank_bucket_case():
    rank = DiscoverInteraction.rank
    return case(
        (rank <= 3, "01-03"),
        (rank <= 6, "04-06"),
        (rank <= 10, "07-10"),
        (rank <= 20, "11-20"),
        (rank <= 50, "21-50"),
        else_="51+",
    )


async def _rank_bucketed_engagement(
    db: AsyncSession,
    *,
    days: int,
    surface: Optional[str],
) -> list[dict[str, Any]]:
    since = datetime.now(timezone.utc) - timedelta(days=days)
    bucket = _rank_bucket_case().label("bucket")
    filters = [
        DiscoverInteraction.created_at >= since,
        DiscoverInteraction.rank.isnot(None),
    ]
    if surface:
        filters.append(DiscoverInteraction.surface == surface)
    result = await db.execute(
        select(
            bucket,
            func.count()
            .filter(DiscoverInteraction.action == "impression")
            .label("impressions"),
            func.count()
            .filter(DiscoverInteraction.action.in_(_OPEN_ACTIONS))
            .label("opens"),
            func.count()
            .filter(DiscoverInteraction.action.in_(_DISMISS_ACTIONS))
            .label("dismisses"),
            func.count()
            .filter(DiscoverInteraction.action.in_(_LIKE_ACTIONS))
            .label("likes"),
        )
        .where(and_(*filters))
        .group_by(bucket)
    )
    by_bucket = {row.bucket: row for row in result.all()}
    rows = []
    for label in _ENGAGEMENT_RANK_BUCKETS:
        row = by_bucket.get(label)
        impressions = int(row.impressions) if row else 0
        opens = int(row.opens) if row else 0
        dismisses = int(row.dismisses) if row else 0
        likes = int(row.likes) if row else 0
        rows.append(
            {
                "rank_bucket": label,
                "impressions": impressions,
                "opens": opens,
                "dismisses": dismisses,
                "likes": likes,
                "open_rate": round(opens / impressions, 4) if impressions else None,
                "dismiss_rate": round(dismisses / impressions, 4) if impressions else None,
                "like_rate": round(likes / impressions, 4) if impressions else None,
            }
        )
    return rows


@router.get("/discover-engagement/rank-buckets")
async def discover_engagement_rank_buckets(
    request: Request, secret: str = Query(None),
    surface: Optional[str] = Query(None),
    db: AsyncSession = Depends(get_db),
):
    """Position-normalized open/dismiss/like rates by rank bucket (7d + 30d).

    Rates are action-count / impressions within the same rank bucket, so they can
    be compared across positions (raw counts cannot — they track position, not
    quality). No modeling here; just honest rank-bucketed tables (#142/RANK-2).
    """
    _check_admin_secret(secret, request=request)
    windows = {}
    for label, days in (("7d", 7), ("30d", 30)):
        windows[label] = await _rank_bucketed_engagement(
            db, days=days, surface=surface
        )
    return {
        "surface": surface or "all",
        "rank_buckets": _ENGAGEMENT_RANK_BUCKETS,
        "note": (
            "Rates are per-rank-bucket (action/impressions at the same rank). "
            "Raw counts are position-confounded and not comparable across ranks."
        ),
        "windows": windows,
    }


@router.get("/discover-label-eval/runs/{run_id}")
async def get_discover_label_eval_run(
    run_id: str,
    request: Request, secret: str = Query(None),
    db: AsyncSession = Depends(get_db),
):
    """Return full details for one persisted Discover human-label eval run."""
    _check_admin_secret(secret, request=request)

    result = await db.execute(
        select(DiscoverLabelEvalRun).where(DiscoverLabelEvalRun.run_id == run_id)
    )
    run = result.scalars().first()
    if not run:
        raise HTTPException(status_code=404, detail="Eval run not found")
    return serialize_eval_run(run, include_details=True)


@router.post("/discover-label-eval/snapshot")
async def trigger_discover_label_eval_snapshot(
    request: Request, secret: str = Query(None),
    days: int = Query(30, ge=1, le=365),
    top_k: int = Query(20, ge=1, le=100),
    limit: int = Query(5000, ge=1, le=50000),
    surface: str | None = Query(None),
    reviewer: str | None = Query(None),
):
    """Queue a persisted Discover human-label eval snapshot."""
    _check_admin_secret(secret, request=request)

    from app.tasks import celery_app

    task = _safe_send_task(
        "app.tasks.snapshot_discover_label_eval_run",
        kwargs={
            "days": days,
            "top_k": top_k,
            "limit": limit,
            "surface": surface,
            "reviewer": reviewer,
        },
    )
    return {
        "queued": True,
        "task_id": task.id,
        "days": days,
        "top_k": top_k,
        "limit": limit,
        "surface": surface,
        "reviewer": reviewer,
    }


class ExternalCuratorGroundTruthImportRequest(BaseModel):
    rows: list[dict[str, Any]] = Field(default_factory=list, max_length=500)


def _has_resolution_summary(resolution_summary: Optional[str]) -> bool:
    return bool(resolution_summary and resolution_summary.strip())


def _should_enqueue_bug_fixed_email(
    *,
    previous_status: Optional[str],
    final_status: Optional[str],
    final_resolution_summary: Optional[str],
    notification_sent_at: Optional[datetime],
    previous_resolution_summary: Optional[str] = None,
) -> bool:
    return (
        final_status in _BUG_FIXED_EMAIL_STATUSES
        and (
            previous_status not in _BUG_FIXED_EMAIL_STATUSES
            or not _has_resolution_summary(previous_resolution_summary)
        )
        and _has_resolution_summary(final_resolution_summary)
        and notification_sent_at is None
    )


def _enqueue_bug_fixed_email(report_id: int) -> None:
    try:
        from app.tasks import celery_app

        _safe_send_task(_BUG_FIXED_EMAIL_TASK_NAME, args=[report_id])
    except Exception as exc:
        logger.warning("Bug fix email enqueue failed for report %d: %s", report_id, exc)


def _suggest_bug_report_category(
    description: Optional[str],
    app_state: Optional[dict],
) -> Optional[str]:
    """Return a deterministic admin category only when metadata is decisive."""
    from app.routes.feedback import categorize_bug_report

    category = categorize_bug_report(description, app_state)
    if category and category != "other":
        return category
    return None


@router.get("/hook-coverage")
async def hook_coverage(
    request: Request, secret: str = Query(None),
    db: AsyncSession = Depends(get_db),
):
    """Hook description and image coverage stats for open markets."""
    _check_admin_secret(secret, request=request)
    from sqlalchemy import text
    result = await db.execute(text("""
        SELECT
            COUNT(*) AS total,
            COUNT(hook_description) AS with_hook,
            COUNT(image_url) AS with_image,
            MAX(hook_generated_at) AS latest_hook,
            COUNT(*) FILTER (WHERE hook_generated_at > NOW() - INTERVAL '24 hours') AS hooks_last_24h,
            COUNT(*) FILTER (WHERE market_tier <= 3) AS tier_1_3_total,
            COUNT(*) FILTER (WHERE market_tier <= 3 AND hook_description IS NOT NULL) AS tier_1_3_with_hook
        FROM futures_markets WHERE status = 'open'
    """))
    r = result.first()
    return {
        "total_open": r.total,
        "with_hook": r.with_hook,
        "with_image": r.with_image,
        "hook_pct": round(r.with_hook / r.total * 100, 1) if r.total else 0,
        "image_pct": round(r.with_image / r.total * 100, 1) if r.total else 0,
        "latest_hook_generated_at": r.latest_hook.isoformat() if r.latest_hook else None,
        "hooks_generated_last_24h": r.hooks_last_24h,
        "tier_1_3_total": r.tier_1_3_total,
        "tier_1_3_with_hook": r.tier_1_3_with_hook,
        "tier_1_3_hook_pct": round(r.tier_1_3_with_hook / r.tier_1_3_total * 100, 1) if r.tier_1_3_total else 0,
    }


@router.post("/hook-enrichment/trigger")
async def trigger_hook_enrichment(
    request: Request, secret: str = Query(None),
    limit: int = Query(100, ge=1, le=250),
):
    """Queue hook enrichment for feed-prioritized open markets."""
    _check_admin_secret(secret, request=request)

    from app.tasks import celery_app

    task = _safe_send_task("app.tasks.enrich_market_hooks", kwargs={"limit": limit})
    return {
        "queued": True,
        "task_id": task.id,
        "limit": limit,
    }


@router.get("/discover-quality/trace/{market_id}")
async def discover_quality_market_trace(
    market_id: int,
    request: Request, secret: str = Query(None),
    include_events: bool = Query(False),
    event_pct: float = Query(0.15, ge=0, le=1),
    limit: int = Query(50, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
):
    """Explain how a futures market flows through Discover ranking."""
    _check_admin_secret(secret, request=request)

    from app.routes.feed import build_discover_market_trace

    trace = await build_discover_market_trace(
        db,
        market_id,
        include_events=include_events,
        event_pct=event_pct,
        limit=limit,
    )
    if not trace:
        raise HTTPException(status_code=404, detail="Market not found")
    return trace


@router.get("/discover-quality/effective-settlement-followups")
async def list_effective_settlement_followups(
    request: Request, secret: str = Query(None),
    limit: int = Query(100, ge=1, le=500),
    db: AsyncSession = Depends(get_db),
):
    """List open sports futures suppressed as effectively settled for ops follow-up."""
    _check_admin_secret(secret, request=request)

    from app.routes.feed import (
        DISCOVER_SPORTS_CATEGORIES,
        build_effective_settlement_followup_item,
    )

    now = datetime.now(timezone.utc)
    result = await db.execute(
        select(FuturesMarket)
        .options(selectinload(FuturesMarket.outcomes))
        .where(
            FuturesMarket.status == "open",
            FuturesMarket.event_id.is_(None),
            FuturesMarket.llm_sport_category.in_(DISCOVER_SPORTS_CATEGORIES),
        )
        .order_by(FuturesMarket.updated_at.desc().nullslast(), FuturesMarket.id.desc())
        .limit(min(limit * 5, 1000))
    )
    rows = []
    for market in result.scalars().all():
        item = build_effective_settlement_followup_item(market, now)
        if item:
            rows.append(item)
        if len(rows) >= limit:
            break

    source_counts: dict[str, int] = {}
    category_counts: dict[str, int] = {}
    age_buckets: dict[str, int] = {}
    for row in rows:
        source_key = row.get("source") or "unknown"
        category_key = row.get("llm_sport_category") or "unknown"
        source_counts[source_key] = source_counts.get(source_key, 0) + 1
        category_counts[category_key] = category_counts.get(category_key, 0) + 1
        age_buckets[row["age_bucket"]] = age_buckets.get(row["age_bucket"], 0) + 1

    return {
        "generated_at": now.isoformat(),
        "limit": limit,
        "count": len(rows),
        "source_counts": source_counts,
        "category_counts": category_counts,
        "age_buckets": age_buckets,
        "items": rows,
    }


_DISCOVER_CONFIG_KEY = "bainluck:discover_runtime_config"


class DiscoverReviewDecisionIn(BaseModel):
    item_type: str = Field(..., max_length=20)
    item_id: str = Field(..., max_length=100)
    item_name: Optional[str] = Field(None, max_length=300)
    category: Optional[str] = Field(None, max_length=80)
    surface: Optional[str] = Field(None, max_length=20)
    auth_segment: Optional[str] = Field(None, max_length=20)
    family_key: Optional[str] = Field(None, max_length=300)
    archetype: Optional[str] = Field(None, max_length=80)
    decision: str = Field(..., max_length=40)
    admin_notes: Optional[str] = Field(None, max_length=5000)


def _discover_config_defaults() -> dict:
    return {
        "interaction_suppression_enabled": os.getenv("DISCOVER_INTERACTION_SUPPRESSION", "true").lower() != "false",
        "seen_suppression_hours": float(os.getenv("DISCOVER_SEEN_SUPPRESSION_HOURS", "48")),
        "dismiss_suppression_days": float(os.getenv("DISCOVER_DISMISS_SUPPRESSION_DAYS", "14")),
        "stale_no_movement_days": float(os.getenv("DISCOVER_STALE_NO_MOVEMENT_DAYS", "2")),
        "no_resolution_stale_days": float(os.getenv("DISCOVER_NO_RESOLUTION_STALE_DAYS", "5")),
    }


async def _load_discover_runtime_config() -> dict:
    config = _discover_config_defaults()
    try:
        from app.tasks.redis_state import get_async_redis_client

        redis = get_async_redis_client()
        raw = await redis.hgetall(_DISCOVER_CONFIG_KEY)
        if raw:
            decoded = {
                (k.decode() if isinstance(k, bytes) else k): (v.decode() if isinstance(v, bytes) else v)
                for k, v in raw.items()
            }
            if "interaction_suppression_enabled" in decoded:
                config["interaction_suppression_enabled"] = decoded["interaction_suppression_enabled"].lower() == "true"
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


@router.get("/discover-config")
async def get_discover_runtime_config(
    request: Request, secret: str = Query(None),
):
    _check_admin_secret(secret, request=request)
    return await _load_discover_runtime_config()


@router.post("/discover-config")
async def update_discover_runtime_config(
    request: Request, secret: str = Query(None),
    body: dict = Body(...),
):
    _check_admin_secret(secret, request=request)

    allowed = _discover_config_defaults()
    values = {}
    for key, default in allowed.items():
        if key not in body:
            continue
        value = body[key]
        if isinstance(default, bool):
            values[key] = "true" if bool(value) else "false"
        else:
            number = float(value)
            if number < 0:
                raise HTTPException(status_code=400, detail=f"{key} must be non-negative")
            values[key] = str(number)
    if not values:
        raise HTTPException(status_code=400, detail="No valid Discover config fields provided")

    try:
        from app.tasks.redis_state import get_async_redis_client

        redis = get_async_redis_client()
        await redis.hset(_DISCOVER_CONFIG_KEY, mapping=values)
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Redis unavailable: {exc}") from exc
    return await _load_discover_runtime_config()


@router.post("/discover-review-decisions")
async def create_discover_review_decision(
    payload: DiscoverReviewDecisionIn,
    request: Request, secret: str = Query(None),
    db: AsyncSession = Depends(get_db_rw),
):
    _check_admin_secret(secret, request=request)
    valid = {"accepted_promote", "accepted_downrank", "ignored", "needs_design_fix", "needs_data_fix"}
    if payload.decision not in valid:
        raise HTTPException(status_code=400, detail=f"decision must be one of: {sorted(valid)}")

    clauses = [
        DiscoverReviewDecision.item_type == payload.item_type,
        DiscoverReviewDecision.item_id == payload.item_id,
    ]
    if payload.surface is None:
        clauses.append(DiscoverReviewDecision.surface.is_(None))
    else:
        clauses.append(DiscoverReviewDecision.surface == payload.surface)
    if payload.auth_segment is None:
        clauses.append(DiscoverReviewDecision.auth_segment.is_(None))
    else:
        clauses.append(DiscoverReviewDecision.auth_segment == payload.auth_segment)

    existing_result = await db.execute(
        select(DiscoverReviewDecision)
        .where(and_(*clauses))
        .order_by(DiscoverReviewDecision.created_at.desc())
        .limit(1)
    )
    row = existing_result.scalars().first()
    if row:
        for key, value in payload.model_dump().items():
            setattr(row, key, value)
        row.created_at = datetime.now(timezone.utc)
    else:
        row = DiscoverReviewDecision(**payload.model_dump())
        db.add(row)
    await db.commit()
    await db.refresh(row)
    return {"status": "ok", "id": row.id}


@router.get("/discover-review-decisions")
async def list_discover_review_decisions(
    request: Request, secret: str = Query(None),
    limit: int = Query(50, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
):
    _check_admin_secret(secret, request=request)
    result = await db.execute(
        select(DiscoverReviewDecision)
        .order_by(DiscoverReviewDecision.created_at.desc())
        .limit(limit)
    )
    rows = []
    seen_keys = set()
    for row in result.scalars().all():
        key = (row.item_type, row.item_id, row.surface, row.auth_segment)
        if key in seen_keys:
            continue
        seen_keys.add(key)
        rows.append(row)
    return {
        "decisions": [
            {
                "id": row.id,
                "item_type": row.item_type,
                "item_id": row.item_id,
                "item_name": row.item_name,
                "category": row.category,
                "surface": row.surface,
                "auth_segment": row.auth_segment,
                "family_key": row.family_key,
                "archetype": row.archetype,
                "decision": row.decision,
                "admin_notes": row.admin_notes,
                "created_at": row.created_at.isoformat() if row.created_at else None,
            }
            for row in rows
        ]
    }


@router.get("/discover-ground-truth-diagnostics/runs")
async def list_discover_ground_truth_diagnostic_runs(
    request: Request, secret: str = Query(None),
    limit: int = Query(20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
):
    """List recent persisted Discover ground-truth diagnostic snapshot runs."""
    _check_admin_secret(secret, request=request)

    result = await db.execute(
        text(
            """
            WITH recent_runs AS (
                SELECT run_id, MAX(captured_at) AS captured_at
                FROM discover_ground_truth_diagnostics
                GROUP BY run_id
                ORDER BY MAX(captured_at) DESC
                LIMIT :limit
            )
            SELECT
                d.run_id,
                r.captured_at,
                d.source_group,
                d.status,
                d.triage_bucket,
                COUNT(*) AS count
            FROM discover_ground_truth_diagnostics d
            JOIN recent_runs r ON r.run_id = d.run_id
            GROUP BY
                d.run_id,
                r.captured_at,
                d.source_group,
                d.status,
                d.triage_bucket
            ORDER BY r.captured_at DESC, d.source_group, d.status, d.triage_bucket
            """
        ),
        {"limit": limit},
    )

    runs: dict[str, dict] = {}
    for row in result.mappings().all():
        run = runs.setdefault(
            row["run_id"],
            {
                "run_id": row["run_id"],
                "captured_at": row["captured_at"].isoformat()
                if row["captured_at"]
                else None,
                "total": 0,
                "by_source_group": {},
                "by_triage_bucket": {},
            },
        )
        count = int(row["count"] or 0)
        run["total"] += count

        source_group = row["source_group"] or "unknown"
        status = row["status"] or "unknown"
        source_counts = run["by_source_group"].setdefault(
            source_group,
            {"total": 0, "hit": 0, "miss": 0},
        )
        source_counts["total"] += count
        source_counts[status] = source_counts.get(status, 0) + count

        triage_bucket = row["triage_bucket"]
        if triage_bucket:
            run["by_triage_bucket"][triage_bucket] = (
                run["by_triage_bucket"].get(triage_bucket, 0) + count
            )

    return {"runs": list(runs.values())}


@router.get("/discover-ground-truth-diagnostics/trends")
async def list_discover_ground_truth_diagnostic_trends(
    request: Request, secret: str = Query(None),
    limit: int = Query(8, ge=2, le=30),
    db: AsyncSession = Depends(get_db),
):
    """Summarize recent Discover ground-truth diagnostic runs with run-over-run deltas."""
    _check_admin_secret(secret, request=request)

    result = await db.execute(
        text(
            """
            WITH recent_runs AS (
                SELECT run_id, MAX(captured_at) AS captured_at
                FROM discover_ground_truth_diagnostics
                GROUP BY run_id
                ORDER BY MAX(captured_at) DESC
                LIMIT :limit
            )
            SELECT
                d.run_id,
                r.captured_at,
                d.source_group,
                d.status,
                d.triage_bucket,
                COUNT(*) AS count
            FROM discover_ground_truth_diagnostics d
            JOIN recent_runs r ON r.run_id = d.run_id
            GROUP BY
                d.run_id,
                r.captured_at,
                d.source_group,
                d.status,
                d.triage_bucket
            ORDER BY r.captured_at DESC, d.source_group, d.status, d.triage_bucket
            """
        ),
        {"limit": limit},
    )

    runs: dict[str, dict] = {}
    for row in result.mappings().all():
        run = runs.setdefault(
            row["run_id"],
            {
                "run_id": row["run_id"],
                "captured_at": row["captured_at"].isoformat()
                if row["captured_at"]
                else None,
                "total": 0,
                "by_source_group": {},
                "by_triage_bucket": {},
                "top_triage_bucket": None,
                "combined_misses": 0,
                "email_hits": 0,
                "email_misses": 0,
                "external_curator_hits": 0,
                "external_curator_misses": 0,
                "deltas": {},
            },
        )
        count = int(row["count"] or 0)
        run["total"] += count

        source_group = row["source_group"] or "unknown"
        status = row["status"] or "unknown"
        source_counts = run["by_source_group"].setdefault(
            source_group,
            {"total": 0, "hit": 0, "miss": 0},
        )
        source_counts["total"] += count
        source_counts[status] = source_counts.get(status, 0) + count

        if source_group == "email" and status == "hit":
            run["email_hits"] += count
        elif source_group == "email" and status == "miss":
            run["email_misses"] += count
        elif source_group == "external_curator" and status == "hit":
            run["external_curator_hits"] += count
        elif source_group == "external_curator" and status == "miss":
            run["external_curator_misses"] += count
        if status == "miss":
            run["combined_misses"] += count

        triage_bucket = row["triage_bucket"]
        if triage_bucket:
            run["by_triage_bucket"][triage_bucket] = (
                run["by_triage_bucket"].get(triage_bucket, 0) + count
            )

    ordered_runs = list(runs.values())
    for index, run in enumerate(ordered_runs):
        bucket_counts = run["by_triage_bucket"]
        if bucket_counts:
            bucket, count = max(bucket_counts.items(), key=lambda item: item[1])
            run["top_triage_bucket"] = {"bucket": bucket, "count": count}

        previous = ordered_runs[index + 1] if index + 1 < len(ordered_runs) else None
        if previous:
            run["deltas"] = {
                "combined_misses": run["combined_misses"]
                - previous["combined_misses"],
                "email_hits": run["email_hits"] - previous["email_hits"],
                "email_misses": run["email_misses"] - previous["email_misses"],
                "external_curator_hits": run["external_curator_hits"]
                - previous["external_curator_hits"],
                "external_curator_misses": run["external_curator_misses"]
                - previous["external_curator_misses"],
            }

    return {"runs": ordered_runs}


@router.post("/discover-ground-truth-diagnostics/snapshot")
async def trigger_discover_ground_truth_diagnostic_snapshot(
    request: Request, secret: str = Query(None),
    limit: int = Query(50, ge=1, le=200),
):
    """Queue a Discover ground-truth diagnostic snapshot."""
    _check_admin_secret(secret, request=request)

    from app.tasks import celery_app

    task = _safe_send_task(
        "app.tasks.snapshot_discover_ground_truth_diagnostics",
        kwargs={"limit": limit},
    )
    return {
        "queued": True,
        "task_id": task.id,
        "limit": limit,
    }


@router.get("/discover-external-curator-ground-truth/status")
async def get_discover_external_curator_ground_truth_status(
    request: Request, secret: str = Query(None),
    item_limit: int = Query(20, ge=0, le=100),
    db: AsyncSession = Depends(get_db),
):
    """Inspect persisted reviewed external-curator/social ground truth."""
    _check_admin_secret(secret, request=request)

    report = await load_persisted_external_curator_ground_truth_report(db)
    status_result = await db.execute(
        select(
            ExternalCuratorGroundTruthItem.review_status,
            func.count(ExternalCuratorGroundTruthItem.id),
        ).group_by(ExternalCuratorGroundTruthItem.review_status)
    )
    status_counts = {
        row[0] or "unknown": int(row[1] or 0)
        for row in status_result.all()
    }

    # UX-P028: the corpus feeds a LIVE Discover recall+rank lane, so "how many
    # rows" is only half the answer — an operator also has to be able to see that
    # the lane is running on a fossil. Report the same freshness verdict the feed
    # enforces, from the same policy module, so the two can never disagree.
    recall_result = await db.execute(
        select(
            func.count(ExternalCuratorGroundTruthItem.id),
            func.max(ExternalCuratorGroundTruthItem.imported_at),
        ).where(
            ExternalCuratorGroundTruthItem.review_status.in_(
                ("accepted", "approved", "reviewed")
            )
        )
    )
    recall_row_count, recall_latest_import = recall_result.one()
    recall_corpus = classify_external_curator_corpus(
        recall_latest_import,
        datetime.now(timezone.utc),
        row_count=int(recall_row_count or 0),
    )

    return {
        "metadata": report["metadata"],
        "status_counts": status_counts,
        "recall_corpus": {
            "recall_eligible_rows": int(recall_row_count or 0),
            **recall_corpus,
        },
        "items": report["items"][:item_limit],
    }


@router.get("/discover-ground-truth-health")
async def get_discover_ground_truth_health(
    request: Request, secret: str = Query(None),
    min_load_rate: float = Query(0.25, ge=0, le=1),
    db: AsyncSession = Depends(get_db),
):
    """Inspect freshness and parse coverage for Discover ground-truth inputs."""
    _check_admin_secret(secret, request=request)

    email_report = load_polymarket_email_ground_truth_report_from_env()
    file_curator_report = load_external_curator_ground_truth_report_from_env()
    persisted_curator_report = await load_persisted_external_curator_ground_truth_report(db)
    curator_report = merge_external_curator_ground_truth_reports(
        [file_curator_report, persisted_curator_report]
    )

    return summarize_ground_truth_health(
        [
            assess_ground_truth_report_health(
                email_report,
                label="polymarket_email",
                min_load_rate=min_load_rate,
            ),
            assess_ground_truth_report_health(
                curator_report,
                label="external_curator",
                min_load_rate=min_load_rate,
            ),
        ]
    )


@router.post("/discover-external-curator-ground-truth/import")
async def trigger_discover_external_curator_ground_truth_import(
    request: Request, secret: str = Query(None),
):
    """Queue import of configured reviewed external-curator/social ground truth."""
    _check_admin_secret(secret, request=request)

    from app.tasks import celery_app

    task = _safe_send_task("app.tasks.import_external_curator_ground_truth")
    return {
        "queued": True,
        "task_id": task.id,
    }


@router.post("/discover-external-curator-ground-truth/import-rows")
async def import_discover_external_curator_ground_truth_rows(
    payload: ExternalCuratorGroundTruthImportRequest,
    request: Request, secret: str = Query(None),
    db: AsyncSession = Depends(get_db_rw),
):
    """Import reviewed external-curator/social rows from an admin-uploaded payload."""
    _check_admin_secret(secret, request=request)
    if not payload.rows:
        return {
            "status": "ok",
            "input_rows": 0,
            "inserted": 0,
            "updated": 0,
            "skipped": 0,
        }

    result = await import_external_curator_ground_truth_rows(db, payload.rows)
    return {
        "status": "ok",
        **result,
    }


@router.get("/discover-ground-truth-diagnostics/runs/{run_id}/rows")
async def list_discover_ground_truth_diagnostic_rows(
    run_id: str,
    request: Request, secret: str = Query(None),
    source_group: Optional[str] = Query(None, max_length=40),
    status: Optional[str] = Query(None, max_length=20),
    triage_bucket: Optional[str] = Query(None, max_length=80),
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_db),
):
    """List persisted Discover ground-truth diagnostic rows for a snapshot run."""
    _check_admin_secret(secret, request=request)

    clauses = [DiscoverGroundTruthDiagnostic.run_id == run_id]
    if source_group:
        clauses.append(DiscoverGroundTruthDiagnostic.source_group == source_group)
    if status:
        clauses.append(DiscoverGroundTruthDiagnostic.status == status)
    if triage_bucket:
        clauses.append(DiscoverGroundTruthDiagnostic.triage_bucket == triage_bucket)

    total_result = await db.execute(
        select(func.count(DiscoverGroundTruthDiagnostic.id)).where(and_(*clauses))
    )
    total = int(total_result.scalar() or 0)
    result = await db.execute(
        select(DiscoverGroundTruthDiagnostic)
        .where(and_(*clauses))
        .order_by(
            DiscoverGroundTruthDiagnostic.status.desc(),
            DiscoverGroundTruthDiagnostic.triage_bucket.asc().nullslast(),
            DiscoverGroundTruthDiagnostic.rank.asc().nullslast(),
            DiscoverGroundTruthDiagnostic.id.asc(),
        )
        .limit(limit)
        .offset(offset)
    )
    rows = result.scalars().all()

    return {
        "run_id": run_id,
        "total": total,
        "limit": limit,
        "offset": offset,
        "rows": [
            {
                "id": row.id,
                "captured_at": row.captured_at.isoformat()
                if row.captured_at
                else None,
                "source_group": row.source_group,
                "source": row.source,
                "status": row.status,
                "item_name": row.item_name,
                "feed_name": row.feed_name,
                "category": row.category,
                "probability": row.probability,
                "source_url": row.source_url,
                "published_at": row.published_at,
                "rank": row.rank,
                "score": row.score,
                "quality_class": row.quality_class,
                "archetype": row.archetype,
                "family_key": row.family_key,
                "story_key": row.story_key,
                "triage_bucket": row.triage_bucket,
                "recommended_action": row.recommended_action,
                "matched_market_id": row.matched_market_id,
                "trace_status": row.trace_status,
                "trace_summary": row.trace_summary,
                "db_match_count": row.db_match_count,
                "raw": row.raw,
            }
            for row in rows
        ],
    }


@router.get("/discover-engagement")
async def discover_engagement_summary(
    request: Request,
    secret: str = Query(None, description="Admin secret for authorization"),
    days: int = Query(7, ge=1, le=30),
    db: AsyncSession = Depends(get_db),
):
    """Summarize first-party Discover engagement by surface/category/type."""
    _check_admin_secret(secret, request=request)

    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    result = await db.execute(
        select(
            DiscoverInteraction.surface,
            DiscoverInteraction.category,
            DiscoverInteraction.item_type,
            DiscoverInteraction.action,
            func.count(DiscoverInteraction.id).label("count"),
        )
        .where(DiscoverInteraction.created_at >= cutoff)
        .group_by(
            DiscoverInteraction.surface,
            DiscoverInteraction.category,
            DiscoverInteraction.item_type,
            DiscoverInteraction.action,
        )
    )

    groups: dict[tuple[str, str, str], dict] = {}
    for surface, category, item_type, action, count in result.all():
        key = (surface or "unknown", category or "other", item_type or "unknown")
        bucket = groups.setdefault(
            key,
            {
                "surface": key[0],
                "category": key[1],
                "item_type": key[2],
                "impressions": 0,
                "opens": 0,
                "dismisses": 0,
                "shares": 0,
                "likes": 0,
                "group_expands": 0,
                "context_expands": 0,
                "context_collapses": 0,
                "challenge_starts": 0,
                "challenge_completes": 0,
                "actions": 0,
            },
        )
        n = int(count or 0)
        if action == "impression":
            bucket["impressions"] += n
        elif action in ("detail_click", "open"):
            bucket["opens"] += n
            bucket["actions"] += n
        elif action == "dismiss":
            bucket["dismisses"] += n
            bucket["actions"] += n
        elif action == "share":
            bucket["shares"] += n
            bucket["actions"] += n
        elif action in ("like", "unlike"):
            bucket["likes"] += n
            bucket["actions"] += n
        elif action == "group_expand":
            bucket["group_expands"] += n
            bucket["actions"] += n
        elif action == "context_expand":
            bucket["context_expands"] += n
            bucket["actions"] += n
        elif action == "context_collapse":
            bucket["context_collapses"] += n
            bucket["actions"] += n
        elif action == "challenge_start":
            bucket["challenge_starts"] += n
            bucket["actions"] += n
        elif action == "challenge_complete":
            bucket["challenge_completes"] += n
            bucket["actions"] += n
        elif action == "like_undo":
            continue
        else:
            bucket["actions"] += n

    rows = []
    totals = {
        "impressions": 0,
        "opens": 0,
        "dismisses": 0,
        "shares": 0,
        "likes": 0,
        "group_expands": 0,
        "context_expands": 0,
        "context_collapses": 0,
        "challenge_starts": 0,
        "challenge_completes": 0,
        "actions": 0,
    }
    for bucket in groups.values():
        impressions = bucket["impressions"]
        for key in totals:
            totals[key] += bucket[key]
        rows.append(
            {
                **bucket,
                "open_rate": round(bucket["opens"] / impressions, 4) if impressions else 0,
                "dismiss_rate": round(bucket["dismisses"] / impressions, 4) if impressions else 0,
                "share_rate": round(bucket["shares"] / impressions, 4) if impressions else 0,
                "context_expand_rate": round(bucket["context_expands"] / impressions, 4)
                if impressions
                else 0,
                "challenge_completion_rate": round(bucket["challenge_completes"] / bucket["challenge_starts"], 4)
                if bucket["challenge_starts"]
                else 0,
            }
        )

    score_result = await db.execute(
        select(
            DiscoverInteraction.score,
            DiscoverInteraction.action,
            func.count(DiscoverInteraction.id).label("count"),
        )
        .where(DiscoverInteraction.created_at >= cutoff)
        .group_by(DiscoverInteraction.score, DiscoverInteraction.action)
    )
    score_buckets: dict[str, dict] = {}
    for score, action, count in score_result.all():
        label = _score_bucket_label(score)
        bucket = score_buckets.setdefault(
            label,
            {
                "bucket": label,
                "impressions": 0,
                "opens": 0,
                "dismisses": 0,
                "shares": 0,
                "context_expands": 0,
                "actions": 0,
            },
        )
        n = int(count or 0)
        if action == "impression":
            bucket["impressions"] += n
        elif action in ("detail_click", "open"):
            bucket["opens"] += n
            bucket["actions"] += n
        elif action == "dismiss":
            bucket["dismisses"] += n
            bucket["actions"] += n
        elif action == "share":
            bucket["shares"] += n
            bucket["actions"] += n
        elif action == "context_expand":
            bucket["context_expands"] += n
            bucket["actions"] += n
        elif action == "like_undo":
            continue
        else:
            bucket["actions"] += n

    score_bucket_rows = []
    for bucket in score_buckets.values():
        impressions = bucket["impressions"]
        score_bucket_rows.append(
            {
                **bucket,
                "open_rate": round(bucket["opens"] / impressions, 4) if impressions else 0,
                "dismiss_rate": round(bucket["dismisses"] / impressions, 4) if impressions else 0,
                "share_rate": round(bucket["shares"] / impressions, 4) if impressions else 0,
                "context_expand_rate": round(bucket["context_expands"] / impressions, 4)
                if impressions
                else 0,
                "engagement_score": round(
                    (
                        bucket["opens"]
                        + bucket["shares"]
                        + bucket["context_expands"]
                        - bucket["dismisses"]
                    )
                    / impressions,
                    4,
                )
                if impressions
                else 0,
            }
        )
    score_bucket_rows.sort(key=lambda row: _score_bucket_sort_key(row["bucket"]), reverse=True)

    opportunities = []
    for row in rows:
        impressions = row["impressions"]
        if impressions < 10:
            continue
        label = f"{row['surface']} / {row['category']} / {row['item_type']}"
        if row["open_rate"] >= 0.18 or row["share_rate"] >= 0.04:
            opportunities.append(
                {
                    "kind": "promote",
                    "priority": round((row["open_rate"] * 100) + (row["share_rate"] * 250), 2),
                    "label": label,
                    "surface": row["surface"],
                    "category": row["category"],
                    "item_type": row["item_type"],
                    "metric": "open_share_rate",
                    "value": round(row["open_rate"] + row["share_rate"], 4),
                    "impressions": impressions,
                    "recommendation": "Consider a small ranking lift or stronger first-page representation.",
                }
            )
        if row["context_expand_rate"] >= 0.08:
            opportunities.append(
                {
                    "kind": "promote",
                    "priority": round(row["context_expand_rate"] * 120, 2),
                    "label": label,
                    "surface": row["surface"],
                    "category": row["category"],
                    "item_type": row["item_type"],
                    "metric": "context_expand_rate",
                    "value": row["context_expand_rate"],
                    "impressions": impressions,
                    "recommendation": "Users are asking for more context here; consider stronger snippet wording or ranking lift.",
                }
            )
        if row["dismiss_rate"] >= 0.12:
            opportunities.append(
                {
                    "kind": "investigate",
                    "priority": round(row["dismiss_rate"] * 100, 2),
                    "label": label,
                    "surface": row["surface"],
                    "category": row["category"],
                    "item_type": row["item_type"],
                    "metric": "dismiss_rate",
                    "value": row["dismiss_rate"],
                    "impressions": impressions,
                    "recommendation": "Review card wording, repetition, or category weighting before boosting similar items.",
                }
            )
        if impressions >= 50 and row["open_rate"] <= 0.02 and row["share_rate"] == 0:
            opportunities.append(
                {
                    "kind": "downrank",
                    "priority": round((0.02 - row["open_rate"]) * 100 + impressions / 100, 2),
                    "label": label,
                    "surface": row["surface"],
                    "category": row["category"],
                    "item_type": row["item_type"],
                    "metric": "low_open_rate",
                    "value": row["open_rate"],
                    "impressions": impressions,
                    "recommendation": "Candidate for a bounded score cap or improved explanation/media treatment.",
                }
            )

    from app.utils.feed_market_quality import classify_market_quality, editorial_archetype

    signed_in_expr = DiscoverInteraction.user_id.isnot(None).label("signed_in")
    review_result = await db.execute(
        select(
            DiscoverInteraction.item_type,
            DiscoverInteraction.item_id,
            func.max(DiscoverInteraction.item_name).label("item_name"),
            func.max(DiscoverInteraction.category).label("category"),
            DiscoverInteraction.surface,
            signed_in_expr,
            DiscoverInteraction.action,
            func.count(DiscoverInteraction.id).label("count"),
            func.avg(DiscoverInteraction.rank).label("avg_rank"),
            func.avg(DiscoverInteraction.score).label("avg_score"),
        )
        .where(DiscoverInteraction.created_at >= cutoff)
        .group_by(
            DiscoverInteraction.item_type,
            DiscoverInteraction.item_id,
            DiscoverInteraction.surface,
            signed_in_expr,
            DiscoverInteraction.action,
        )
    )

    review_buckets: dict[tuple[str, str, str, str], dict] = {}
    for (
        item_type,
        item_id,
        item_name,
        category,
        surface,
        signed_in,
        action,
        count,
        avg_rank,
        avg_score,
    ) in review_result.all():
        key = (
            item_type or "unknown",
            str(item_id),
            surface or "unknown",
            "signed_in" if signed_in else "anonymous",
        )
        bucket = review_buckets.setdefault(
            key,
            {
                "item_type": key[0],
                "item_id": key[1],
                "item_name": item_name,
                "category": category or "other",
                "surface": key[2],
                "auth_segment": key[3],
                "impressions": 0,
                "opens": 0,
                "dismisses": 0,
                "shares": 0,
                "likes": 0,
                "group_expands": 0,
                "context_expands": 0,
                "avg_rank": None,
                "avg_score": None,
            },
        )
        if item_name:
            bucket["item_name"] = item_name
        if category:
            bucket["category"] = category
        n = int(count or 0)
        if action == "impression":
            bucket["impressions"] += n
            if avg_rank is not None:
                bucket["avg_rank"] = round(float(avg_rank), 1)
            if avg_score is not None:
                bucket["avg_score"] = round(float(avg_score), 1)
        elif action in ("detail_click", "open"):
            bucket["opens"] += n
        elif action == "dismiss":
            bucket["dismisses"] += n
        elif action == "share":
            bucket["shares"] += n
        elif action in ("like", "unlike"):
            bucket["likes"] += n
        elif action == "group_expand":
            bucket["group_expands"] += n
        elif action == "context_expand":
            bucket["context_expands"] += n

    review_decisions_result = await db.execute(
        select(DiscoverReviewDecision)
        .order_by(DiscoverReviewDecision.created_at.desc())
        .limit(500)
    )
    all_review_decisions = []
    seen_review_decision_keys = set()
    for row in review_decisions_result.scalars().all():
        key = (row.item_type, row.item_id, row.surface, row.auth_segment)
        if key in seen_review_decision_keys:
            continue
        seen_review_decision_keys.add(key)
        all_review_decisions.append(row)
    reviewed_keys = {
        (
            row.item_type,
            row.item_id,
            row.surface or "unknown",
            row.auth_segment or "anonymous",
        )
        for row in all_review_decisions
    }

    review_queue = []
    for bucket in review_buckets.values():
        if (
            bucket["item_type"],
            bucket["item_id"],
            bucket["surface"],
            bucket["auth_segment"],
        ) in reviewed_keys:
            continue
        impressions = bucket["impressions"]
        if impressions < 5:
            continue
        open_rate = bucket["opens"] / impressions if impressions else 0
        dismiss_rate = bucket["dismisses"] / impressions if impressions else 0
        share_rate = bucket["shares"] / impressions if impressions else 0
        context_expand_rate = bucket["context_expands"] / impressions if impressions else 0
        avg_rank = bucket["avg_rank"] if bucket["avg_rank"] is not None else 999
        item_name = bucket["item_name"] or ""
        category = bucket["category"] or "other"
        if bucket["item_type"] == "futures":
            quality = classify_market_quality(item_name, category)
            archetype = editorial_archetype(item_name, category)
            family_key = quality.story_key or quality.family_key
        elif bucket["item_type"] == "event":
            archetype = "sports_story"
            family_key = f"event:{category}"
        else:
            archetype = "other"
            family_key = f"{bucket['item_type']}:{category}"

        kind = None
        recommendation = None
        priority = 0.0
        if dismiss_rate >= 0.18 and avg_rank <= 30 and open_rate <= 0.08 and share_rate <= 0.01:
            kind = "downrank"
            priority = (dismiss_rate * 100) + max(0, 30 - avg_rank)
            recommendation = "High dismiss rate for a high-ranked card. Review for score cap, family cap, stale odds, or weak explanation."
        elif open_rate >= 0.20 or share_rate >= 0.03 or context_expand_rate >= 0.10:
            kind = "promote"
            priority = (open_rate * 80) + (share_rate * 250) + (context_expand_rate * 80) + max(0, 30 - avg_rank) / 4
            recommendation = "Users are opening, sharing, or expanding this card. Review for a bounded lift or stronger family representation."
        elif dismiss_rate >= 0.12 and context_expand_rate >= 0.08:
            kind = "investigate"
            priority = (dismiss_rate * 80) + (context_expand_rate * 60)
            recommendation = "Mixed signal: people want more context but also dismiss it. Review wording and snippet length."
        if not kind:
            continue

        review_queue.append(
            {
                **bucket,
                "kind": kind,
                "priority": round(priority, 2),
                "family_key": family_key,
                "archetype": archetype,
                "open_rate": round(open_rate, 4),
                "dismiss_rate": round(dismiss_rate, 4),
                "share_rate": round(share_rate, 4),
                "context_expand_rate": round(context_expand_rate, 4),
                "recommendation": recommendation,
            }
        )

    runtime_config = await _load_discover_runtime_config()

    repeat_result = await db.execute(
        select(
            DiscoverInteraction.session_id,
            DiscoverInteraction.item_type,
            DiscoverInteraction.item_id,
            func.max(DiscoverInteraction.item_name).label("item_name"),
            func.max(DiscoverInteraction.category).label("category"),
            func.max(DiscoverInteraction.surface).label("surface"),
            func.count(DiscoverInteraction.id).label("impressions"),
        )
        .where(
            DiscoverInteraction.created_at >= cutoff,
            DiscoverInteraction.action == "impression",
            DiscoverInteraction.session_id.isnot(None),
        )
        .group_by(
            DiscoverInteraction.session_id,
            DiscoverInteraction.item_type,
            DiscoverInteraction.item_id,
        )
        .having(func.count(DiscoverInteraction.id) > 1)
    )
    repeat_rows = repeat_result.all()
    repeat_extra = sum(max(0, int(row.impressions or 0) - 1) for row in repeat_rows)
    repeat_sessions = {row.session_id for row in repeat_rows if row.session_id}
    repeat_top = sorted(
        [
            {
                "session_id": row.session_id,
                "item_type": row.item_type,
                "item_id": row.item_id,
                "item_name": row.item_name,
                "category": row.category,
                "surface": row.surface,
                "impressions": int(row.impressions or 0),
                "extra_impressions": max(0, int(row.impressions or 0) - 1),
            }
            for row in repeat_rows
        ],
        key=lambda row: row["extra_impressions"],
        reverse=True,
    )[:20]

    impression_items_result = await db.execute(
        select(
            DiscoverInteraction.item_type,
            DiscoverInteraction.item_id,
            func.max(DiscoverInteraction.item_name).label("item_name"),
            func.max(DiscoverInteraction.category).label("category"),
            func.max(DiscoverInteraction.surface).label("surface"),
            func.count(DiscoverInteraction.id).label("impressions"),
        )
        .where(
            DiscoverInteraction.created_at >= cutoff,
            DiscoverInteraction.action == "impression",
            DiscoverInteraction.item_type.in_(("event", "futures")),
        )
        .group_by(DiscoverInteraction.item_type, DiscoverInteraction.item_id)
    )
    impression_items = impression_items_result.all()
    futures_ids = []
    event_ids = []
    for row in impression_items:
        try:
            item_id_int = int(row.item_id)
        except (TypeError, ValueError):
            continue
        if row.item_type == "futures":
            futures_ids.append(item_id_int)
        elif row.item_type == "event":
            event_ids.append(item_id_int)

    futures_by_id = {}
    if futures_ids:
        futures_result = await db.execute(
            select(
                FuturesMarket.id,
                FuturesMarket.status,
                FuturesMarket.updated_at,
                FuturesMarket.resolution_date,
            ).where(FuturesMarket.id.in_(futures_ids))
        )
        futures_by_id = {row.id: row for row in futures_result.all()}

    events_by_id = {}
    if event_ids:
        events_result = await db.execute(
            select(Event.id, Event.status, Event.commence_time).where(Event.id.in_(event_ids))
        )
        events_by_id = {row.id: row for row in events_result.all()}

    now = datetime.now(timezone.utc)
    stale_impressions = 0
    stale_items = []
    for row in impression_items:
        try:
            item_id_int = int(row.item_id)
        except (TypeError, ValueError):
            continue
        impressions = int(row.impressions or 0)
        stale_reason = None
        if row.item_type == "futures":
            market = futures_by_id.get(item_id_int)
            if market:
                updated_at = market.updated_at
                if updated_at and updated_at.tzinfo is None:
                    updated_at = updated_at.replace(tzinfo=timezone.utc)
                resolution_date = market.resolution_date
                if resolution_date and resolution_date.tzinfo is None:
                    resolution_date = resolution_date.replace(tzinfo=timezone.utc)
                if market.status in ("closed", "resolved"):
                    stale_reason = "closed"
                elif resolution_date and resolution_date < now:
                    stale_reason = "past_resolution"
                elif updated_at and (now - updated_at).total_seconds() / 86400 > runtime_config["stale_no_movement_days"]:
                    stale_reason = "stale_updated_at"
        elif row.item_type == "event":
            event = events_by_id.get(item_id_int)
            if event and event.status in ("completed", "closed"):
                commence_time = event.commence_time
                if commence_time and commence_time.tzinfo is None:
                    commence_time = commence_time.replace(tzinfo=timezone.utc)
                if commence_time and (now - commence_time).total_seconds() > 8 * 3600:
                    stale_reason = "completed_old"
        if stale_reason:
            root_cause = stale_root_cause_for_reason(stale_reason)
            stale_impressions += impressions
            stale_items.append(
                {
                    "item_type": row.item_type,
                    "item_id": row.item_id,
                    "item_name": row.item_name,
                    "category": row.category,
                    "surface": row.surface,
                    "impressions": impressions,
                    "reason": stale_reason,
                    "root_cause": root_cause,
                    "root_cause_label": root_cause["label"] if root_cause else None,
                }
            )
    stale_items.sort(key=lambda row: row["impressions"], reverse=True)

    recent_decisions = [
        row
        for row in all_review_decisions
        if row.created_at and row.created_at.replace(tzinfo=row.created_at.tzinfo or timezone.utc) >= cutoff
    ][:20]

    top_items_result = await db.execute(
        select(
            DiscoverInteraction.item_type,
            DiscoverInteraction.item_id,
            func.max(DiscoverInteraction.item_name).label("item_name"),
            func.max(DiscoverInteraction.category).label("category"),
            func.max(DiscoverInteraction.surface).label("surface"),
            func.count(DiscoverInteraction.id).label("actions"),
        )
        .where(
            DiscoverInteraction.created_at >= cutoff,
            DiscoverInteraction.action.notin_(("impression", "like_undo")),
        )
        .group_by(DiscoverInteraction.item_type, DiscoverInteraction.item_id)
        .order_by(func.count(DiscoverInteraction.id).desc())
        .limit(20)
    )

    return {
        "days": days,
        "totals": {
            **totals,
            "open_rate": round(totals["opens"] / totals["impressions"], 4) if totals["impressions"] else 0,
            "dismiss_rate": round(totals["dismisses"] / totals["impressions"], 4) if totals["impressions"] else 0,
            "share_rate": round(totals["shares"] / totals["impressions"], 4) if totals["impressions"] else 0,
            "context_expand_rate": round(totals["context_expands"] / totals["impressions"], 4)
            if totals["impressions"]
            else 0,
            "challenge_completion_rate": round(totals["challenge_completes"] / totals["challenge_starts"], 4)
            if totals["challenge_starts"]
            else 0,
        },
        "groups": sorted(rows, key=lambda r: (r["surface"], -r["impressions"], r["category"]))[:100],
        "score_buckets": score_bucket_rows,
        "opportunities": sorted(opportunities, key=lambda r: r["priority"], reverse=True)[:20],
        "review_queue": sorted(review_queue, key=lambda r: r["priority"], reverse=True)[:50],
        "runtime_config": runtime_config,
        "launch_health": {
            "repeat_extra_impressions": repeat_extra,
            "repeat_rate": round(repeat_extra / totals["impressions"], 4) if totals["impressions"] else 0,
            "repeat_sessions": len(repeat_sessions),
            "stale_impressions": stale_impressions,
            "stale_rate": round(stale_impressions / totals["impressions"], 4) if totals["impressions"] else 0,
            "top_repeat_items": repeat_top,
            "top_stale_items": stale_items[:20],
        },
        "recent_review_decisions": [
            {
                "id": row.id,
                "item_type": row.item_type,
                "item_id": row.item_id,
                "item_name": row.item_name,
                "category": row.category,
                "surface": row.surface,
                "auth_segment": row.auth_segment,
                "family_key": row.family_key,
                "archetype": row.archetype,
                "decision": row.decision,
                "admin_notes": row.admin_notes,
                "created_at": row.created_at.isoformat() if row.created_at else None,
            }
            for row in recent_decisions
        ],
        "top_items": [
            {
                "item_type": item_type,
                "item_id": item_id,
                "item_name": item_name,
                "category": category,
                "surface": surface,
                "actions": int(actions or 0),
            }
            for item_type, item_id, item_name, category, surface, actions in top_items_result.all()
        ],
    }


@router.get("/discover-engagement/launch-health-trends")
async def discover_launch_health_trends(
    request: Request,
    secret: str = Query(None, description="Admin secret for authorization"),
    db: AsyncSession = Depends(get_db),
):
    """Return repeat/stale launch-health rates across short, medium, and long windows."""
    _check_admin_secret(secret, request=request)

    now = datetime.now(timezone.utc)
    runtime_config = await _load_discover_runtime_config()
    windows = [
        ("1h", timedelta(hours=1)),
        ("24h", timedelta(hours=24)),
        ("7d", timedelta(days=7)),
    ]
    rows = []
    for label, delta in windows:
        rows.append(
            await _compute_discover_launch_health_window(
                db,
                label=label,
                cutoff=now - delta,
                now=now,
                runtime_config=runtime_config,
            )
        )
    return {"windows": rows}


async def _compute_discover_launch_health_window(
    db: AsyncSession,
    *,
    label: str,
    cutoff: datetime,
    now: datetime,
    runtime_config: dict,
) -> dict:
    total_result = await db.execute(
        select(func.count(DiscoverInteraction.id)).where(
            DiscoverInteraction.created_at >= cutoff,
            DiscoverInteraction.action == "impression",
        )
    )
    impressions = int(total_result.scalar() or 0)

    repeat_result = await db.execute(
        select(
            DiscoverInteraction.session_id,
            DiscoverInteraction.item_type,
            DiscoverInteraction.item_id,
            func.count(DiscoverInteraction.id).label("impressions"),
        )
        .where(
            DiscoverInteraction.created_at >= cutoff,
            DiscoverInteraction.action == "impression",
            DiscoverInteraction.session_id.isnot(None),
        )
        .group_by(
            DiscoverInteraction.session_id,
            DiscoverInteraction.item_type,
            DiscoverInteraction.item_id,
        )
        .having(func.count(DiscoverInteraction.id) > 1)
    )
    repeat_rows = repeat_result.all()
    repeat_extra = sum(max(0, int(row.impressions or 0) - 1) for row in repeat_rows)
    repeat_sessions = {row.session_id for row in repeat_rows if row.session_id}

    impression_items_result = await db.execute(
        select(
            DiscoverInteraction.item_type,
            DiscoverInteraction.item_id,
            func.count(DiscoverInteraction.id).label("impressions"),
        )
        .where(
            DiscoverInteraction.created_at >= cutoff,
            DiscoverInteraction.action == "impression",
            DiscoverInteraction.item_type.in_(("event", "futures")),
        )
        .group_by(DiscoverInteraction.item_type, DiscoverInteraction.item_id)
    )
    impression_items = impression_items_result.all()

    futures_ids = []
    event_ids = []
    for row in impression_items:
        try:
            item_id_int = int(row.item_id)
        except (TypeError, ValueError):
            continue
        if row.item_type == "futures":
            futures_ids.append(item_id_int)
        elif row.item_type == "event":
            event_ids.append(item_id_int)

    futures_by_id = {}
    if futures_ids:
        futures_result = await db.execute(
            select(
                FuturesMarket.id,
                FuturesMarket.status,
                FuturesMarket.updated_at,
                FuturesMarket.resolution_date,
            ).where(FuturesMarket.id.in_(futures_ids))
        )
        futures_by_id = {row.id: row for row in futures_result.all()}

    events_by_id = {}
    if event_ids:
        events_result = await db.execute(
            select(Event.id, Event.status, Event.commence_time).where(Event.id.in_(event_ids))
        )
        events_by_id = {row.id: row for row in events_result.all()}

    stale_impressions = 0
    stale_root_causes: dict[str, int] = {}
    for row in impression_items:
        try:
            item_id_int = int(row.item_id)
        except (TypeError, ValueError):
            continue
        stale_reason = None
        if row.item_type == "futures":
            market = futures_by_id.get(item_id_int)
            if market:
                updated_at = market.updated_at
                if updated_at and updated_at.tzinfo is None:
                    updated_at = updated_at.replace(tzinfo=timezone.utc)
                resolution_date = market.resolution_date
                if resolution_date and resolution_date.tzinfo is None:
                    resolution_date = resolution_date.replace(tzinfo=timezone.utc)
                if market.status in ("closed", "resolved"):
                    stale_reason = "closed"
                elif resolution_date and resolution_date < now:
                    stale_reason = "past_resolution"
                elif updated_at and (now - updated_at).total_seconds() / 86400 > runtime_config["stale_no_movement_days"]:
                    stale_reason = "stale_updated_at"
        elif row.item_type == "event":
            event = events_by_id.get(item_id_int)
            if event and event.status in ("completed", "closed"):
                commence_time = event.commence_time
                if commence_time and commence_time.tzinfo is None:
                    commence_time = commence_time.replace(tzinfo=timezone.utc)
                if commence_time and (now - commence_time).total_seconds() > 8 * 3600:
                    stale_reason = "completed_old"
        if stale_reason:
            stale_count = int(row.impressions or 0)
            stale_impressions += stale_count
            root_cause = stale_root_cause_for_reason(stale_reason)
            code = root_cause["code"] if root_cause else stale_reason
            stale_root_causes[code] = stale_root_causes.get(code, 0) + stale_count

    return {
        "window": label,
        "impressions": impressions,
        "repeat_extra_impressions": repeat_extra,
        "repeat_rate": round(repeat_extra / impressions, 4) if impressions else 0,
        "repeat_sessions": len(repeat_sessions),
        "stale_impressions": stale_impressions,
        "stale_rate": round(stale_impressions / impressions, 4) if impressions else 0,
        "stale_root_causes": dict(
            sorted(stale_root_causes.items(), key=lambda item: item[1], reverse=True)
        ),
    }


def _score_bucket_label(score: int | None) -> str:
    if score is None:
        return "unknown"
    try:
        value = int(score)
    except (TypeError, ValueError):
        return "unknown"
    if value >= 100:
        return "100"
    floor = max(0, min(90, (value // 10) * 10))
    return f"{floor:02d}-{floor + 9:02d}"


def _score_bucket_sort_key(label: str) -> int:
    if label == "100":
        return 100
    if label == "unknown":
        return -1
    try:
        return int(label.split("-", 1)[0])
    except (TypeError, ValueError):
        return -1


@router.get("/bug-reports")
async def list_bug_reports(
    request: Request,
    secret: str = Query(None),
    status: str = Query(None),
    limit: int = Query(50),
    db: AsyncSession = Depends(get_db_rw),
):
    if not await _check_admin_auth(secret, request, db):
        raise HTTPException(status_code=403, detail="Unauthorized")

    query = select(BugReport).order_by(BugReport.created_at.desc()).limit(limit)
    if status:
        query = query.where(BugReport.status == status)

    result = await db.execute(query)
    reports = result.scalars().all()

    auto_category_updates: dict[str, list[int]] = {}
    for report in reports:
        if report.category:
            continue
        suggested_category = _suggest_bug_report_category(
            report.description,
            report.app_state,
        )
        if not suggested_category:
            continue
        report.category = suggested_category
        auto_category_updates.setdefault(suggested_category, []).append(report.id)

    if auto_category_updates:
        for category_name, report_ids in auto_category_updates.items():
            await db.execute(
                update(BugReport)
                .where(BugReport.id.in_(report_ids))
                .values(category=category_name)
            )
        await db.commit()

    return {
        "reports": [
            {
                "id": r.id,
                "user_id": r.user_id,
                "session_id": r.session_id,
                "description": r.description,
                "has_screenshot": r.screenshot_base64 is not None,
                "app_state": r.app_state,
                "status": r.status,
                "category": r.category,
                "admin_notes": r.admin_notes,
                "backlog_ref": r.backlog_ref,
                "resolution_summary": r.resolution_summary,
                "user_email": r.user_email,
                "notification_sent_at": r.notification_sent_at.isoformat() if r.notification_sent_at else None,
                "created_at": r.created_at.isoformat() if r.created_at else None,
            }
            for r in reports
        ],
        "count": len(reports),
    }


@router.get("/bug-reports/{report_id}/triage-context")
async def get_bug_report_triage_context(
    report_id: int,
    request: Request,
    secret: str = Query(None),
    db: AsyncSession = Depends(get_db),
):
    """Read-only non-PII triage context for automatic GitHub bug-report routing (#15399).

    Returns typed description, screenshot summary, and non-identifying screen/build context
    so automatic triage can pick the right lane even when the public GitHub issue withholds
    reporter text (Ruling 760: A). Never exposes user_email, user_id, session_id, or raw image.
    """
    if not await _check_admin_auth(secret, request, db):
        raise HTTPException(status_code=403, detail="Unauthorized")

    result = await db.execute(select(BugReport).where(BugReport.id == report_id).limit(1))
    report = result.scalar_one_or_none()
    if report is None:
        raise HTTPException(status_code=404, detail=f"Bug report {report_id} not found")

    from app.services.testflight_feedback import strip_emails_and_phones

    state = report.app_state if isinstance(report.app_state, dict) else {}
    raw_desc = report.description if isinstance(report.description, str) else None
    raw_summary = state.get("screenshot_summary")
    screen = (
        state.get("current_page")
        or state.get("current_tab")
        or state.get("page")
        or state.get("screen")
        or state.get("screen_name")
        or state.get("view")
        or state.get("tab")
    )
    return {
        "report_id": report.id,
        "category": report.category,
        "description": strip_emails_and_phones(raw_desc) if raw_desc else None,
        "screenshot_summary": (
            strip_emails_and_phones(raw_summary)
            if isinstance(raw_summary, str) and raw_summary.strip()
            else None
        ),
        "current_page": str(screen).strip() if screen is not None else None,
        "platform": state.get("platform"),
        "app_version": state.get("app_version"),
        "build_number": state.get("build_number") or state.get("build"),
        "source": state.get("source"),
        "testflight_kind": state.get("testflight_kind"),
        "diagnosis": state.get("diagnosis") or state.get("error"),
    }


@router.patch("/bug-reports/{report_id}")
async def update_bug_report(
    report_id: int,
    request: Request,
    secret: str = Query(None),
    status: str = Query(None),
    category: str = Query(None),
    admin_notes: str = Query(None),
    resolution_summary: str = Query(None),
    backlog_ref: str = Query(None),
    user_email: str = Query(None),
    db: AsyncSession = Depends(get_db_rw),
):
    if not await _check_admin_auth(secret, request, db):
        raise HTTPException(status_code=403, detail="Unauthorized")

    _VALID_STATUSES = {"new", "reviewed", "in_progress", "fixed", "wont_fix", "duplicate", "actioned", "dismissed"}
    values = {}
    if status:
        if status not in _VALID_STATUSES:
            raise HTTPException(400, f"Invalid status. Must be one of: {sorted(_VALID_STATUSES)}")
        values["status"] = status
    if category is not None:
        if category and category not in _VALID_BUG_CATEGORIES:
            raise HTTPException(400, f"Invalid category. Must be one of: {sorted(_VALID_BUG_CATEGORIES)}")
        values["category"] = category or None
    if admin_notes is not None:
        if len(admin_notes) > 5000:
            raise HTTPException(400, "Admin notes too long (max 5000 chars)")
        values["admin_notes"] = admin_notes
    if resolution_summary is not None:
        values["resolution_summary"] = resolution_summary
    if backlog_ref is not None:
        values["backlog_ref"] = backlog_ref
    if user_email is not None:
        values["user_email"] = user_email or None

    notification_state = None
    if values:
        if status in _BUG_FIXED_EMAIL_STATUSES or resolution_summary is not None:
            current_result = await db.execute(
                select(
                    BugReport.status,
                    BugReport.resolution_summary,
                    BugReport.notification_sent_at,
                ).where(BugReport.id == report_id)
            )
            notification_state = current_result.first()
            if notification_state is None:
                raise HTTPException(404, f"Bug report {report_id} not found")

        result = await db.execute(
            update(BugReport).where(BugReport.id == report_id).values(**values)
        )
        if result.rowcount == 0:
            raise HTTPException(404, f"Bug report {report_id} not found")
        await db.commit()

        if notification_state is not None:
            final_status = (
                status if status is not None else notification_state.status
            )
            final_resolution_summary = (
                resolution_summary
                if resolution_summary is not None
                else notification_state.resolution_summary
            )
            if _should_enqueue_bug_fixed_email(
                previous_status=notification_state.status,
                final_status=final_status,
                previous_resolution_summary=notification_state.resolution_summary,
                final_resolution_summary=final_resolution_summary,
                notification_sent_at=notification_state.notification_sent_at,
            ):
                _enqueue_bug_fixed_email(report_id)

    return {"status": "ok"}


@router.get("/bug-reports/{report_id}/screenshot")
async def get_bug_screenshot(
    report_id: int,
    request: Request,
    secret: str = Query(None),
    db: AsyncSession = Depends(get_db),
):
    if not await _check_admin_auth(secret, request, db):
        raise HTTPException(status_code=403, detail="Unauthorized")

    result = await db.execute(
        select(BugReport.screenshot_base64).where(BugReport.id == report_id)
    )
    b64 = result.scalar_one_or_none()
    if not b64:
        raise HTTPException(status_code=404, detail="No screenshot")

    import base64
    from fastapi.responses import Response
    try:
        image_data = base64.b64decode(b64)
    except Exception:
        raise HTTPException(400, "Invalid screenshot data")
    media_type = "image/png" if image_data[:4] == b"\x89PNG" else "image/jpeg"
    return Response(content=image_data, media_type=media_type)


@router.post("/daily-digest/test")
async def test_daily_digest(
    request: Request,
    secret: str = Query(None),
    email: str = Query(None),
    db: AsyncSession = Depends(get_db_rw),
):
    """Send a test daily digest email."""
    if not await _check_admin_auth(secret, request, db):
        raise HTTPException(status_code=403, detail="Unauthorized")

    if not email:
        raise HTTPException(400, "email query parameter required")

    from app.tasks.daily_digest import send_daily_digest
    success = await send_daily_digest(db, to_email=email)
    return {"status": "sent" if success else "no_content", "to": email}


@router.get("/engagement/review")
async def engagement_review(
    request: Request,
    secret: str = Query(None, description="Admin secret for authorization"),
):
    """Return the latest nightly engagement-calibrated ranking review.

    Reads a pre-aggregated JSON summary from Redis (written by the
    ``export-engagement-nightly`` Celery task).  The review highlights
    per-category engagement rates, score-bucket correlation, and
    under/over-ranked market opportunities.

    This is REPORTING only — it never auto-tunes production weights.
    """
    _check_admin_secret(secret, request=request)

    import json as _json

    try:
        from app.tasks.redis_state import get_redis_client

        r = get_redis_client()
        raw = r.get("engagement_review:latest")
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Redis unavailable: {exc}") from exc

    if not raw:
        return {
            "status": "no_data",
            "message": "No engagement review data yet. The nightly export task has not run.",
        }

    data = _json.loads(raw)
    return data
