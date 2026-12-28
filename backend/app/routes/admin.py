"""Admin API endpoints for maintenance tasks."""

import os
import sys
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import select, update, or_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from sqlalchemy import text, func, delete, and_

from app.models import Event, FuturesMarket, FuturesOutcome, FuturesOddsSnapshot, MatchingOverride
from app.models.models import User
from app.services import get_db, get_db_rw
from app.utils import health_reads, probability_to_american
from app.utils.daily_label_set import (
    LABEL_CATEGORY_LABELS,
    LABEL_CATEGORY_OPTIONS,
    normalize_allowed_categories,
    read_users_label_allowed_categories,
    write_user_label_allowed_categories,
)
from app.utils.sport_keys import KALSHI_GAME_TICKER_PREFIXES

from app.routes.admin_utils import _check_admin_secret, _check_admin_auth, _safe_send_task  # noqa: F401 — re-exported for backward compat
# Imported separately, and deliberately: appending to the line above puts it in
# the diff, and CodeQL then reports the long-standing unused `_check_admin_auth`
# (kept on purpose for the backward-compat re-export, which `noqa` explains to
# ruff but not to CodeQL) as a NEW note on this PR. A pre-existing intentional
# import should not become a finding because an unrelated name joined its line.
from app.routes.admin_utils import (
    ACCESS_LEVELS,
    account_access_level,
    account_admin_email,
    account_user_display_name,
    account_user_email,
    account_user_id,
    effective_access_level,
    normalize_access_level,
    require_owner_account,
)

import logging

_admin_logger = logging.getLogger(__name__)

router = APIRouter()


@router.get("/whoami")
async def admin_whoami(request: Request):
    """Answer "is this caller an admin, and how?" — #5952."""
    _check_admin_secret(None, request=request)
    email = account_admin_email(request)
    return {
        "authorized": True,
        "method": "account" if email else "token",
        "email": email,
    }


@router.get("/access-levels/me")
async def admin_access_levels_me(request: Request):
    """Answer "is this caller labeler+ / admin+ / owner, and at what level?" (#11996)."""
    _check_admin_secret(None, request=request, min_level="labeler")
    email = account_user_email(request)
    display_name = account_user_display_name(request)
    level = account_access_level(request)
    user_id = account_user_id(request)
    return {
        "authorized": True,
        "method": "account" if level is not None else "token",
        "email": email,
        "display_name": display_name,
        "access_level": level if level is not None else "token",
        "user_id": user_id,
    }


class AccessLevelUpdateIn(BaseModel):
    access_level: str | None = Field(None, min_length=1, max_length=16)
    label_allowed_categories: list[str] | None = None


_CANONICAL_ACCESS_LEVELS: dict[str, str] = {
    "reader": "reader",
    "friend": "friend",
    "labeler": "labeler",
    "admin": "admin",
    "owner": "owner",
}


@router.get("/access-levels")
async def list_account_access_levels(
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """Owner-only list of signed-in accounts, access levels, and helper category limits (#11996, #14562)."""
    require_owner_account(request)
    rows = (
        await db.execute(select(User).order_by(User.id.asc()))
    ).scalars().all()
    cats_by_uid = await read_users_label_allowed_categories(
        db, [int(u.id) for u in rows]
    )
    accounts = [
        {
            "id": int(u.id),
            "email": u.email,
            "display_name": u.display_name,
            "access_level": normalize_access_level(getattr(u, "access_level", None)),
            "effective_level": effective_access_level(u),
            "label_allowed_categories": cats_by_uid.get(int(u.id)),
            "created_at": u.created_at.isoformat() if u.created_at else None,
        }
        for u in rows
    ]
    return {
        "accounts": accounts,
        "levels": list(ACCESS_LEVELS),
        "label_categories": list(LABEL_CATEGORY_OPTIONS),
        "label_category_labels": dict(LABEL_CATEGORY_LABELS),
    }


@router.put("/access-levels/{user_id}")
async def update_account_access_level(
    user_id: int,
    body: AccessLevelUpdateIn,
    request: Request,
    db: AsyncSession = Depends(get_db_rw),
):
    """Owner-only endpoint to change access level and/or helper category limit with audit log (#11996, #14562)."""
    actor_id, actor_email = require_owner_account(request)
    has_level = "access_level" in body.model_fields_set and body.access_level is not None
    has_cats = "label_allowed_categories" in body.model_fields_set
    if not has_level and not has_cats:
        raise HTTPException(
            status_code=422,
            detail="Provide access_level and/or label_allowed_categories",
        )

    canonical_to_level: str | None = None
    if has_level:
        raw_target_level = str(body.access_level).strip().lower()
        canonical_to_level = _CANONICAL_ACCESS_LEVELS.get(raw_target_level)
        if canonical_to_level is None:
            raise HTTPException(
                status_code=422,
                detail=f"access_level must be one of {ACCESS_LEVELS}",
            )

    next_categories: list[str] | None = None
    if has_cats:
        try:
            next_categories = normalize_allowed_categories(
                body.label_allowed_categories, strict=True
            )
        except ValueError as err:
            raise HTTPException(status_code=422, detail=str(err)) from err

    user = (
        await db.execute(select(User).where(User.id == user_id))
    ).scalar_one_or_none()
    if user is None:
        raise HTTPException(status_code=404, detail="User not found")

    from_level = normalize_access_level(getattr(user, "access_level", None))
    canonical_from_level = _CANONICAL_ACCESS_LEVELS.get(from_level, "reader")
    existing_cats_map = await read_users_label_allowed_categories(db, [int(user.id)])
    from_categories = existing_cats_map.get(int(user.id))
    changed_at = datetime.now(timezone.utc).isoformat()

    if canonical_to_level is not None:
        user.access_level = canonical_to_level
    else:
        canonical_to_level = canonical_from_level

    current_categories = from_categories
    if has_cats:
        wrote = await write_user_label_allowed_categories(db, int(user.id), next_categories)
        if not wrote:
            raise HTTPException(
                status_code=409,
                detail="Category limits require the label_allowed_categories database migration first",
            )
        current_categories = next_categories

    if (
        has_level
        and canonical_from_level in ("reader", "friend")
        and canonical_to_level in ("labeler", "admin")
    ):
        # Freeze any historical untagged invite-link picks as free so promoting a friend
        # to a paid helper role never turns past free rounds into billable work (#16556).
        from app.services import helper_payouts, taste_arena_service as _arena
        from app.services.durable_snapshots import (
            STATUS_OK as _STATUS_OK,
            publish_cas_snapshot_in_txn as _pub_cas_txn,
        )
        from app.utils.durable_state import DurableEnvelope as _Env

        untagged = await helper_payouts.find_untagged_invite_grade_keys(db, int(user.id))
        if untagged:
            prof, pgen = await _arena.load_profile_with_generation(db, int(user.id))
            paid_keys = {str(k) for k in (prof.get("paid_grade_keys") or ()) if k}
            newly_free = [k for k in untagged if k not in paid_keys]
            if newly_free:
                prof["free_grade_keys"] = sorted(
                    set(prof.get("free_grade_keys") or ()) | set(newly_free)
                )
                _now = datetime.now(timezone.utc)
                cas_res = await _pub_cas_txn(
                    db,
                    _Env.build(
                        identity=_arena.profile_identity(int(user.id)),
                        schema_version=_arena.PROFILE_SCHEMA_VERSION,
                        payload=prof,
                        generated_at=_now,
                        generation=_arena._next_generation(pgen, _now),
                        source="taste_arena",
                    ),
                    expected_generation=pgen,
                )
                if cas_res.get("status") != _STATUS_OK:
                    await db.rollback()
                    raise HTTPException(
                        status_code=503,
                        detail="Could not preserve free round history during role change. Retry.",
                    )

    if (
        has_level
        and canonical_from_level in ("labeler", "admin")
        and canonical_to_level in ("reader", "friend")
    ):
        # Lock existing unsettled extra work at the helper's prior rate and remember
        # any untagged paid invite picks so removing or later restoring a helper
        # never drops earned debt or turns past paid rounds free (#16556).
        from app.services import helper_payouts, taste_arena_service as _arena
        from app.services.durable_snapshots import (
            STATUS_OK as _STATUS_OK,
            publish_cas_snapshot_in_txn as _pub_cas_txn,
        )
        from app.utils.durable_state import DurableEnvelope as _Env

        cfg = await _arena.load_config(db)
        prior_rate = _arena._rate_for_user(cfg, int(user.id), canonical_from_level)
        day = _arena.today_pt_str()
        prof, pgen = await _arena.load_profile_with_generation(db, int(user.id), today_str=day)
        raw_free = {str(k) for k in (prof.get("free_grade_keys") or ()) if k}
        raw_paid = {str(k) for k in (prof.get("paid_grade_keys") or ()) if k} | {
            str(k) for k in (prof.get("booked_extra_rates") or {}).keys() if k
        }
        untagged = await helper_payouts.find_untagged_invite_grade_keys(db, int(user.id))
        untagged_paid = [k for k in untagged if k not in raw_free]
        merged_paid = raw_paid | set(untagged_paid)
        work_by_uid = await helper_payouts.load_work_summaries(
            db,
            user_ids=[int(user.id)],
            user_levels={int(user.id): canonical_from_level},
            free_grade_keys_by_uid={int(user.id): raw_free} if raw_free else None,
            paid_grade_keys_by_uid={int(user.id): merged_paid} if merged_paid else None,
            today_pt_iso=day,
        )
        try:
            label_state = await helper_payouts.load_label_inbox_settlement_state(db, int(user.id))
        except helper_payouts.SettlementStateUnavailableError as exc:
            await db.rollback()
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        bal = helper_payouts.compute_unified_balance(
            profile=prof,
            work=work_by_uid.get(int(user.id)) or {},
            rate_cents=prior_rate,
            label_state=label_state,
        )
        booked = dict(prof.get("booked_extra_rates") or {})
        locked_new = False
        for gkey in bal["unsettled_extra_keys"]:
            if gkey not in booked:
                booked[gkey] = int(prior_rate)
                locked_new = True
        added_paid = bool(untagged_paid and not set(untagged_paid).issubset(raw_paid))
        if locked_new or added_paid:
            prof["booked_extra_rates"] = booked
            if added_paid:
                prof["paid_grade_keys"] = sorted(merged_paid)
            _now = datetime.now(timezone.utc)
            cas_res = await _pub_cas_txn(
                db,
                _Env.build(
                    identity=_arena.profile_identity(int(user.id)),
                    schema_version=_arena.PROFILE_SCHEMA_VERSION,
                    payload=prof,
                    generated_at=_now,
                    generation=_arena._next_generation(pgen, _now),
                    source="taste_arena",
                ),
                expected_generation=pgen,
            )
            if cas_res.get("status") != _STATUS_OK:
                await db.rollback()
                raise HTTPException(
                    status_code=503,
                    detail="Could not preserve earned balance during role change. Retry.",
                )

    await db.commit()

    if has_level:
        _admin_logger.info(
            "access_level_change actor_user_id=%s target_user_id=%s "
            "from_level=%s to_level=%s at=%s",
            actor_id,
            int(user.id),
            canonical_from_level,
            canonical_to_level,
            changed_at,
        )
    if has_cats:
        _admin_logger.info(
            "label_categories_change actor_user_id=%s target_user_id=%s "
            "from_categories=%s to_categories=%s at=%s",
            actor_id,
            int(user.id),
            from_categories,
            current_categories,
            changed_at,
        )
    return {
        "status": "ok",
        "id": int(user.id),
        "email": user.email,
        "display_name": user.display_name,
        "access_level": canonical_to_level,
        "effective_level": effective_access_level(user),
        "from_level": canonical_from_level,
        "label_allowed_categories": current_categories,
        "from_categories": from_categories,
        "changed_by_user_id": actor_id,
        "changed_by_email": actor_email,
        "changed_at": changed_at,
    }


# =============================================================================
# Excitement Index (EI / Pulse)
# =============================================================================


@router.post("/pulse/recalculate")
@router.post("/ei/recalculate")
async def recalculate_ei(
    request: Request,
    secret: str = Query(None, description="Admin secret for authorization"),
    limit: int = Query(100, description="Max events to process per batch"),
    force: bool = Query(False, description="Force recalculation even if EI already exists"),
    db: AsyncSession = Depends(get_db),
):
    """
    Trigger EI (Excitement Index) recalculation for completed events.

    - If force=False: Only processes events without EI scores
    - If force=True: Clears existing EI data and recalculates all

    This is useful for:
    - Initial backfill after deploying EI
    - Recalculating after algorithm changes
    """
    _check_admin_secret(secret, request=request)

    from app.utils.excitement_index import calculate_ei, EIDataPoint
    from app.models import OddsSnapshot

    # If force mode, clear existing EI data first
    cleared_count = 0
    if force:
        # Clear scored events
        result = await db.execute(
            update(Event)
            .where(
                Event.status.in_(["completed", "closed"]),
                Event.raw_ei.isnot(None),
            )
            .values(raw_ei=None, ei_metadata=None, ei_computed_at=None)
        )
        cleared_count = result.rowcount
        # Also reset events previously marked as evaluated-but-unscorable
        await db.execute(
            update(Event)
            .where(
                Event.status.in_(["completed", "closed"]),
                Event.raw_ei.is_(None),
                Event.ei_computed_at.isnot(None),
            )
            .values(ei_computed_at=None)
        )
        await db.commit()

    # Find finished events that haven't been evaluated yet
    result = await db.execute(
        select(Event)
        .options(selectinload(Event.sport))
        .where(
            Event.status.in_(["completed", "closed"]),
            Event.ei_computed_at.is_(None),
        )
        .order_by(Event.commence_time.desc())
        .limit(limit)
    )
    events = result.scalars().all()

    if not events:
        return {
            "status": "success",
            "message": "No events to process",
            "cleared": cleared_count,
            "processed": 0,
            "remaining": 0,
        }

    processed = 0
    errors = 0
    error_details = []

    for event in events:
        try:
            # Get snapshots for this event
            snap_result = await db.execute(
                select(OddsSnapshot)
                .where(OddsSnapshot.event_id == event.id)
                .order_by(OddsSnapshot.captured_at)
            )
            snapshots = snap_result.scalars().all()

            if len(snapshots) < 3:
                # Mark as evaluated so we don't re-fetch it every time
                event.ei_computed_at = datetime.now(timezone.utc)
                continue

            # Convert to EIDataPoint objects
            data_points = [
                EIDataPoint(
                    captured_at=s.captured_at,
                    home_win_probability=float(s.home_win_probability) if s.home_win_probability else None,
                    source=s.bookmaker,
                    valid_until=s.valid_until,
                )
                for s in snapshots
            ]

            game_end = max(s.captured_at for s in snapshots)
            sport_key = event.sport.key if event.sport else "unknown"

            ei_result = calculate_ei(
                snapshots=data_points,
                game_start=event.commence_time,
                current_time=game_end,
                sport_key=sport_key,
            )

            if ei_result and ei_result.data_quality != "minimal":
                event.raw_ei = ei_result.score / 100.0
                event.ei_metadata = ei_result.metadata.to_json()
                event.ei_computed_at = datetime.now(timezone.utc)
                processed += 1
            else:
                # Evaluated but insufficient data — mark so we skip next time
                event.ei_computed_at = datetime.now(timezone.utc)

        except Exception as e:
            errors += 1
            if len(error_details) < 5:
                error_details.append(f"Event {event.id}: {str(e)}")

    await db.commit()

    # Check how many events still need evaluation
    remaining_result = await db.execute(
        select(Event.id)
        .where(
            Event.status.in_(["completed", "closed"]),
            Event.ei_computed_at.is_(None),
        )
    )
    remaining = len(remaining_result.all())

    return {
        "status": "success",
        "cleared": cleared_count,
        "processed": processed,
        "errors": errors,
        "error_details": error_details if error_details else None,
        "remaining": remaining,
        "message": f"Processed {processed} events. {remaining} remaining." +
                   (f" Call again to continue." if remaining > 0 else " All done!"),
    }


@router.get("/ei/diagnosis")
async def ei_diagnosis(
    request: Request,
    secret: str = Query(None, description="Admin secret for authorization"),
    db: AsyncSession = Depends(get_db),
):
    """
    Diagnose why events don't have EI scores.

    Breaks down completed/closed events with raw_ei=NULL by root cause,
    including sport breakdown for zero-snapshot events.
    """
    _check_admin_secret(secret, request=request)

    from sqlalchemy import func, text

    # Count completed/closed events with no EI, grouped by snapshot count
    result = await db.execute(text("""
        SELECT
            CASE
                WHEN snap_count = 0 THEN 'zero_snapshots'
                WHEN snap_count < 3 THEN 'few_snapshots'
                ELSE 'has_snapshots'
            END AS category,
            COUNT(*) AS event_count
        FROM (
            SELECT e.id,
                   COALESCE((SELECT COUNT(*) FROM odds_snapshots os WHERE os.event_id = e.id), 0) AS snap_count
            FROM events e
            WHERE e.status IN ('completed', 'closed')
              AND e.raw_ei IS NULL
        ) sub
        GROUP BY 1
        ORDER BY 1
    """))
    rows = result.all()
    breakdown = {row[0]: row[1] for row in rows}
    total = sum(breakdown.values())

    # For zero-snapshot events: which sports and how old?
    zero_snap_detail = await db.execute(text("""
        SELECT s.key AS sport_key, COUNT(*) AS cnt,
               MIN(e.commence_time) AS oldest,
               MAX(e.commence_time) AS newest
        FROM events e
        LEFT JOIN sports s ON s.id = e.sport_id
        WHERE e.status IN ('completed', 'closed')
          AND e.raw_ei IS NULL
          AND NOT EXISTS (SELECT 1 FROM odds_snapshots os WHERE os.event_id = e.id)
        GROUP BY s.key
        ORDER BY cnt DESC
        LIMIT 15
    """))
    zero_by_sport = [
        {"sport": row[0], "count": row[1],
         "oldest": row[2].isoformat() if row[2] else None,
         "newest": row[3].isoformat() if row[3] else None}
        for row in zero_snap_detail.all()
    ]

    # For has_snapshots events: distribution of snapshot counts
    has_snap_detail = await db.execute(text("""
        SELECT
            CASE
                WHEN snap_count BETWEEN 3 AND 5 THEN '3-5'
                WHEN snap_count BETWEEN 6 AND 10 THEN '6-10'
                WHEN snap_count BETWEEN 11 AND 20 THEN '11-20'
                WHEN snap_count BETWEEN 21 AND 50 THEN '21-50'
                ELSE '51+'
            END AS bucket,
            COUNT(*) AS cnt
        FROM (
            SELECT e.id,
                   (SELECT COUNT(*) FROM odds_snapshots os WHERE os.event_id = e.id) AS snap_count
            FROM events e
            WHERE e.status IN ('completed', 'closed')
              AND e.raw_ei IS NULL
              AND (SELECT COUNT(*) FROM odds_snapshots os WHERE os.event_id = e.id) >= 3
        ) sub
        GROUP BY 1
        ORDER BY 1
    """))
    has_snap_buckets = {row[0]: row[1] for row in has_snap_detail.all()}

    return {
        "total_unscorable": total,
        "breakdown": breakdown,
        "zero_snapshots_by_sport": zero_by_sport,
        "has_snapshots_distribution": has_snap_buckets,
    }


@router.get("/pulse/status")
@router.get("/ei/status")
async def ei_status(
    request: Request,
    secret: str = Query(None, description="Admin secret for authorization"),
    db: AsyncSession = Depends(get_db),
):
    """
    Get the current status of EI (Excitement Index) calculations.

    Returns counts of events with and without EI scores.
    """
    _check_admin_secret(secret, request=request)

    from sqlalchemy import func

    # Count events by EI status
    result = await db.execute(
        select(
            Event.status,
            func.count().filter(Event.raw_ei.isnot(None)).label("with_ei"),
            func.count().filter(Event.raw_ei.is_(None)).label("without_ei"),
        )
        .group_by(Event.status)
    )
    rows = result.all()

    status_counts = {}
    total_with = 0
    total_without = 0

    for status, with_ei, without_ei in rows:
        status_counts[status] = {
            "with_ei": with_ei,
            "without_ei": without_ei,
        }
        total_with += with_ei
        total_without += without_ei

    return {
        "total": {
            "with_ei": total_with,
            "without_ei": total_without,
        },
        "by_status": status_counts,
        "completion_pct": round(total_with / (total_with + total_without) * 100, 1) if (total_with + total_without) > 0 else 0,
    }


@router.get("/pulse/distributions")
@router.get("/ei/distributions")
async def ei_distributions(
    request: Request,
    secret: str = Query(None, description="Admin secret for authorization"),
    db: AsyncSession = Depends(get_db),
):
    """
    Analyze the distribution of EI scores and metadata across all scored events.

    Returns histograms and statistics for the overall score and EI metadata
    (raw_ei, lead_changes, comeback_factor).
    """
    _check_admin_secret(secret, request=request)

    import json
    from sqlalchemy import func

    # Fetch all events with EI data
    result = await db.execute(
        select(
            Event.id,
            Event.raw_ei,
            Event.ei_metadata,
            Event.status,
        )
        .where(Event.raw_ei.isnot(None))
        .order_by(Event.raw_ei.desc())
    )
    rows = result.all()

    if not rows:
        return {"status": "no_data", "message": "No events with EI scores found"}

    scores = []
    # EI metadata fields (new format)
    metadata_fields = {
        "raw_ei": [],
        "comeback_factor": [],
    }
    lead_changes_list = []
    by_status = {}

    for event_id, raw_ei, ei_metadata_str, status in rows:
        score = max(1, min(100, round(float(raw_ei) * 100)))
        scores.append(score)

        # Count by event status
        by_status[status] = by_status.get(status, 0) + 1

        if ei_metadata_str:
            try:
                meta = json.loads(ei_metadata_str) if isinstance(ei_metadata_str, str) else ei_metadata_str
                for key in metadata_fields:
                    if key in meta:
                        metadata_fields[key].append(float(meta[key]))
                if "lead_changes" in meta:
                    lead_changes_list.append(int(meta["lead_changes"]))
            except (json.JSONDecodeError, TypeError, ValueError):
                pass

    def compute_stats(values: list) -> dict:
        if not values:
            return {}
        sorted_vals = sorted(values)
        n = len(sorted_vals)
        return {
            "count": n,
            "mean": round(sum(sorted_vals) / n, 2),
            "median": round(sorted_vals[n // 2], 2),
            "min": round(sorted_vals[0], 2),
            "max": round(sorted_vals[-1], 2),
            "p10": round(sorted_vals[int(n * 0.1)], 2),
            "p25": round(sorted_vals[int(n * 0.25)], 2),
            "p75": round(sorted_vals[int(n * 0.75)], 2),
            "p90": round(sorted_vals[int(n * 0.9)], 2),
        }

    def compute_histogram(values: list, buckets: list[tuple]) -> list[dict]:
        hist = []
        for label, lo, hi in buckets:
            count = sum(1 for v in values if lo <= v < hi)
            pct = round(count / len(values) * 100, 1) if values else 0
            hist.append({"range": label, "count": count, "pct": pct})
        return hist

    # Score histogram (10-point buckets)
    score_buckets = [
        ("1-10", 1, 11), ("11-20", 11, 21), ("21-30", 21, 31),
        ("31-40", 31, 41), ("41-50", 41, 51), ("51-60", 51, 61),
        ("61-70", 61, 71), ("71-80", 71, 81), ("81-90", 81, 91),
        ("91-100", 91, 101),
    ]

    # Component histogram (0-1 in 10% buckets, displayed as percentages)
    comp_buckets = [
        ("0-10%", 0.0, 0.1), ("10-20%", 0.1, 0.2), ("20-30%", 0.2, 0.3),
        ("30-40%", 0.3, 0.4), ("40-50%", 0.4, 0.5), ("50-60%", 0.5, 0.6),
        ("60-70%", 0.6, 0.7), ("70-80%", 0.7, 0.8), ("80-90%", 0.8, 0.9),
        ("90-100%", 0.9, 1.01),  # 1.01 to include exactly 1.0
    ]

    # EI status distribution
    status_labels = {
        "flat": (1, 20),
        "quiet": (21, 40),
        "competitive": (41, 60),
        "exciting": (61, 80),
        "incredible": (81, 100),
    }
    ei_status_dist = {}
    for label, (lo, hi) in status_labels.items():
        count = sum(1 for s in scores if lo <= s <= hi)
        ei_status_dist[label] = {
            "count": count,
            "pct": round(count / len(scores) * 100, 1),
        }

    return {
        "total_events": len(scores),
        "by_event_status": by_status,
        "score": {
            "stats": compute_stats(scores),
            "histogram": compute_histogram(scores, score_buckets),
            "status_distribution": ei_status_dist,
        },
        "metadata": {
            key: {
                "stats": compute_stats(vals),
                "histogram": compute_histogram(vals, comp_buckets),
            }
            for key, vals in metadata_fields.items()
        },
        "lead_changes": {
            "stats": compute_stats(lead_changes_list),
            "distribution": {
                str(i): sum(1 for lc in lead_changes_list if lc == i)
                for i in range(max(lead_changes_list) + 1)
            } if lead_changes_list else {},
        },
    }


# =============================================================================
# Operations Dashboard
# =============================================================================


@router.get("/dashboard")
async def operations_dashboard(
    request: Request,
    secret: str = Query(default=""),
    db: AsyncSession = Depends(get_db),
):
    """Consolidated operations dashboard data.

    Returns:
    - Odds API quota + history with budget projection
    - Source coverage by sport (which sources cover which events)
    - Worker task metrics (success/failure, duration)
    - Database health stats

    Implementation lives in ``app.utils.admin_dashboard`` — each section is
    an independently testable helper function.
    """
    _check_admin_secret(secret, request=request, allow_readonly=True)

    from app.utils.admin_dashboard import (
        _GAME_STATE_STATEMENT_TIMEOUT,
        build_quota_section,
        build_source_coverage_section,
        build_worker_section,
        build_database_section,
        build_matching_metrics,
        build_game_state_section,
        run_db_panel,
    )

    now = datetime.now(timezone.utc)

    quota_section = build_quota_section(now)
    source_coverage, coverage_trend, futures_coverage = (
        await build_source_coverage_section(db, now)
    )
    worker_section = build_worker_section(now)
    # LAT-P017 (#1608): every DB-backed panel goes through run_db_panel, which
    # rolls the shared session back on failure. Calling one of these directly
    # would let an aborted transaction leak into the panels after it — the
    # measured cascade that darkened `database` and `game_state_coverage` when
    # only `source_coverage` was actually slow.
    db_section = await run_db_panel(
        db, "database",
        lambda: build_database_section(db),
        on_error=lambda e: {"error": e},
    )
    matching_history = build_matching_metrics()
    game_state_section = await run_db_panel(
        db, "game_state_coverage",
        lambda: build_game_state_section(db),
        on_error=lambda e: [{"error": e}],
        statement_timeout=_GAME_STATE_STATEMENT_TIMEOUT,
    )

    return {
        "generated_at": now.isoformat(),
        "quota": quota_section,
        "source_coverage": source_coverage,
        "coverage_trend": coverage_trend,
        "futures_coverage": futures_coverage,
        "worker": worker_section,
        "database": db_section,
        "matching_metrics": matching_history,
        "game_state_coverage": game_state_section,
    }


@router.get("/event-source-coverage/cached")
async def event_source_coverage_cached(
    request: Request,
    secret: str = Query(None, description="Admin secret for authorization"),
):
    """#847: the dashboard's event-source coverage, from saved evidence ONLY.

    For the Correctness Console, which must open without starting the live
    coverage query that ``/dashboard`` runs. One cache key is read; a miss, an
    unreadable cache, a broken or expired envelope each come back as their own
    typed state. Deliberately NO ``Depends(get_db)``, no ``?bust=``/``?refresh=``
    and no cold-cache fallback — unlike the admin-health reads, nothing on this
    path computes coverage, enqueues work or writes the cache.
    """
    _check_admin_secret(secret, request=request)

    from fastapi.responses import JSONResponse

    from app.tasks.precompute_admin_health import read_event_source_coverage_cache

    status, body = await read_event_source_coverage_cache()
    return JSONResponse(body, status_code=status, headers={"Cache-Control": "no-store"})


# ---------------------------------------------------------------------------
# Latency stats (production observability)
# ---------------------------------------------------------------------------

@router.get("/latency-stats")
async def get_latency_stats(
    request: Request,
    secret: str = Query(None, description="Admin secret for authorization"),
    top: int = Query(20, description="Number of slowest endpoints to return"),
    minutes: int = Query(
        60,
        ge=1,
        le=60,
        description=(
            "Window in minutes (1-60). 60 is both the default and the MAXIMUM: "
            "LatencyMiddleware trims every sorted set to WINDOW_SECONDS (3600s), "
            "so no older sample exists to read. Narrow it to read a stretch that "
            "contains no deploy."
        ),
    ),
):
    """Return p50/p95/p99 latency per endpoint from the last ``minutes``.

    Data comes from sampled request timings stored in Redis sorted sets
    by the LatencyMiddleware.

    #1500 — this rail used to report green through the tail it exists to
    measure. Two changes make it honest:

    * **Nearest-rank percentiles with an explicit ``n`` and a minimum-sample
      rule.** The old estimator floored to a low-order sample (at n=2, the
      MINIMUM), which is how it reported a 1.2 ms p99 on an endpoint whose
      slowest sample in the window was 12.9 s. Below the minimum n for a given
      percentile the field is ``null`` — unavailable, never a fabricated number.
    * **Cache-status buckets.** ``/api/feed`` is dominated by warm hits, so a
      blended percentile cannot express the cold cost. Each sample now carries
      its ``X-Feed-Cache`` bucket and ``by_cache_status`` reports each bucket
      separately, so the ``miss`` p95 is readable on its own.

    #1500 residuals (ops r329/r330/r334) — the rail must also be *legible*:

    * ``generated_at`` + per-endpoint ``newest_sample_age_s`` /
      ``oldest_sample_age_s``. The payload could not be dated from its own
      contents, and r330 watched a 19.7 s cold observation age out of the window
      with nothing left to say it had existed.
    * ``unbucketed_samples`` so ``by_cache_status`` counts + the residual always
      equal the row's ``n`` (r330 saw n=13 against a lone miss bucket of n=12).
    * ``endpoint_reconciliation`` so ``completeness`` can see its own
      denominator; it reads ``unreconciled`` rather than ``complete`` over an
      unexplained gap (r334 saw ``complete`` asserted over a 2-of-5 payload).
    * An explicit zero row for an always-sampled endpoint with no in-window
      samples, so "no traffic" is distinguishable from "the sampler broke".

    #2143 — ``minutes`` exists because the fixed 60-minute window made a
    deploy-free read unobtainable. A release inside the window contaminates the
    sample (restarted dynos serve cold), so an after-check needs a window with
    no release in it; measured over 19 consecutive intervals during desk hours
    on 2026-09-21, **0 cleared 62 minutes while 4 cleared 32** — the hourly
    merge cadence sits just under the requirement. Narrowing the window is the
    only lever available, because the data to widen it does not exist.

    Two properties keep a narrowed read honest, and both are load-bearing:

    * **``minutes`` is bounded at 60 and REFUSED above it, never clamped.** The
      middleware trims at ``WINDOW_SECONDS``; silently serving 60 minutes to a
      caller who asked for 120 would label an hour of data as two.
    * **The payload states the window it actually used** (``window_minutes``).
      ``window`` was the frozen string ``"1 hour"``; left alone it would have
      titled every 30-minute read as an hourly one, which is the precise
      false-confidence failure the rest of this endpoint was rebuilt to remove.
    """
    _check_admin_secret(secret, request=request)

    import time as _time
    from collections import defaultdict as _defaultdict

    from app.middleware.latency import _ALWAYS_SAMPLE
    from app.utils.latency_stats import parse_sample_member, summarize

    # `get_redis_client()` constructs lazily, so a dead Redis surfaces on the
    # FIRST command, not here. Both must be inside the guard or an unreachable
    # store returns an opaque 500 instead of a truthful "cannot measure" 503.
    r, failure = health_reads.client(key="latency:_endpoints")
    if failure is not None:
        raise HTTPException(
            status_code=503, detail=f"Redis unavailable: {failure.error}"
        )
    members = health_reads.command(
        "latency:_endpoints", lambda: r.smembers("latency:_endpoints")
    )
    if members.unavailable:
        raise HTTPException(
            status_code=503, detail=f"Redis unavailable: {members.error}"
        )
    endpoints_set = members.value

    if not endpoints_set:
        return {"endpoints": [], "note": "No latency data collected yet"}

    now = _time.time()
    window_seconds = minutes * 60
    cutoff = now - window_seconds
    results = []
    # C102: the per-endpoint sorted-set read used to sit OUTSIDE the acquisition
    # guard above, so a connection dropped after a successful SMEMBERS turned the
    # whole rail into an opaque 500. Each read is now classified: siblings that
    # succeed are still reported, the failures are named, and a rail where NO
    # endpoint could be measured degrades to the same bounded 503 as a dead
    # client rather than pretending the window was simply empty.
    read_errors: list[dict] = []

    # Tracked, readable, but contributed no in-window sample. `latency:_endpoints`
    # has a 3660s TTL against a 3600s window, so a member can legitimately sit in
    # the set with nothing to report. That is benign — but it must be COUNTED,
    # because it is most of the gap that r334 saw the rail paper over by
    # declaring itself "complete" (#1500 item 4).
    empty_endpoints: list[str] = []

    for raw_ep in endpoints_set:
        ep = raw_ep.decode() if isinstance(raw_ep, bytes) else raw_ep
        key = f"latency:{ep}"

        # Get all members within the time window (score = timestamp).
        # member format: "timestamp:latency_ms[:cache_bucket]"
        # #1500 (r329 B3): withscores — the scores were always read and then
        # thrown away, which is why no consumer could date a sample.
        window = health_reads.command(
            key, lambda k=key: r.zrangebyscore(k, cutoff, "+inf", withscores=True)
        )
        if window.unavailable:
            read_errors.append(
                {
                    "endpoint": ep,
                    "status": window.status,
                    "error_class": window.error_class,
                    "error": window.error,
                }
            )
            continue
        pairs = window.value
        if not pairs:
            empty_endpoints.append(ep)
            continue

        latencies: list[float] = []
        by_bucket: dict[str, list[float]] = _defaultdict(list)
        timestamps: list[float] = []
        for raw_item in pairs:
            # withscores yields (member, score); tolerate a bare member so a
            # client configured without scores still parses.
            if isinstance(raw_item, (tuple, list)) and len(raw_item) == 2:
                raw_member, raw_score = raw_item
            else:
                raw_member, raw_score = raw_item, None
            m = raw_member.decode() if isinstance(raw_member, bytes) else raw_member
            parsed = parse_sample_member(m)
            if parsed is None:
                continue
            latency, bucket = parsed
            latencies.append(latency)
            by_bucket[bucket].append(latency)
            try:
                if raw_score is not None:
                    timestamps.append(float(raw_score))
            except (TypeError, ValueError):
                pass
        if not latencies:
            empty_endpoints.append(ep)
            continue

        entry = {
            "endpoint": ep,
            "samples": len(latencies),
            "always_sampled": ep in _ALWAYS_SAMPLE,
            **summarize(latencies),
        }
        # #1500 (r329 B3 / r330): date the samples. Without this a reader cannot
        # tell "n=13 from the last 5 minutes" from "n=13 from 59 minutes ago and
        # traffic has since stopped" — and r330 watched a 19.7s cold observation
        # age out of the window silently, with nothing in the payload to say it
        # had ever existed.
        if timestamps:
            entry["newest_sample_age_s"] = round(now - max(timestamps), 1)
            entry["oldest_sample_age_s"] = round(now - min(timestamps), 1)
        else:
            entry["newest_sample_age_s"] = None
            entry["oldest_sample_age_s"] = None

        # Only surface the cache dimension where it exists — an endpoint that
        # sets no X-Feed-Cache header lands entirely in the "none" bucket, and
        # repeating the blended numbers under a second heading would be noise.
        real_buckets = {b: v for b, v in by_bucket.items() if b != "none"}
        if real_buckets:
            entry["by_cache_status"] = {
                bucket: summarize(values)
                for bucket, values in sorted(real_buckets.items())
            }
            # #1500 (r330): the buckets must account for every sample. The rail
            # reported n=13 with a single `miss` bucket of n=12 while the row's
            # own min_ms was 4.0ms against the miss bucket's 1710.0ms — a real
            # fast sample existed and was invisible. The unbucketed remainder
            # (samples whose response carried no X-Feed-Cache header) is now
            # published, so bucket counts + residual == n, always.
            entry["unbucketed_samples"] = len(by_bucket.get("none", []))
        results.append(entry)

    # #1500 (r334): an always-sampled endpoint that contributed nothing must not
    # simply be absent. `/api/feed` was declared always_sampled and did not
    # appear at all, which is indistinguishable from the sampler being broken.
    # An explicit zero row says "no traffic" out loud.
    measured = {e["endpoint"] for e in results}
    unreadable_eps = {e["endpoint"] for e in read_errors}
    zero_rows = [
        {
            "endpoint": ep,
            "samples": 0,
            "always_sampled": True,
            "no_samples_in_window": True,
            **summarize([]),
            "newest_sample_age_s": None,
            "oldest_sample_age_s": None,
        }
        for ep in sorted(_ALWAYS_SAMPLE)
        if ep not in measured and ep not in unreadable_eps
    ]

    # Sort by p95 descending so the slowest endpoints are first. A null p95
    # (too few samples to answer) must not sort as "fast" — fall back to the
    # observed max, which is a lower bound on the true p95.
    def _sort_key(e):
        return e.get("p95_ms") if e.get("p95_ms") is not None else (e.get("max_ms") or 0)

    # Nothing measurable AND at least one read failed = the rail is down, not
    # quiet. Say so with a bounded 503 instead of returning a confident, empty,
    # green-looking payload. Checked before sorting/truncation so the rail's
    # verdict does not depend on presentation.
    if read_errors and not results:
        raise HTTPException(
            status_code=503,
            detail=(
                f"Redis unavailable: latency samples unreadable for all "
                f"{len(read_errors)} tracked endpoint(s) — {read_errors[0]['error']}"
            ),
        )

    results.sort(key=_sort_key, reverse=True)
    truncated = max(0, len(results) - top)
    # Zero rows are pinned: they are the "sampling might be broken" signal, and
    # `top` sorts on p95, where a zero row has nothing to sort by.
    results = results[:top] + zero_rows

    # #1500 (r334): the completeness verdict must be able to see its own
    # denominator. It previously read "complete" over a 2-of-5 payload with an
    # empty `unreadable_endpoints` — the same false-green shape Queue 294
    # removed from the VALUES, still living in the VERDICT. Every tracked
    # endpoint now lands in exactly one of these four counts, and the residual
    # is published rather than resolved by assertion.
    reconciliation = {
        "tracked": len(endpoints_set),
        "returned": len(results),
        "reported": len(measured),
        "unreadable": len(read_errors),
        "no_samples_in_window": len(empty_endpoints),
        "truncated_by_top": truncated,
    }
    accounted = (
        reconciliation["reported"]
        + reconciliation["unreadable"]
        + reconciliation["no_samples_in_window"]
    )
    reconciliation["unaccounted"] = reconciliation["tracked"] - accounted
    reconciliation["reconciles"] = reconciliation["unaccounted"] == 0

    if not reconciliation["reconciles"]:
        completeness = "unreconciled"
    elif read_errors:
        completeness = "partial"
    else:
        completeness = "complete"

    return {
        # #1500 (r329 B3): this payload could not be dated from its own
        # contents. An undated snapshot of two 1-sample rows is
        # indistinguishable from a broken rail.
        "generated_at": datetime.now(timezone.utc).isoformat(),
        # #2143: this was the frozen literal "1 hour". A `minutes=30` read would
        # then have carried an hourly title, and a later reader comparing it to
        # a real hourly table could not have seen the difference.
        "window": "1 hour" if minutes == 60 else f"{minutes} minutes",
        "window_minutes": minutes,
        "max_window_minutes": 60,
        "sample_rate": f"1/{os.getenv('LATENCY_SAMPLE_RATE', '10')}",
        "always_sampled_endpoints": sorted(_ALWAYS_SAMPLE),
        "percentile_method": "nearest-rank (ceil(pct/100 * n) - 1)",
        "note": (
            "A null percentile means too few samples in the window to answer "
            "it (see min_samples), NOT a fast endpoint."
        ),
        "endpoints": results,
        "total_endpoints_tracked": len(endpoints_set),
        # Explicit partial-read provenance: an endpoint whose samples could not
        # be read is named here, never silently absent from `endpoints`.
        "unreadable_endpoints": read_errors,
        "endpoint_reconciliation": reconciliation,
        "completeness": completeness,
    }


@router.get("/latency-slow-events")
async def get_latency_slow_events(
    request: Request,
    secret: str = Query(None, description="Admin secret for authorization"),
    limit: int = Query(100, ge=1, le=500, description="Newest N tail events"),
    min_ms: float = Query(0, ge=0, description="Only events at or above this latency"),
):
    """The recorded tail of slow requests, WITH per-stage attribution (#1459).

    ``/latency-stats`` answers "how slow was this endpoint in the last hour".
    It cannot answer "why was that particular request slow", because a sample is
    only ``timestamp:latency:cache_bucket`` and it ages out after 60 minutes.

    That gap is what made the ``/api/feed`` tail unhuntable. LAT-P008, LAT-P009
    and LAT-P011 each hand-fired a spaced benchmark hoping to catch spikes live,
    and measured 2-in-23 (9%), 6-in-59 (10%), then **1-in-345 (0.3%)** across a
    full clock hour — the phenomenon is episodic, so a one-hour stakeout is a
    coin flip. Three hypotheses were refuted, none confirmed, and the analysis
    kept dying on sample size rather than on reasoning.

    This ring records every request over ``LATENCY_SLOW_EVENT_MS`` (default 5s)
    along with its ``X-Feed-Stages`` breakdown and dominant stage, capped at
    ``LATENCY_SLOW_EVENT_MAX`` entries with a 7-day TTL. Whoever picks the tail
    up next reads the events that already happened instead of waiting for new
    ones.

    Empty is a legitimate, explicitly-stated answer: ``n: 0`` with the threshold
    echoed means "no request crossed the bar", which is different from "the
    recorder is broken" — and different again from the 503 a dead Redis returns.
    """
    _check_admin_secret(secret, request=request)

    import time as _time

    from app.middleware.latency import (
        SLOW_EVENT_KEY,
        SLOW_EVENT_MAX,
        SLOW_EVENT_MS,
    )
    from app.utils.latency_stats import parse_slow_event, summarize_slow_events

    # Same acquisition discipline as /latency-stats: a dead Redis must degrade
    # to a bounded 503 saying "cannot measure", never to an empty window that
    # reads as "no tail events".
    r, failure = health_reads.client(key=SLOW_EVENT_KEY)
    if failure is not None:
        raise HTTPException(status_code=503, detail=f"Redis unavailable: {failure.error}")

    read = health_reads.command(
        SLOW_EVENT_KEY, lambda: r.lrange(SLOW_EVENT_KEY, 0, SLOW_EVENT_MAX - 1)
    )
    if read.unavailable:
        raise HTTPException(status_code=503, detail=f"Redis unavailable: {read.error}")

    raw_entries = read.value or []
    parsed = [rec for entry in raw_entries if (rec := parse_slow_event(entry)) is not None]
    # Unparseable entries are counted, not silently dropped — a corrupt writer
    # must be visible rather than looking like a quiet window.
    unparseable = len(raw_entries) - len(parsed)

    matching = [rec for rec in parsed if float(rec.get("ms", 0)) >= min_ms]
    matching.sort(key=lambda rec: rec.get("t") or 0, reverse=True)

    now = _time.time()
    newest = matching[0].get("t") if matching else None
    oldest = matching[-1].get("t") if matching else None

    return {
        "generated_at": now,
        "threshold_ms": SLOW_EVENT_MS,
        "ring_capacity": SLOW_EVENT_MAX,
        "ring_used": len(parsed),
        "unparseable_entries": unparseable,
        "min_ms_filter": min_ms,
        "matching": len(matching),
        # Self-dating, per the #1500 legibility residual: a payload nobody can
        # date is a payload nobody can trust.
        "newest_event_age_s": round(now - newest, 1) if newest else None,
        "oldest_event_age_s": round(now - oldest, 1) if oldest else None,
        "summary": summarize_slow_events(matching),
        "events": matching[:limit],
    }


@router.get("/candidate-base-state")
async def get_candidate_base_state(
    request: Request,
    secret: str = Query(None, description="Admin secret for authorization"),
):
    """Read-only state of the Discover candidate-ID base (#1500 scope 4).

    Answers "which namespace/version is actually being written, is the kill
    switch on, how old are the keys, and how many IDs did the last publish
    carry?" without a `debug=true` feed call — which today is the only way to
    read the provenance signal, and which costs ~2x the request being measured
    (it runs the ground-truth block and disables the response cache).

    STRICTLY read-only: no flip, no flush, no trigger, no raw Redis passthrough.
    Only the allowlisted fields below are returned, and candidate IDs / market
    content are never exposed — just counts and ages.
    """
    _check_admin_secret(secret, request=request)

    import time as _time

    from app.utils import candidate_base as cb

    state: dict = {
        "namespace": cb._REDIS_NS,
        "key_prefix": cb._KEY_PREFIX,
        "key_version": cb._KEY_VERSION,
        "schema_version": cb.CANDIDATE_BASE_SCHEMA_VERSION,
        "kill_switch_key": cb.CANDIDATE_BASE_ENABLED_KEY,
        "policy": {
            "fresh_seconds": cb.CANDIDATE_BASE_FRESH_SECONDS,
            "last_good_max_age_s": cb.CANDIDATE_BASE_LAST_GOOD_MAX_AGE_S,
            "fresh_ttl_s": cb.CANDIDATE_BASE_FRESH_TTL_S,
            "last_good_ttl_s": cb.CANDIDATE_BASE_LAST_GOOD_TTL_S,
        },
        "provenance_labels": [
            cb.PROV_FRESH, cb.PROV_LAST_GOOD, cb.PROV_DIRECT,
            cb.PROV_DISABLED, cb.PROV_UNAVAILABLE,
        ],
    }

    r, failure = health_reads.client(key=cb.CANDIDATE_BASE_ENABLED_KEY)
    if failure is not None:
        # UNKNOWN, not "disabled" — an unreadable store is not a configuration.
        state["enabled"] = None
        state["status"] = "unavailable"
        state["error_class"] = failure.error_class
        state["error"] = failure.error
        return state

    switch_read = health_reads.read_text(r, cb.CANDIDATE_BASE_ENABLED_KEY)
    if switch_read.unavailable:
        state["enabled"] = None
        state["status"] = "unavailable"
        state["error_class"] = switch_read.error_class
        state["error"] = switch_read.error
        return state
    raw_switch = switch_read.value if switch_read.ok else None

    # Absent key = enabled (the switch is an opt-OUT set to "0"); report the raw
    # value too so "unset" and "explicitly 1" stay distinguishable.
    state["kill_switch_value"] = raw_switch
    state["enabled"] = raw_switch != "0"
    state["status"] = "enabled" if state["enabled"] else "disabled"

    # The default (sport=None, no static tags) identity is the one the beat
    # publishes and the anonymous cold feed reads.
    identity = cb.base_identity(sport_filter=None, static_tag_filter=None)
    fresh_key, last_good_key = cb._redis_keys(identity)
    state["default_identity"] = identity

    now_ms = _time.time() * 1000
    keys: dict[str, dict] = {}
    reads: dict[str, health_reads.RedisRead] = {}
    envelopes: dict[str, dict] = {}
    for label, key in (("fresh", fresh_key), ("last_good", last_good_key)):
        info: dict = {"present": False, "key_status": None}
        read = health_reads.read_json(r, key)
        reads[label] = read
        info["key_status"] = read.status
        if read.unavailable:
            # A key we could not READ is not a key that is ABSENT. Leave
            # `present` unknown rather than asserting False.
            info["present"] = None
            info["error_class"] = read.error_class
            info["error"] = read.error
            keys[label] = info
            continue
        if read.missing:
            info["ttl_s"] = None
            keys[label] = info
            continue

        info["present"] = True
        ttl_read = health_reads.command(key, lambda k=key: r.ttl(k))
        info["ttl_s"] = (
            ttl_read.value
            if ttl_read.ok and isinstance(ttl_read.value, int) and ttl_read.value >= 0
            else None
        )
        if read.status == health_reads.MALFORMED:
            info["valid"] = False
            info["error_class"] = read.error_class
            info["error"] = f"unparseable envelope: {read.error}"
            keys[label] = info
            continue
        if read.status == health_reads.WRONG_SHAPE:
            # A valid-JSON list/scalar used to reach `envelope.get(...)` and 500
            # the whole rail. It is a shape fault, reported as one.
            info["valid"] = False
            info["error_class"] = read.error_class
            info["error"] = f"envelope is not an object: {read.error}"
            keys[label] = info
            continue

        envelope = read.value
        envelopes[label] = envelope
        info["valid"] = cb.payload_valid(envelope, expected_identity=identity)
        info["schema_version"] = envelope.get("schema_version")
        info["generated_at"] = envelope.get("generated_at")
        generated_ms = envelope.get("generated_epoch_ms")
        if isinstance(generated_ms, (int, float)) and not isinstance(generated_ms, bool):
            # NOT clamped at zero: an envelope stamped in the future is clock
            # skew, and the production reader rejects it (`_usable` requires a
            # non-negative age). Hiding the sign hid the rejection.
            info["age_seconds"] = round((now_ms - generated_ms) / 1000.0, 1)
            info["is_fresh"] = 0 <= info["age_seconds"] <= cb.CANDIDATE_BASE_FRESH_SECONDS
            info["within_last_good_max_age"] = (
                0 <= info["age_seconds"] <= cb.CANDIDATE_BASE_LAST_GOOD_MAX_AGE_S
            )
        else:
            info["age_seconds"] = None
            info["is_fresh"] = None
            info["within_last_good_max_age"] = None
        # The publication clock (`generated_epoch_ms`, used for the monotonic
        # compare-and-set) and the clock the READER gates on (`generated_at`)
        # are separate fields. `build_envelope` writes both from one instant, so
        # a disagreement means a malformed or hand-written envelope — and the
        # reader would silently rule on a different age than this rail reports.
        # Surface both instead of picking one.
        info["reader_age_seconds"] = health_reads.age_seconds(
            envelope.get("generated_at")
        )
        if (
            info["age_seconds"] is not None
            and info["reader_age_seconds"] is not None
            and abs(info["age_seconds"] - info["reader_age_seconds"]) > 5
        ):
            info["clock_disagreement_s"] = round(
                info["reader_age_seconds"] - info["age_seconds"], 1
            )
        ids = envelope.get("candidate_ids")
        info["candidate_id_count"] = len(ids) if isinstance(ids, list) else None
        info["pool_counts"] = envelope.get("pool_counts")
        info["source_watermark"] = envelope.get("source_watermark")
        keys[label] = info
    state["keys"] = keys

    # A payload key we could not read leaves the whole rail's answer partial —
    # the kill switch reading fine does not make the base's state known. Both
    # payload keys unreadable is a dependency loss, not a configuration.
    state["completeness"] = health_reads.completeness(reads)
    degraded = [label for label, read in reads.items() if read.unavailable]
    if len(degraded) == len(reads):
        state["status"] = "unavailable"
    elif degraded:
        state["status"] = "partial"
    state["degraded_keys"] = degraded

    # What provenance an anonymous cold request would get RIGHT NOW. This must
    # apply the PRODUCTION reader's policy (`candidate_base._usable`: schema +
    # identity + a non-negative age inside the relevant max age), not a laxer
    # "structurally valid" test — an expired last-good was previously advertised
    # as serveable forever.
    now_dt = datetime.now(timezone.utc)

    def _usable(label: str, max_age_s: float) -> bool:
        envelope = envelopes.get(label)
        return envelope is not None and cb._usable(envelope, now_dt, max_age_s, identity)

    if not state["enabled"]:
        state["would_serve"] = cb.PROV_DISABLED
    elif _usable("fresh", cb.CANDIDATE_BASE_FRESH_SECONDS):
        state["would_serve"] = cb.PROV_FRESH
    elif _usable("fresh", cb.CANDIDATE_BASE_LAST_GOOD_MAX_AGE_S) or _usable(
        "last_good", cb.CANDIDATE_BASE_LAST_GOOD_MAX_AGE_S
    ):
        state["would_serve"] = cb.PROV_LAST_GOOD
    elif degraded:
        # We cannot see what the reader would see, so we must not claim it would
        # fall through to a direct query.
        state["would_serve"] = None
        state["would_serve_status"] = "unknown"
    else:
        state["would_serve"] = cb.PROV_DIRECT

    # The production reader can also serve a PROCESS-LOCAL last-good that is
    # invisible from here (a warm dyno surviving a Redis outage), so this is the
    # Redis-visible inference, not a promise about a specific dyno.
    state["would_serve_scope"] = "redis_visible"

    return state


@router.get("/category-precompute/last")
async def get_category_precompute_last(
    request: Request,
    secret: str = Query(None, description="Admin secret for authorization"),
):
    """Last category-page precompute run report (#1484, read-only).

    Makes the grid warm's dispatch/start/success/failure observable. Before
    this, a league whose warm timed out was swallowed into a log line and the
    task's return value listed only the SUCCESSES — so "the MLB grid warm timed
    out" and "the task never reached grids" (they run last) were the same
    observation from outside. Tuning the task's time limits without this rail
    would be tuning blind.
    """
    _check_admin_secret(secret, request=request)

    from app.tasks.precompute_category_pages import (
        PRECOMPUTE_STATUS_KEY,
        PRECOMPUTE_STATUS_STALE_AFTER_S,
        PRECOMPUTE_STATUS_TTL,
    )

    read = health_reads.read_json_key(PRECOMPUTE_STATUS_KEY)
    if read.unavailable:
        raise HTTPException(
            status_code=503, detail=f"Redis unavailable: {read.error}"
        )

    if read.missing:
        return {
            "status": "unknown",
            "report": None,
            "key": PRECOMPUTE_STATUS_KEY,
            "ttl_s": PRECOMPUTE_STATUS_TTL,
            "note": (
                "No report present. The beat runs hourly at :25 and the report "
                "is written even on failure, so an absent report means the task "
                "did not run (or was hard-killed before its finally block)."
            ),
        }

    if read.status == health_reads.MALFORMED:
        return {
            "status": "unparseable",
            "key": PRECOMPUTE_STATUS_KEY,
            "error_class": read.error_class,
            "error": read.error,
            "report": None,
        }

    # A report that decodes to a list/scalar is not a report. Previously it was
    # returned as `status: ok`, so a consumer reading `report["sections"]` broke
    # downstream instead of here, where the fault actually is.
    if read.status == health_reads.WRONG_SHAPE:
        return {
            "status": "wrong_shape",
            "key": PRECOMPUTE_STATUS_KEY,
            "error_class": read.error_class,
            "error": read.error,
            "report": None,
        }

    report = read.value
    # Schema + freshness annotation only — the producer is untouched. `sections`
    # is what every consumer indexes; a report missing it is structurally
    # incomplete even though it parsed.
    missing_fields = [f for f in ("sections",) if f not in report]
    age_s = health_reads.age_seconds(
        report.get("generated_at") or report.get("completed_at") or report.get("started_at")
    )
    # LAT-P330 (#7109). Graded against the beat's CADENCE, not the key's
    # retention. `age_s > PRECOMPUTE_STATUS_TTL` could hardly ever be true — the
    # key is SETEX'd for exactly that TTL, so Redis drops the report before it is
    # old enough to be called stale and this returns `unknown` from the `missing`
    # branch instead. It read `stale: false` over an `age_seconds` of 8124.4
    # through a two-hour-dark beat. `stale_after_s` is published so the verdict
    # can be audited without reading this file.
    return {
        "status": "ok" if not missing_fields else "incomplete_schema",
        "key": PRECOMPUTE_STATUS_KEY,
        "missing_fields": missing_fields,
        "age_seconds": age_s,
        "stale_after_s": PRECOMPUTE_STATUS_STALE_AFTER_S,
        "stale": (age_s is not None and age_s > PRECOMPUTE_STATUS_STALE_AFTER_S),
        "report": report,
    }


def _warm_rail_status(key: str, *, ttl_s: int, absent_note: str) -> dict:
    """The classified read behind both warm-rail status endpoints (#2430).

    Same branch ladder as `/category-precompute/last`, extracted rather than
    copied a third time. The branches ARE the value here: an absent report and a
    Redis outage are opposite diagnoses with opposite remedies, and returning
    `{}` for both is the shape gotcha #53 is about.
    """
    read = health_reads.read_json_key(key)
    if read.unavailable:
        raise HTTPException(status_code=503, detail=f"Redis unavailable: {read.error}")
    if read.missing:
        return {"status": "unknown", "report": None, "key": key, "ttl_s": ttl_s, "note": absent_note}
    if read.status in (health_reads.MALFORMED, health_reads.WRONG_SHAPE):
        return {
            "status": "unparseable" if read.status == health_reads.MALFORMED else "wrong_shape",
            "key": key,
            "error_class": read.error_class,
            "error": read.error,
            "report": None,
        }

    report = read.value
    age_s = health_reads.age_seconds(report.get("ran_at") or report.get("generated_at"))
    return {
        "status": "ok",
        "key": key,
        "age_seconds": age_s,
        "stale": (age_s is not None and age_s > ttl_s),
        "report": report,
    }


@router.get("/shared-build-stats")
async def get_shared_build_stats(
    request: Request,
    secret: str = Query(None, description="Admin secret for authorization"),
):
    """The principal-independent cache's own counters (#2143 residual, read-only).

    `shared_build_stats()` has described itself as "counters for the admin/latency
    panel" since LAT-P103 and **nothing has ever read it outside the test suite**,
    so the one question this cache exists to answer — is the expensive artifact
    still being shared across workers — was not a question production could be
    asked. It had to be inferred by probing `/api/feed` end-to-end, which is
    `always_sampled` and therefore contaminates `/latency-stats` while measuring.

    That gap has already cost a shipped defect. LAT-P221 (#2971) found
    `market_load` — 692-775 ms of a cold feed — refused on EVERY publish for
    being over a cap, silently, for weeks. `cross_worker_publish_refused` was
    counting it the whole time with no reader.

    TWO PROPERTIES OF THIS RAIL, both load-bearing:

    * **The counters are PER WORKER PROCESS, not fleet-wide.** They are a plain
      in-memory dict, so one request samples whichever of `WEB_CONCURRENCY`
      workers answers it. `worker_pid` is returned so two reads can be told
      apart. This makes the rail sound for its actual job — a systematic refusal
      (LAT-P221's was every build, on every worker) shows up on any worker you
      land on — and unsound as proof of a negative: **a zero here cannot show
      that nothing is being refused fleet-wide**, only that this worker has not
      refused since it started. Read a nonzero as real; never read a zero as
      "clean" without sampling repeatedly.
    * **`by_namespace` is the half that names the artifact.** The aggregate
      cannot distinguish "the big artifact never publishes" from healthy churn
      across the small ones, which is exactly how LAT-P221 stayed invisible.

    LAT-P225 adds the third view, `failure_reasons`, for the same reason: a
    nonzero `cross_worker_failures` stood for ten different events with opposite
    remedies (a stall, a connection error, four malformed-envelope branches, an
    undecodable payload, and the publish half of the first three). Measured on
    production 2026-09-18 02:50-03:01Z, the quiet web worker failed ~1 in 6 of
    its cross-worker reads while the busy one failed none of 51 — an asymmetry
    nobody could act on, because the number could not say which of the ten it
    was. `failure_reasons_total` sums them so the fused counter and the named
    causes can be checked against each other from one read.

    LAT-P272 adds `fleet`, and it is the half that makes the split ACTIONABLE.
    Naming the cause was worth little while the number could only be read one
    unidentified worker at a time: the asymmetry above IS the finding, and no
    number of samples of a per-process dict can measure it — N samples are N
    draws from an unknown mixture, and Heroku pids repeat across dynos, so even
    `worker_pid` cannot separate two workers with certainty. Every worker now
    publishes its snapshot to one Redis hash and this merges them, so
    `fleet.workers[]` carries a per-worker failure RATE against that worker's
    own read volume. **Read `fleet.available` first** — an unreachable rail and
    a clean fleet both produce zeros, and only one of them means clean.
    """
    _check_admin_secret(secret, request=request)

    import os as _os

    from app.utils.principal_independent_cache import (
        CROSS_WORKER_FAILURE_REASONS,
        SHARED_ARTIFACT_NAMES,
        read_failure_rail,
        shared_build_stats,
        worker_identity,
    )

    stats = shared_build_stats()
    by_ns = stats.get("by_namespace", {})

    # The actionable read, computed rather than left for a human to scan: an
    # artifact that is being refused at publish is one that CANNOT reach another
    # worker, whatever the hit counters say.
    refused = sorted(
        ns for ns, c in by_ns.items() if c.get("cross_worker_publish_refused", 0) > 0
    )

    # Summed across namespaces so the operator's first read is "which cause",
    # and computed here rather than left to a human adding up a nested dict.
    reasons_total: dict[str, int] = {}
    for _ns_reasons in (stats.get("failure_reasons") or {}).values():
        for _reason, _count in _ns_reasons.items():
            reasons_total[_reason] = reasons_total.get(_reason, 0) + _count

    # LAT-P272. The fleet half. Everything above this line describes ONE process
    # and cannot be made to describe more by sampling it repeatedly. `fleet` is
    # read from the shared rail every worker publishes to, so
    # `fleet.workers[].failure_rate` answers what the per-process view
    # structurally cannot: WHICH worker is failing, and at what rate against its
    # own read volume. Never raises — a rail it cannot read comes back
    # `available: false` with a reason, and this endpoint still serves `stats`.
    fleet = await read_failure_rail()
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "worker_pid": _os.getpid(),
        "worker_identity": worker_identity(),
        "scope": (
            "`stats` = this worker process only (see `caveat`); "
            "`fleet` = every worker that has reported to the shared rail"
        ),
        "caveat": (
            "`stats` is in-memory per-process counters. A NONZERO value is real; "
            "a zero is not proof of absence, because this request sampled one "
            "worker of WEB_CONCURRENCY and that worker may be freshly started. "
            "For a fleet-wide reading use `fleet`, and check `fleet.available` "
            "before reading any number inside it."
        ),
        "stats": stats,
        "publish_refused_namespaces": refused,
        "failure_reasons_total": dict(sorted(reasons_total.items())),
        "fleet": fleet,
        "shared_artifact_names": sorted(SHARED_ARTIFACT_NAMES),
        "known_failure_reasons": sorted(CROSS_WORKER_FAILURE_REASONS),
    }


@router.get("/feed-prewarm/last")
async def get_feed_prewarm_last(
    request: Request,
    secret: str = Query(None, description="Admin secret for authorization"),
):
    """Last 120s Discover warm-rail pass (#2430, read-only).

    The rail writes this key with a 6-hour TTL *specifically so it can be read*,
    and until now nothing read it. `/category-precompute/last` hard-codes a
    different key and its report has no feed section at all, so "the host beat
    left the anonymous first paint cold" was not a question production could be
    asked.
    """
    _check_admin_secret(secret, request=request)

    from starlette.concurrency import run_in_threadpool

    from app.tasks.precompute_category_pages import (
        FEED_PREWARM_STATUS_KEY,
        FEED_PREWARM_STATUS_TTL,
    )

    # Off-loop for the reason `/typeahead-warmer/last` is: `get_redis_client()` is
    # bounded at 5s (gotcha #39), and 5s of a blocked single uvicorn event loop
    # under a refreshing dashboard tab is how #1994 happened.
    return await run_in_threadpool(
        _warm_rail_status,
        FEED_PREWARM_STATUS_KEY,
        ttl_s=FEED_PREWARM_STATUS_TTL,
        absent_note=(
            "No report present. The pass is hosted inside the 120s "
            "`precompute-discover-candidate-base` beat on the `background` queue "
            "and writes this key even on failure, so an absent report means the "
            "host beat did not run (or was hard-killed) — not that the warm "
            "succeeded quietly."
        ),
    )


def _live_prewarm_state() -> dict:
    """The live republish rail's status, its SELECTION, and its two kill switches.

    Three reads beyond the status key, and each closes a specific ambiguity that
    the status key alone cannot — every one of them met while trying to grade
    #3233's fix on production:

    * **The kill switches.** `_prewarm_live_feed_shapes` returns `"disabled"`
      BEFORE it writes any report, so a switched-off rail and a beat that never
      ran produce the same absent key. The switch values are therefore read here;
      without them "the fix did not work" and "the rail is off" are one reading.
    * **The live set.** The pass only targets shapes marked live, and that hash is
      written exclusively by a SUCCESSFUL warm (`_record_shape_liveness`). So a
      shape that stops publishing eventually leaves the set and stops being
      selected — the pass then reports `no_live_shapes`, which reads as healthy.
      An empty set beside a live scoreboard is the tell, and it is only visible
      from here.
    * **That set's HEARTBEAT, AND ITS TTL — both, and neither alone.** The set
      carries a reserved `FEED_PREWARM_LIVE_HEARTBEAT_FIELD` written by every
      successful warm. `present` cannot read the key's existence alone: Redis has
      no empty hash, so clearing the last live label deletes the key and a
      healthy quiet night returns `TTL -2` exactly like a rail that has not
      warmed in 300s (CERT-1914's BLOCK — the first version of this endpoint
      reported the two as the same fact). Nor can it read the heartbeat alone: a
      heartbeat on a key that lost its TTL never expires, so it vouches for a
      rail that died a week ago (CERT-1920's BLOCK — the second version did
      exactly that). `present` therefore means ARMED — heartbeat present AND a
      positive TTL — and `deadman` names which of `expired` / `no_expiry` /
      `unreadable_ttl` it fell to, because those three have different remedies.

    Read-only. Four bounded commands, no broadcast, nothing written.
    """
    from app.tasks.precompute_category_pages import (
        FEED_LIVE_PREWARM_ENABLED_KEY,
        FEED_LIVE_PREWARM_STATUS_KEY,
        FEED_PREWARM_ENABLED_KEY,
        FEED_PREWARM_LIVE_HEARTBEAT_FIELD,
        FEED_PREWARM_LIVE_SHAPES_KEY,
        FEED_PREWARM_LIVE_SHAPES_TTL_S,
    )
    from app.utils.feed_cache import FEED_LIVE_REPUBLISH_PERIOD_S

    out = _warm_rail_status(
        FEED_LIVE_PREWARM_STATUS_KEY,
        # The pass runs sub-minute, so its report is stale in seconds, not hours.
        # Reusing the 6h TTL of the other rail would call a dead beat fresh for a
        # quarter of a day.
        #
        # LAT-P182 (#3827): three PERIODS, read from the constant, not the literal `3 * 40`
        # this used to be. That literal was the #2236 two-files arrangement in
        # miniature — the period moved 40s -> 30s and this grader would have gone
        # on calling a rail fresh for 90s of a 60s ceiling while nothing compared
        # them. Three and not one because a single missed fire is not a dead rail.
        ttl_s=3 * int(FEED_LIVE_REPUBLISH_PERIOD_S),
        absent_note=(
            "No report present. The pass writes this key on EVERY tick including "
            "the idle one, so an absent report means the beat did not run in the "
            "last 6h — or a kill switch is off, which returns before the write. "
            "Read `switches` below before concluding the beat is dead."
        ),
    )

    conn, failure = health_reads.client(key=FEED_PREWARM_LIVE_SHAPES_KEY)
    if failure is not None:
        out["selection"] = failure.as_status()
        out["switches"] = failure.as_status()
        return out

    switches = {}
    for name, key in (
        ("warm_rail", FEED_PREWARM_ENABLED_KEY),
        ("live_republish", FEED_LIVE_PREWARM_ENABLED_KEY),
    ):
        read = health_reads.read_text(conn, key)
        # An UNSET switch is ON — the pass only stops on a literal "0". Said here
        # so a reader does not see `missing` and infer the rail is disabled.
        switches[name] = {
            "key": key,
            "value": read.value if read.ok else None,
            "state": (
                "unreadable"
                if read.degraded
                else ("off" if (read.value or "").strip() == "0" else "on")
            ),
            "default_when_unset": "on",
        }
    out["switches"] = switches

    members = health_reads.command(
        FEED_PREWARM_LIVE_SHAPES_KEY, lambda: conn.hgetall(FEED_PREWARM_LIVE_SHAPES_KEY)
    )
    ttl = health_reads.command(
        FEED_PREWARM_LIVE_SHAPES_KEY, lambda: conn.ttl(FEED_PREWARM_LIVE_SHAPES_KEY)
    )
    if members.degraded:
        out["selection"] = members.as_status()
        return out

    def _s(raw):
        return raw.decode() if isinstance(raw, (bytes, bytearray)) else str(raw)

    fields = {_s(k): _s(v) for k, v in (members.value or {}).items()}
    # The heartbeat is not a shape. Popped before the labels are read so it can
    # never be reported as live (CERT-1914 repair).
    heartbeat = fields.pop(FEED_PREWARM_LIVE_HEARTBEAT_FIELD, None)
    labels = sorted(k for k, v in fields.items() if v == "1")
    ttl_left = ttl.value if ttl.ok and isinstance(ttl.value, int) else None

    # `present` IS THE HEARTBEAT, NOT THE KEY'S TTL ALONE. Redis has no empty
    # hash, so when the last live label is cleared the key itself disappears and
    # `ttl` returns -2 — meaning a bare `ttl_left != -2` reports a healthy quiet
    # night as an expired dead-man's switch, which is the exact confusion this
    # endpoint was built to remove (CERT-1914). The heartbeat is written by every
    # successful warm, so its presence says a warmer ran.
    last_warm_at = None
    last_warm_age_s = None
    if heartbeat is not None:
        try:
            last_warm_at = int(heartbeat)
            last_warm_age_s = max(
                0, int(datetime.now(timezone.utc).timestamp()) - last_warm_at
            )
        except (TypeError, ValueError):
            # A malformed heartbeat is still evidence a warmer wrote here, but it
            # cannot be aged. Reported with an unreadable age rather than
            # silently dropped to "absent" — the two have opposite remedies.
            last_warm_at = None

    # ...BUT A HEARTBEAT IS ONLY EVIDENCE WHILE SOMETHING CAN EXPIRE IT
    # (CERT-1920). The heartbeat proves a warm happened; only the TTL bounds WHEN.
    # A hash carrying a heartbeat and TTL -1 never expires, so that heartbeat
    # survives the rail's death and this endpoint would keep answering `present:
    # true` forever — the most expensive possible wrong answer, because it is the
    # confident one. So the switch must be provably ARMED to read as present, and
    # every state in which it cannot be proved armed fails CLOSED.
    #
    # The four states are reported separately rather than folded into the one
    # boolean, because their remedies are opposites: `expired` means go restart
    # the host rail; `no_expiry` means the rail may be fine and the WRITER broke
    # its transaction, and deleting the key is what re-arms it; `unreadable_ttl`
    # means fix Redis before believing anything here. Collapsing diagnoses that
    # share a symptom is the defect this whole endpoint exists to undo.
    if heartbeat is None:
        deadman = "expired"
    elif ttl_left is None:
        deadman = "unreadable_ttl"
    elif ttl_left == -1:
        deadman = "no_expiry"
    elif ttl_left < 1:
        deadman = "expired"
    else:
        deadman = "armed"

    out["selection"] = {
        "key": FEED_PREWARM_LIVE_SHAPES_KEY,
        "live_labels": labels,
        "count": len(labels),
        "ttl_seconds": ttl_left,
        "ttl_configured_s": FEED_PREWARM_LIVE_SHAPES_TTL_S,
        "present": deadman == "armed",
        "deadman": deadman,
        "last_warm_at": last_warm_at,
        "last_warm_age_s": last_warm_age_s,
        "note": (
            "`present` means the dead-man's switch is ARMED: a warm wrote the "
            "heartbeat field AND the key still carries a positive TTL. It reads "
            "the heartbeat rather than the key's existence because clearing the "
            "last live label deletes the hash, so a quiet night would otherwise "
            "be indistinguishable from a dead rail; it also requires the TTL "
            "because a heartbeat on a never-expiring key outlives the rail it "
            "vouches for. `present: true` with `count: 0` is a genuinely quiet "
            "night. `deadman` says which way it failed: `expired` = no warm in "
            f"{FEED_PREWARM_LIVE_SHAPES_TTL_S}s, the host rail is down; "
            "`no_expiry` = the key lost its TTL, so age is untrustworthy — "
            "delete the key to re-arm; `unreadable_ttl` = Redis did not answer."
        ),
    }
    return out


@router.get("/feed-live-prewarm/last")
async def get_feed_live_prewarm_last(
    request: Request,
    secret: str = Query(None, description="Admin secret for authorization"),
):
    """The last live-republish pass, plus what it selected and whether it is on.

    One pass lands per `FEED_LIVE_REPUBLISH_PERIOD_S`; this reads whichever was
    last, so `age_seconds` — not the period — is what says how current it is.

    #2430, riding #3233. `live_labels` and `absent_labels` stay SEPARATE in the
    report — LAT-P112's comment is emphatic that merging them destroys the
    distinction between "this shape is live" and "this shape's mirror was GONE
    and I covered for the host beat", which have different remedies.
    """
    _check_admin_secret(secret, request=request)

    from starlette.concurrency import run_in_threadpool

    return await run_in_threadpool(_live_prewarm_state)


# ---------------------------------------------------------------------------
# Featured market capture ground-truth status
# ---------------------------------------------------------------------------


@router.get("/ground-truth/status")
async def get_ground_truth_status(
    request: Request,
    secret: str = Query(None, description="Admin secret for authorization"),
    days: int = Query(7, description="Number of days to look back"),
    db: AsyncSession = Depends(get_db),
):
    """Show featured-market ground-truth capture health.

    Returns rows per source per day, match rate, and recent captures.
    Advisory signal for Discover ranking review — does not auto-promote.
    """
    _check_admin_secret(secret, request=request)

    from app.utils.featured_market_capture import get_featured_capture_status

    return await get_featured_capture_status(db, days=days)


@router.post("/ground-truth/capture")
async def trigger_ground_truth_capture(
    request: Request,
    secret: str = Query(None, description="Admin secret for authorization"),
    db: AsyncSession = Depends(get_db),
):
    """Manually trigger a featured-market capture for today."""
    _check_admin_secret(secret, request=request)

    from app.utils.featured_market_capture import capture_all_featured

    return await capture_all_featured(db)


@router.post("/calibration-sentinel/run")
async def trigger_calibration_sentinel(
    request: Request,
    secret: str = Query(None, description="Admin secret for authorization"),
    file_issues: bool = Query(True, description="File GitHub issues (False = detect-only)"),
    suppress_known: bool = Query(True, description="Suppress cohorts already covered by a shipped exclusion"),
    inline: bool = Query(False, description="Run inline and return findings (default: enqueue on worker)"),
    db: AsyncSession = Depends(get_db),
):
    """#1054: on-demand run of the Calibration Sentinel.

    Enqueues the weekly detection task, or (inline=True) runs it in-request and
    returns the findings — handy for the backtest rediscovery test
    (?inline=true&file_issues=false&suppress_known=false). Read-only detection;
    never writes market data (gotcha #21)."""
    _check_admin_secret(secret, request=request)

    if inline:
        from app.tasks.calibration_sentinel import _run_calibration_sentinel

        return await _run_calibration_sentinel(
            file_issues=file_issues, suppress_known=suppress_known
        )

    from app.tasks import celery_app

    result = _safe_send_task(
        "app.tasks.calibration_sentinel",
        kwargs={"file_issues": file_issues, "suppress_known": suppress_known},
    )
    return {"status": "enqueued", "task_id": result.id}


async def _sentinel_last_payload(key: str, db=None, *, identity: str | None = None) -> dict:
    """Shared fail-honest read for every cached sentinel ``/last`` rail (#1197).

    Each of these rails used to be a bare ``get_redis_client().get(key)`` plus
    ``json.loads`` — so a dead store, an evicted key and a half-written payload
    were an opaque 500, while ONLY a genuine absence produced the honest
    ``no_run_cached``. The four cases are now distinct:

    * dependency loss (construction or command)  → bounded **503**
    * the store answered and the key is absent   → ``no_run_cached`` (unchanged)
    * bytes that do not decode                   → ``unparseable`` + error class
    * decodes to a non-object                    → ``wrong_shape``

    Queue 298 (#1512) adds the tier that makes those distinctions worth having.
    Typing an unreadable Redis correctly did not put the evidence back — the
    scorecards were being EVICTED from a 49.5/50MB allkeys-lru instance, so a
    healthy nightly beat still read ``no_run_cached`` by morning. When the
    producer has been migrated to the durable substrate, the rail now serves the
    retained verdict with an additive dated ``provenance`` block; ``no_run_cached``
    is reserved for the case where BOTH tiers genuinely have nothing.

    The happy path still returns the sentinel's persisted payload verbatim, so
    every existing consumer of these rails is unaffected.
    """
    # The durable tier is strictly ADDITIVE: if it can serve a trustworthy
    # retained verdict it does (that is the whole point — an evicted key or a
    # dead Redis no longer erases the evidence), and in every other case we fall
    # through to the Queue 294 classification below, unchanged. That keeps a
    # dependency loss a bounded 503 and a genuine absence ``no_run_cached``,
    # rather than trading one blind answer for another.
    if identity is not None and db is not None:
        try:
            from app.services.durable_snapshots import read_sentinel_evidence

            served = await read_sentinel_evidence(db, identity=identity, redis_key=key)
            if served is not None:
                return served
        except Exception:  # noqa: BLE001 — never let the new tier break the rail
            logger.warning(
                "sentinel rail %s: durable read failed, falling back to Redis",
                identity, exc_info=True,
            )

    # Un-migrated families (the Board Sentinel, whose producer is owned by an
    # active sibling edit) and every unservable case keep the Queue 294 behavior.
    read = health_reads.read_json_key(key)
    if read.unavailable:
        raise HTTPException(status_code=503, detail=f"Redis unavailable: {read.error}")
    if read.missing:
        return {"status": "no_run_cached", "key": key}
    if read.status == health_reads.MALFORMED:
        return {
            "status": "unparseable",
            "key": key,
            "error_class": read.error_class,
            "error": read.error,
        }
    if read.status == health_reads.WRONG_SHAPE:
        return {
            "status": "wrong_shape",
            "key": key,
            "error_class": read.error_class,
            "error": read.error,
        }
    return read.value


@router.get("/calibration-sentinel/last")
async def get_calibration_sentinel_last(
    request: Request,
    secret: str = Query(None, description="Admin secret for authorization"),
    backtest: bool = Query(False, description="Read the last backtest run instead of the last live run"),
    db: AsyncSession = Depends(get_db),
):
    """#1054: read the last cached Calibration Sentinel run (findings + filed
    issues). Lets an enqueued worker run be inspected without a web-request scan."""
    _check_admin_secret(secret, request=request, allow_readonly=True)

    key = (
        "bainluck:calibration_sentinel:last_backtest"
        if backtest
        else "bainluck:calibration_sentinel:last"
    )
    identity = "sentinel:calibration:backtest" if backtest else "sentinel:calibration"
    return await _sentinel_last_payload(key, db, identity=identity)


@router.post("/flow-sentinel/run")
async def trigger_flow_sentinel(
    request: Request,
    secret: str = Query(None, description="Admin secret for authorization"),
    file_issues: bool = Query(True, description="File GitHub issues (False = detect-only)"),
    canary: bool = Query(False, description="Append a synthetic missing gold entity to prove filing works"),
    inline: bool = Query(False, description="Run inline and return the scorecard (default: enqueue on worker)"),
):
    """#1078: on-demand run of the Flow Sentinel.

    Enqueues the daily acceptance task, or (inline=True) runs it in-request and
    returns the scorecard — handy for verification
    (?inline=true&file_issues=false) and the canary proof
    (?inline=true&canary=true&file_issues=false). Read-only against production;
    the sentinel files work, it never writes data."""
    _check_admin_secret(secret, request=request)

    if inline:
        from app.tasks.flow_sentinel import _run_flow_sentinel

        return await _run_flow_sentinel(file_issues=file_issues, canary=canary)

    from app.tasks import celery_app

    result = _safe_send_task(
        "app.tasks.flow_sentinel",
        kwargs={"file_issues": file_issues, "canary": canary},
    )
    return {"status": "enqueued", "task_id": result.id}


@router.get("/flow-sentinel/last")
async def get_flow_sentinel_last(
    request: Request,
    secret: str = Query(None, description="Admin secret for authorization"),
    db: AsyncSession = Depends(get_db),
):
    """#1078: read the last cached Flow Sentinel run (scorecard + filed issues).
    Lets an enqueued worker run be inspected without re-running the flows, and is
    the persisted scorecard the cockpit can tile later."""
    _check_admin_secret(secret, request=request, allow_readonly=True)

    return await _sentinel_last_payload(
        "bainluck:flow_sentinel:last", db, identity="sentinel:flow"
    )


@router.get("/mlb-schedule-coverage")
async def get_mlb_schedule_coverage(
    request: Request,
    secret: str = Query(None, description="Admin secret for authorization"),
    date: str = Query(None, description="YYYY-MM-DD (default today UTC)"),
):
    """#1201: the MLB schedule-diff sentinel check — every official MLB game that
    day should map to exactly one of our events. Reconciles statsapi's official
    schedule against our events and returns typed transitions (missing_event,
    duplicate_events, premature_settle, postponed). Read-only; fails soft when
    statsapi is unreachable (skipped, never a false RED)."""
    _check_admin_secret(secret, request=request)

    from app.tasks.schedule_coverage import run_mlb_schedule_coverage

    return await run_mlb_schedule_coverage(date=date)


@router.post("/grid-sentinel/run")
async def trigger_grid_sentinel(
    request: Request,
    secret: str = Query(None, description="Admin secret for authorization"),
    file_issues: bool = Query(True, description="File GitHub issues (False = detect-only)"),
    inline: bool = Query(False, description="Run inline and return the scorecard (default: enqueue on worker)"),
):
    """Queue #196: on-demand run of the Grid Sentinel.

    Enqueues the daily grid-reliability task, or (inline=True) runs it in-request
    and returns the verdict scorecard — handy for verification
    (?inline=true&file_issues=false). Classifies every finding against the
    season-window artifact registry so RED means REAL. Read-only against
    production + DB; never writes market data (gotcha #21)."""
    _check_admin_secret(secret, request=request)

    if inline:
        from app.tasks.grid_sentinel import _run_grid_sentinel

        return await _run_grid_sentinel(file_issues=file_issues)

    from app.tasks import celery_app

    result = _safe_send_task(
        "app.tasks.grid_sentinel",
        kwargs={"file_issues": file_issues},
    )
    return {"status": "enqueued", "task_id": result.id}


@router.get("/grid-sentinel/last")
async def get_grid_sentinel_last(
    request: Request,
    secret: str = Query(None, description="Admin secret for authorization"),
    db: AsyncSession = Depends(get_db),
):
    """Queue #196: read the last cached Grid Sentinel run (verdict scorecard +
    filed issues). Lets an enqueued worker run be inspected without re-running,
    and is the persisted scorecard the cockpit grid tile consumes."""
    _check_admin_secret(secret, request=request, allow_readonly=True)

    return await _sentinel_last_payload(
        "bainluck:grid_sentinel:last", db, identity="sentinel:grid"
    )


@router.post("/schedule-sentinel/run")
async def trigger_schedule_sentinel(
    request: Request,
    secret: str = Query(None, description="Admin secret for authorization"),
    file_issues: bool = Query(True, description="File GitHub issues (False = detect-only)"),
    leagues: str = Query(None, description="Comma-separated league slugs (default: all registered)"),
    inline: bool = Query(False, description="Run inline and return the scorecard (default: enqueue on worker)"),
):
    """#1796 (Queue 342): on-demand run of the Schedule Sentinel — the
    COMPLETENESS check.

    Every other check verifies that what exists renders; this one reconciles our
    per-league game set against an AUTHORITATIVE external schedule (MLB Stats API
    / ESPN) over a rolling yesterday/today/tomorrow window, so a game that was
    never created stops being invisible. Reports MISSING / EXTRA / DUPLICATE /
    MISATTACHED (FK-dereferenced) / SCORE DISAGREEMENT, classified REAL vs
    EXPLAINED vs WATCH so RED means REAL. Coverage is reported as "N of M leagues
    have a truth source" — an uncovered league is NOT COVERED, never green.
    ``?inline=true&file_issues=false`` is the verification form. Read-only against
    production + DB; never writes market data (gotcha #21)."""
    _check_admin_secret(secret, request=request)

    league_list = (
        [s.strip() for s in leagues.split(",") if s.strip()] if leagues else None
    )

    if inline:
        from app.tasks.schedule_sentinel import _run_schedule_sentinel

        return await _run_schedule_sentinel(
            file_issues=file_issues, leagues=league_list
        )

    result = _safe_send_task(
        "app.tasks.schedule_sentinel",
        kwargs={"file_issues": file_issues, "leagues": league_list},
    )
    return {"status": "enqueued", "task_id": result.id}


@router.get("/schedule-sentinel/last")
async def get_schedule_sentinel_last(
    request: Request,
    secret: str = Query(None, description="Admin secret for authorization"),
    db: AsyncSession = Depends(get_db),
):
    """#1796 (Queue 342): read the last cached Schedule Sentinel run (verdict
    scorecard + coverage label + filed issues). Lets an enqueued worker run be
    inspected without re-running, and is the persisted scorecard the cockpit
    schedule-completeness tile consumes."""
    _check_admin_secret(secret, request=request, allow_readonly=True)

    return await _sentinel_last_payload(
        "bainluck:schedule_sentinel:last", db, identity="sentinel:schedule"
    )


@router.post("/grid-register-sentinel/run")
async def trigger_grid_register_sentinel(
    request: Request,
    secret: str = Query(None, description="Admin secret for authorization"),
    apply: bool = Query(False, description="Publish validated register versions (default: dry-run/diff only)"),
    file_issues: bool = Query(True, description="File GitHub issues (False = detect-only)"),
    inline: bool = Query(False, description="Run inline and return the scorecard (default: enqueue on worker)"),
):
    """Queue #295: on-demand run of the Grid Register Sentinel.

    Diffs each committed grid register against current source inventory.
    Defaults to ``apply=false`` — it reports the diff and any proposed version
    without publishing, which is the intended way to inspect drift
    (?inline=true&file_issues=false). Ambiguous drift is never applied.
    Identity only; never writes market data (gotcha #21)."""
    _check_admin_secret(secret, request=request)

    if inline:
        from app.tasks.grid_register_sentinel import _run_grid_register_sentinel

        return await _run_grid_register_sentinel(apply=apply, file_issues=file_issues)

    result = _safe_send_task(
        "app.tasks.grid_register_sentinel",
        kwargs={"apply": apply, "file_issues": file_issues},
    )
    return {"status": "enqueued", "task_id": result.id}


@router.get("/grid-register-sentinel/last")
async def get_grid_register_sentinel_last(
    request: Request,
    secret: str = Query(None, description="Admin secret for authorization"),
    db: AsyncSession = Depends(get_db),
):
    """Queue #295: read the last cached Grid Register Sentinel run — per-league
    register version, age, missing/settled/live counts, drift and ambiguity
    counts, and any failure cause."""
    _check_admin_secret(secret, request=request)

    return await _sentinel_last_payload(
        "bainluck:grid_register_sentinel:last", db, identity="sentinel:grid-register"
    )


@router.get("/grid-register/proposal")
async def get_grid_register_proposal(
    request: Request,
    league: str = Query(..., description="League slug, e.g. nba/nhl/mlb/nfl"),
    secret: str = Query(None, description="Admin secret for authorization"),
    include_entries: bool = Query(True, description="Include the full proposed register body"),
    db: AsyncSession = Depends(get_db),
):
    """Queue #296: read-only grid-register proposal for pre-commit review.

    Register files are committed to the repo, but they can only be *generated*
    against production inventory — there is no local DATABASE_URL, which is why
    Queue 295 shipped the generator with no register alongside it. This rail runs
    the SAME shared observation path as ``scripts/generate_grid_register.py`` and
    the daily sentinel (``generate_register``), then returns the proposed
    register, every unresolved ambiguity, and the validator's findings, so the
    file can be reviewed by a human and committed by hand.

    Strictly read-only: it writes no register file and touches no market data
    (gotcha #21). A proposal that fails validation comes back with its findings
    and ``publishable: false`` — it is never presented as ready to commit.
    """
    _check_admin_secret(secret, request=request)

    from app.config.league_configs import get_all_league_slugs, get_league_config
    from app.services.grid_register_source import generate_register
    from app.utils.grid_register import build_contract, register_filename, validate_register

    config = get_league_config(league)
    if not config:
        raise HTTPException(
            status_code=404,
            detail=f"unknown league {league!r}; have {sorted(get_all_league_slugs())}",
        )

    register, unresolved = await generate_register(db, config)

    contract = build_contract({
        config.slug: {
            "season": config.season_pattern,
            "stages": [c.key for c in config.columns],
        },
    })
    findings = validate_register(register, contract)

    status_counts: dict[str, int] = {}
    for entry in register["entries"]:
        status_counts[entry["status"]] = status_counts.get(entry["status"], 0) + 1
    reasons: dict[str, int] = {}
    for row in unresolved:
        reasons[row["reason"]] = reasons.get(row["reason"], 0) + 1

    return {
        "league": config.slug,
        "season": config.season_pattern,
        "filename": register_filename(config.slug, config.season_pattern),
        "entries_total": len(register["entries"]),
        "status_counts": dict(sorted(status_counts.items())),
        "unresolved_total": len(unresolved),
        "unresolved_reasons": dict(sorted(reasons.items())),
        "findings": findings,
        "publishable": not findings,
        "register": register if include_entries else None,
        "unresolved": unresolved,
    }


@router.post("/board-sentinel/run")
async def trigger_board_sentinel(
    request: Request,
    secret: str = Query(None, description="Admin secret for authorization"),
    file_issues: bool = Query(True, description="File/close GitHub issues (False = detect-only)"),
    inline: bool = Query(False, description="Run inline and return the verdict (default: enqueue on worker)"),
):
    """Queue #258: on-demand run of the Board Sentinel.

    Enqueues the daily board-hygiene task, or (inline=True) runs it in-request and
    returns the verdict scorecard — handy for verification
    (?inline=true&file_issues=false). Classifies board-hygiene findings as REAL vs
    UNKNOWN (API/auth inability is never GREEN); files ONE deduped board-cleanup
    issue on RED and closes it on GREEN via the shared filing rail. Read-only
    against GitHub — never bulk-mutates the board (Ops owns the one-time cleanup)."""
    _check_admin_secret(secret, request=request)

    if inline:
        from app.tasks.board_sentinel import _run_board_sentinel

        return await _run_board_sentinel(file_issues=file_issues)

    result = _safe_send_task(
        "app.tasks.board_sentinel",
        kwargs={"file_issues": file_issues},
    )
    return {"status": "enqueued", "task_id": result.id}


@router.get("/board-sentinel/last")
async def get_board_sentinel_last(
    request: Request,
    secret: str = Query(None, description="Admin secret for authorization"),
):
    """Queue #258: read the last cached Board Sentinel run (verdict + counts +
    offenders). Lets an enqueued worker run be inspected without re-running, and is
    the persisted verdict the cockpit board tile consumes."""
    _check_admin_secret(secret, request=request, allow_readonly=True)

    # Not yet migrated to the durable substrate: the Board Sentinel producer is
    # owned by an active sibling edit and is excluded from Queue 298. This rail
    # keeps the Queue 294 typed-Redis behavior until that lands.
    return await _sentinel_last_payload("bainluck:board_sentinel:last")


@router.post("/horizon-sentinel/run")
async def trigger_horizon_sentinel(
    request: Request,
    secret: str = Query(None, description="Admin secret for authorization"),
    file_issues: bool = Query(True, description="File GitHub issues (False = detect-only)"),
    inline: bool = Query(False, description="Run inline and return the scorecard (default: enqueue on worker)"),
):
    """Queue #223: on-demand run of the Horizon Sentinel.

    Enqueues the daily marquee-event early-warning task, or (inline=True) runs it
    in-request and returns the scorecard — handy for verification
    (?inline=true&file_issues=false). Reads THE HORIZON CALENDAR
    (app/config/majors_calendar.yaml) and escalates each major as it nears (T-30 /
    T-14 / T-7 / in-progress-without-page = P0). Read-only against production; the
    sentinel files work, it never writes data."""
    _check_admin_secret(secret, request=request)

    if inline:
        from app.tasks.horizon_sentinel import _run_horizon_sentinel

        return await _run_horizon_sentinel(file_issues=file_issues)

    from app.tasks import celery_app

    result = _safe_send_task(
        "app.tasks.horizon_sentinel",
        kwargs={"file_issues": file_issues},
    )
    return {"status": "enqueued", "task_id": result.id}


@router.get("/horizon-sentinel/last")
async def get_horizon_sentinel_last(
    request: Request,
    secret: str = Query(None, description="Admin secret for authorization"),
    db: AsyncSession = Depends(get_db),
):
    """Queue #223: read the last cached Horizon Sentinel run (scorecard + filed
    issues). Lets an enqueued worker run be inspected without re-running the
    calendar walk."""
    _check_admin_secret(secret, request=request, allow_readonly=True)

    return await _sentinel_last_payload(
        "bainluck:horizon_sentinel:last", db, identity="sentinel:horizon"
    )


# ---------------------------------------------------------------------------
# Ops snapshot (#237 Item 1) — one compact digest for ops rounds / Item-0 reads
# ---------------------------------------------------------------------------

_OPS_SNAPSHOT_CACHE: dict = {"at": 0.0, "data": None, "cycle": None}
_OPS_SNAPSHOT_TTL = 300  # 5 min


def _ops_derivation_cycle() -> str | None:
    """Identity of the Sentry billing cycle the snapshot's numbers were derived
    under, or ``None`` when it cannot be established.

    A time-boxed cache is a claim that nothing in the payload can change faster
    than the box. That is false for every cycle-derived field the snapshot
    carries — ``sentry_filter.ceiling_per_day`` above all, which is one cycle of
    declared need and therefore steps at the boundary
    (``BILLING_CYCLE_RESET_DAY``). The cache must know which cycle it computed
    under, so this travels WITH the payload rather than being re-derived beside
    it. Same shape as ``C-CERT-SENTRY-R4``'s finding, one level up: there the
    display and the enforcement each derived the ceiling honestly and drifted
    apart; here the cache freezes the display while the enforcement steps.
    """
    try:
        from app.utils import sentry_budget

        return sentry_budget.cycle_key()
    except Exception:  # noqa: BLE001
        return None


def _ops_compact(payload) -> dict:
    """Compact a cached sentinel/warm payload down to an ops digest: keep scalar
    top-level fields (incl. ``generated_at``) verbatim and replace list values with
    a ``<key>_count``. Nested dicts are dropped to stay small. Robust to whatever
    schema each source persists.

    A non-dict payload means the key was READ and held nothing usable — callers
    that could not read the key at all must use the read's own status object
    (``RedisRead.as_status()``) instead, so an outage never lands here."""
    if not isinstance(payload, dict):
        return {"status": "no_run_cached"}
    out: dict = {}
    for k, v in payload.items():
        if v is None or isinstance(v, (str, int, float, bool)):
            out[k] = v
        elif isinstance(v, list):
            out[f"{k}_count"] = len(v)
    return out


@router.get("/ops-snapshot")
async def get_ops_snapshot(
    request: Request,
    secret: str = Query(None, description="Admin secret for authorization"),
    fresh: bool = Query(False, description="Bypass the 5-min cache and recompute"),
):
    """#237 Item 1: ONE compact JSON digest of production health so an ops round or
    an Item-0 read is 1-2 calls instead of ~20. Composes only WARM sources (Redis
    keys + task-metrics + quota); it never recomputes the ~25s link-rate/matured
    queries and never calls Sentry live (the sentry field is served from the cached
    ``sentry_snapshot`` beat). Every field is independently guarded — a cold cache
    or Redis hiccup degrades that one field to a status object instead of 500ing the
    whole snapshot. 5-min in-process cache (``fresh=true`` to bypass).

    C102 fix: "guarded" used to mean "swallowed". Every read now carries its own
    classified status, so a Redis outage reads as ``unavailable`` with a cause
    rather than borrowing the vocabulary of a cold cache (``no_data`` /
    ``no_run_cached``) or a genuine zero. The envelope reports ``completeness``,
    and a degraded snapshot is cached only with that provenance attached — it can
    no longer masquerade as an ordinary cold beat for five minutes.
    """
    _check_admin_secret(secret, request=request, allow_readonly=True)

    import time as _time

    now = _time.time()
    cycle = _ops_derivation_cycle()
    if not fresh and _OPS_SNAPSHOT_CACHE["data"] is not None:
        age = now - _OPS_SNAPSHOT_CACHE["at"]
        cached_cycle = _OPS_SNAPSHOT_CACHE["cycle"]
        # The TTL is NOT the only thing that expires this payload. A billing-cycle
        # boundary re-derives the discard ceiling live (``discard_ceiling_reading``
        # memoises on the cycle, not on a clock), so a cache keyed only on age
        # exports the PRE-boundary ceiling for up to five minutes after the
        # enforcement has already stepped — the reader sees a breach the filter
        # does not, or the reverse. The cycle is therefore part of the cache key.
        #
        # Fails CLOSED: an underivable cycle on either side (``None``) recomputes
        # rather than serving. The recompute reads only warm sources, so the cost
        # of being wrong in this direction is latency; the cost in the other
        # direction is a wrong number wearing a fresh timestamp.
        if age < _OPS_SNAPSHOT_TTL and cycle is not None and cached_cycle == cycle:
            cached = dict(_OPS_SNAPSHOT_CACHE["data"])
            cached["cache"] = "hit"
            # Explicit cache provenance: `generated_at` is preserved (it is the
            # compute stamp, not the read stamp), and the age of the thing being
            # served is stated rather than inferred.
            cached["cache_age_s"] = round(age, 1)
            cached["cache_source"] = "in_process"
            cached["cache_ttl_s"] = _OPS_SNAPSHOT_TTL
            cached["derivation_cycle"] = cached_cycle
            return cached

    from app.tasks.redis_state import (
        get_all_task_metrics,
        get_odds_api_quota,
        get_task_metrics,
    )

    reads: dict[str, health_reads.RedisRead] = {}
    r, client_failure = health_reads.client(key="ops-snapshot")

    def _read(field: str, key: str) -> health_reads.RedisRead:
        """One classified warm read, recorded for the completeness rollup."""
        if r is None:
            failed = health_reads.RedisRead(
                status=health_reads.UNAVAILABLE,
                key=key,
                error_class=client_failure.error_class,
                error=client_failure.error,
            )
            reads[field] = failed
            return failed
        read = health_reads.read_json(r, key)
        reads[field] = read
        return read

    def _compact_field(field: str, key: str) -> dict:
        """``_ops_compact`` for a readable key; a status object for one we could
        not read. The two must never collapse into the same shape."""
        read = _read(field, key)
        if read.degraded:
            return read.as_status()
        if read.missing:
            return {"status": "no_data", "source": key}
        return _ops_compact(read.value)

    def _metric_subset(label):
        try:
            m = get_task_metrics(label) or {}
            return {
                "successes_24h": m.get("successes_24h"),
                "failures_24h": m.get("failures_24h"),
                "consecutive_failures": m.get("consecutive_failures"),
                "health": m.get("health"),
                "last_result_summary": m.get("last_result_summary"),
            }
        except Exception as exc:  # noqa: BLE001
            return {
                "status": "error",
                "error_class": exc.__class__.__name__,
                "error": health_reads.redact(exc),
            }

    snapshot: dict = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "cache": "miss",
        "cache_source": "computed",
        "cache_age_s": 0.0,
    }

    # 1. Link rate + matured linkage (warm Redis keys — never recompute).
    lr_read = _read("link_rate", "bainluck:admin:link_rate")
    if lr_read.degraded:
        snapshot["link_rate"] = lr_read.as_status()
    elif lr_read.missing:
        snapshot["link_rate"] = {"status": "no_data", "source": lr_read.key}
    else:
        snapshot["link_rate"] = {
            "overall": lr_read.value.get("overall"),
            "generated_at": lr_read.value.get("generated_at"),
            "age_seconds": health_reads.payload_age_seconds(lr_read.value),
        }
    snapshot["matured_linkage"] = _compact_field(
        "matured_linkage", "bainluck:admin:matured_linkage"
    )

    # 2. Coverage poll counts.
    snapshot["coverage"] = {
        "poll_kalshi": _metric_subset("poll_kalshi"),
        "poll_polymarket": _metric_subset("poll_polymarket"),
    }

    # 3. Cal-beat health.
    snapshot["cal_beat"] = _metric_subset("calibration_prices")

    # 4. Time-horizon state (calibration time-horizon precompute).
    snapshot["time_horizon"] = _compact_field(
        "time_horizon", "bainluck:calibration:time_horizon"
    )

    # 5. The three sentinel verdicts (+ generated_at, via _ops_compact).
    snapshot["sentinels"] = {
        "flow": _compact_field("sentinel_flow", "bainluck:flow_sentinel:last"),
        "calibration": _compact_field(
            "sentinel_calibration", "bainluck:calibration_sentinel:last"
        ),
        "grid": _compact_field("sentinel_grid", "bainluck:grid_sentinel:last"),
    }

    # 6. Quota.
    try:
        snapshot["quota"] = get_odds_api_quota()
    except Exception as exc:  # noqa: BLE001
        snapshot["quota"] = {
            "status": "error",
            "error_class": exc.__class__.__name__,
            "error": health_reads.redact(exc),
        }

    # 7. Top Sentry 24h (cached beat — never a live Sentry call here).
    # #1501: the Sentry rail is already dark when its quota is exhausted; making
    # "no token", "beat never ran", and "cannot read Redis" the same `no_data`
    # compounded that. They stay separate.
    sentry_read = _read("sentry", "bainluck:sentry:top_24h")
    if sentry_read.degraded:
        snapshot["sentry"] = sentry_read.as_status()
    elif sentry_read.missing:
        snapshot["sentry"] = {"status": "no_data", "source": sentry_read.key}
    else:
        snapshot["sentry"] = sentry_read.value

    # 7b. What our own before_send DESTROYED, and the budget it spent (#1894).
    # The `sentry` field above reports what Sentry ACCEPTED — which is zero
    # whenever the quota is gone, and was zero for 14 days while ~19k events/day
    # were being eaten one layer earlier by our own filter. Acceptance and
    # discard are different facts and neither implies the other, so they are
    # reported side by side. Alex, 2026-08-17: "a discard counter nobody can
    # read is the same defect one level up."
    #
    # The cycle is sampled HERE, immediately before the census, not at store
    # time: if the boundary crosses during the rest of the build, the stored key
    # is the OLD one and the next read mismatches and recomputes. Sampling it
    # later would stamp the NEW cycle onto a pre-boundary ceiling, which is the
    # defect wearing the fix's label.
    derivation_cycle = _ops_derivation_cycle()
    try:
        from app.utils.sentry_filter import filter_discard_census

        snapshot["sentry_filter"] = filter_discard_census()
    except Exception as exc:  # noqa: BLE001
        snapshot["sentry_filter"] = {
            "status": "error",
            "error_class": exc.__class__.__name__,
            "error": health_reads.redact(exc),
            "over_ceiling": None,
        }

    # 8. Celery / queue health.
    depths: dict = {}
    for q in ("background", "realtime", "heavy"):
        if r is None:
            depths[q] = None
            continue
        depth = health_reads.command(q, lambda queue=q: r.llen(queue))
        # A depth we could not read is NOT a depth of zero and not a plain null:
        # it says so.
        depths[q] = depth.value if depth.ok else depth.as_status()
    try:
        health_counts: dict = {}
        for m in get_all_task_metrics() or []:
            h = m.get("health") or "unknown"
            health_counts[h] = health_counts.get(h, 0) + 1
        snapshot["celery"] = {"queue_depths": depths, "task_health": health_counts}
    except Exception as exc:  # noqa: BLE001
        snapshot["celery"] = {
            "status": "error",
            "error_class": exc.__class__.__name__,
            "error": health_reads.redact(exc),
            "queue_depths": depths,
        }

    # 8b. The SOUND hard-kill instrument, finally given a reader (LAT-P067).
    #
    # There are two hard-kill counters in this tree and only one of them works:
    #
    #   * `task-metrics.hard_kills_24h` is `starts - terminals` derived from
    #     `_tracked_run`'s counters — a helper the TASK BODY elects to call. A
    #     child killed before it reaches that helper records no start and is
    #     invisible, and **30 of 117 beat-scheduled tasks never call it at all**.
    #     `redis_state` says so in its own comment: "a compensating instrument
    #     that starts below the failure boundary is not a compensating
    #     instrument."
    #   * `get_hard_kill_census()` is written from celery's `task_prerun` /
    #     `task_postrun` signals, which fire for every execution of every task
    #     with no cooperation from any task body. It is correct, and it is
    #     covered by `tests/test_task_lifecycle_hard_kills_1501.py`.
    #
    # The second had **ZERO production consumers** — built by #1501 item 2 for
    # exactly this reason, tested, and then unreadable from outside. Eight
    # latency windows have now been owed a `hard_kills_24h` read that the
    # working instrument could have answered all along. That is Alex's own rule
    # from the `sentry_filter` block twelve lines up, applied to its neighbour:
    # **"a discard counter nobody can read is the same defect one level up."**
    #
    # `window_s` rides along deliberately (LAT-P024): a count handed over
    # without the window that makes it a rate is not a measurement.
    try:
        from app.tasks.redis_state import get_hard_kill_census

        census = get_hard_kill_census()
        deaths = {name: row for name, row in census.items() if row.get("hard_kills")}
        snapshot["hard_kills"] = {
            "tasks_observed": len(census),
            "tasks_with_kills": len(deaths),
            "total_hard_kills": sum(row["hard_kills"] for row in deaths.values()),
            # Only the offenders, biggest first. The full census is ~117 rows and
            # a snapshot nobody scrolls to the bottom of is a snapshot nobody
            # reads; the zero rows are the uninteresting ones by construction.
            "by_task": dict(
                sorted(deaths.items(), key=lambda kv: kv[1]["hard_kills"], reverse=True)[:20]
            ),
        }
    except Exception as exc:  # noqa: BLE001
        snapshot["hard_kills"] = {
            "status": "error",
            "error_class": exc.__class__.__name__,
            "error": health_reads.redact(exc),
        }

    # 8c. The `turbo_collapse` pair's budget derivation (LAT-P069, #1609/#224).
    #
    # These two are the largest instrumented occupants of the 2-slot `background`
    # pool and they carry `soft_time_limit=3600` each — on their declared
    # schedule (`:30` and `:45` of the same hours) a long pair can hold BOTH
    # slots for an hour.
    #
    # This block exists because of ruling 086, which this lane banked: **a
    # working gauge nobody reads is the same as no gauge.** Shipping a
    # derivation with no reader would be the identical defect one level up. What
    # it renders today is `could_not_measure` for both tasks, and that is the
    # honest state, not a gap: the instrumentation that produces
    # `recent_durations_ms` for these two rides `program/latency-61` and is not
    # deployed yet. Per ruling 075's second clause the refusal is rendered as a
    # refusal, carrying the measured floor and the sample count that produced
    # it, and NEVER as a default number.
    try:
        from app.tasks.redis_state import get_task_metrics
        from app.utils.turbo_collapse_budget import WIRED_SOFT_TIME_LIMIT_S, derive_all

        snapshot["turbo_collapse_budget"] = derive_all(
            {task: (get_task_metrics(task) or {}) for task in WIRED_SOFT_TIME_LIMIT_S}
        )
    except Exception as exc:  # noqa: BLE001
        snapshot["turbo_collapse_budget"] = {
            "status": "error",
            "error_class": exc.__class__.__name__,
            "error": health_reads.redact(exc),
        }

    snapshot["completeness"] = health_reads.completeness(reads)
    # Travels with the payload so a reader can tell WHICH cycle produced
    # `sentry_filter.ceiling_per_day` — the number is otherwise indistinguishable
    # from the same number derived under a different cycle length or quota.
    snapshot["derivation_cycle"] = derivation_cycle

    _OPS_SNAPSHOT_CACHE["at"] = now
    _OPS_SNAPSHOT_CACHE["data"] = snapshot
    _OPS_SNAPSHOT_CACHE["cycle"] = derivation_cycle
    return snapshot


@router.post("/settled-concept-sentinel/run")
async def trigger_settled_concept_sentinel(
    request: Request,
    secret: str = Query(None, description="Admin secret for authorization"),
    file_issues: bool = Query(True, description="File GitHub issues (False = detect-only)"),
    inline: bool = Query(False, description="Run inline and return the scorecard (default: enqueue on worker)"),
    concept_key: str = Query(None, description="Check ONE specific concept key (overrides calendar target selection)"),
):
    """Queue #226: on-demand run of the Settled-Concept Sentinel.

    Enqueues the daily settled-contract check, or (inline=True) runs it in-request
    and returns the scorecard — handy for verification
    (?inline=true&file_issues=false&concept_key=event:golf:the-open-championship).
    Reads the LIVE event-concept surface for every recently-settled marquee
    concept (or the single ``concept_key`` given) and asserts champion hero /
    field membership / evolution resolves / round resolution, classifying REAL vs
    EXPLAINED. Read-only against production; the sentinel files work, never data."""
    _check_admin_secret(secret, request=request)

    keys = [concept_key] if concept_key else None
    if inline:
        from app.tasks.settled_concept_sentinel import _run_settled_concept_sentinel

        return await _run_settled_concept_sentinel(file_issues=file_issues, concept_keys=keys)

    from app.tasks import celery_app

    result = _safe_send_task(
        "app.tasks.settled_concept_sentinel",
        kwargs={"file_issues": file_issues},
    )
    return {"status": "enqueued", "task_id": result.id}


@router.get("/settled-concept-sentinel/last")
async def get_settled_concept_sentinel_last(
    request: Request,
    secret: str = Query(None, description="Admin secret for authorization"),
    db: AsyncSession = Depends(get_db),
):
    """Queue #226: read the last cached Settled-Concept Sentinel run (scorecard +
    filed issues) without re-running the checks."""
    _check_admin_secret(secret, request=request, allow_readonly=True)

    return await _sentinel_last_payload(
        "bainluck:settled_concept_sentinel:last", db, identity="sentinel:settled-concept"
    )


# ---------------------------------------------------------------------------
# Pairwise Discover Card Preference Labeling
# ---------------------------------------------------------------------------


class PairwiseLabelBody(BaseModel):
    card_a_market_id: int
    card_b_market_id: int
    card_a_score: Optional[float] = None
    card_b_score: Optional[float] = None
    choice: str = Field(..., pattern=r"^(a|b|both|neither|skip)$")
    reviewer: str
    pair_id: Optional[str] = None
    pair_strategy: Optional[str] = None
    surface: Optional[str] = None
    batch_id: Optional[str] = None
    confidence: Optional[str] = None
    ranking_error: Optional[bool] = None
    notes: Optional[str] = None
    card_a_snapshot: Optional[dict] = None
    card_b_snapshot: Optional[dict] = None


@router.get("/pairwise/next")
async def pairwise_next(
    request: Request,
    secret: str = Query(None, description="Admin secret for authorization"),
    db: AsyncSession = Depends(get_db),
):
    """Serve a pair of Discover cards for pairwise preference labeling.

    Picks two open FuturesMarket rows from different score tiers
    (one from top third, one from bottom third of available markets)
    to maximize information value of each comparison.
    """
    _check_admin_secret(secret, request=request)

    from app.models.models import DiscoverPairwiseLabel

    # Query 50 random open markets with outcomes and enrichment data
    result = await db.execute(
        select(FuturesMarket)
        .options(selectinload(FuturesMarket.outcomes))
        .where(
            FuturesMarket.status == "open",
            FuturesMarket.hook_description.isnot(None),
        )
        .order_by(func.random())
        .limit(50)
    )
    markets = list(result.scalars().all())

    if len(markets) < 2:
        # Fall back: try without hook_description requirement
        result = await db.execute(
            select(FuturesMarket)
            .options(selectinload(FuturesMarket.outcomes))
            .where(FuturesMarket.status == "open")
            .order_by(func.random())
            .limit(50)
        )
        markets = list(result.scalars().all())

    if len(markets) < 2:
        raise HTTPException(
            status_code=404,
            detail="Not enough open markets for comparison",
        )

    # Score each market based on available signals
    scored = []
    for m in markets:
        score = 0.0
        # Volume signal
        if m.volume_24h and m.volume_24h > 0:
            score += min(m.volume_24h / 1000, 30)
        # Movement signal
        if m.max_movement_24h:
            score += float(m.max_movement_24h) * 100
        # Enrichment bonus
        if m.hook_description:
            score += 10
        if m.image_url:
            score += 5
        # Outcome count bonus (multi-outcome markets are richer)
        outcome_count = len(m.outcomes) if m.outcomes else 0
        if outcome_count > 2:
            score += 5
        scored.append((m, score))

    # Sort by score and pick from different tiers
    scored.sort(key=lambda x: x[1], reverse=True)
    third = max(1, len(scored) // 3)

    import random as rng

    card_a_market, card_a_score = rng.choice(scored[:third])
    # Pick card_b from bottom third, ensuring it differs from card_a
    bottom_pool = [(m, s) for m, s in scored[-third:] if m.id != card_a_market.id]
    if not bottom_pool:
        bottom_pool = [(m, s) for m, s in scored if m.id != card_a_market.id]
    card_b_market, card_b_score = rng.choice(bottom_pool)

    def _market_to_card(m: FuturesMarket, score: float) -> dict:
        outcomes_list = []
        if m.outcomes:
            # Sort by probability descending, take top 3
            sorted_outcomes = sorted(
                m.outcomes,
                key=lambda o: float(o.current_probability or 0),
                reverse=True,
            )
            for o in sorted_outcomes[:3]:
                outcomes_list.append(
                    {
                        "name": o.name,
                        "probability": (
                            float(o.current_probability)
                            if o.current_probability is not None
                            else None
                        ),
                    }
                )
        return {
            "market_id": m.id,
            "name": m.name,
            "category": m.llm_sport_category or m.category,
            "probability": (
                float(m.outcomes[0].current_probability)
                if m.outcomes and m.outcomes[0].current_probability is not None
                else None
            ),
            "image_url": m.image_url,
            "hook_description": m.hook_description,
            "outcomes": outcomes_list,
            "score": round(score, 2),
        }

    # Random pair_id for tracking
    import uuid as _uuid

    pair_id = str(_uuid.uuid4())[:12]

    return {
        "card_a": _market_to_card(card_a_market, card_a_score),
        "card_b": _market_to_card(card_b_market, card_b_score),
        "pair_id": pair_id,
    }


@router.post("/pairwise/label")
async def pairwise_label(
    request: Request,
    secret: str = Query(None, description="Admin secret for authorization"),
    body: PairwiseLabelBody = Body(...),
    db: AsyncSession = Depends(get_db),
):
    """Record a pairwise preference label."""
    _check_admin_secret(secret, request=request)

    from app.models.models import DiscoverPairwiseLabel

    label = DiscoverPairwiseLabel(
        reviewer=body.reviewer,
        card_a_market_id=body.card_a_market_id,
        card_b_market_id=body.card_b_market_id,
        card_a_score=body.card_a_score,
        card_b_score=body.card_b_score,
        choice=body.choice,
        pair_id=body.pair_id,
        pair_strategy=body.pair_strategy,
        surface=body.surface,
        batch_id=body.batch_id,
        confidence=body.confidence,
        ranking_error=body.ranking_error,
        notes=body.notes,
        card_a_snapshot=body.card_a_snapshot,
        card_b_snapshot=body.card_b_snapshot,
    )
    db.add(label)
    await db.commit()

    return {"status": "ok", "label_id": label.id}


@router.get("/pairwise/stats")
async def pairwise_stats(
    request: Request,
    secret: str = Query(None, description="Admin secret for authorization"),
    db: AsyncSession = Depends(get_db),
):
    """Show labeling statistics including agreement with current ranking."""
    _check_admin_secret(secret, request=request)

    from app.models.models import DiscoverPairwiseLabel

    # Total labels
    total_result = await db.execute(
        select(func.count(DiscoverPairwiseLabel.id))
    )
    total_labels = total_result.scalar() or 0

    # Labels by choice
    choice_result = await db.execute(
        select(
            DiscoverPairwiseLabel.choice,
            func.count(DiscoverPairwiseLabel.id),
        ).group_by(DiscoverPairwiseLabel.choice)
    )
    labels_by_choice = {row[0]: row[1] for row in choice_result.all()}

    # Agreement rate: among labels with choice 'a' or 'b' and both scores,
    # what % picked the higher-scored card?
    agree_result = await db.execute(
        select(DiscoverPairwiseLabel).where(
            DiscoverPairwiseLabel.choice.in_(["a", "b"]),
            DiscoverPairwiseLabel.card_a_score.isnot(None),
            DiscoverPairwiseLabel.card_b_score.isnot(None),
        )
    )
    agree_labels = agree_result.scalars().all()
    agree_count = 0
    total_comparable = 0
    for lbl in agree_labels:
        total_comparable += 1
        if lbl.choice == "a" and lbl.card_a_score >= lbl.card_b_score:
            agree_count += 1
        elif lbl.choice == "b" and lbl.card_b_score >= lbl.card_a_score:
            agree_count += 1
    agreement_rate = (
        round(agree_count / total_comparable, 4) if total_comparable > 0 else None
    )

    # Per-category agreement (join with FuturesMarket to get category)
    cat_query = await db.execute(
        select(
            FuturesMarket.llm_sport_category,
            DiscoverPairwiseLabel.choice,
            DiscoverPairwiseLabel.card_a_score,
            DiscoverPairwiseLabel.card_b_score,
        )
        .join(
            FuturesMarket,
            FuturesMarket.id == DiscoverPairwiseLabel.card_a_market_id,
        )
        .where(
            DiscoverPairwiseLabel.choice.in_(["a", "b"]),
            DiscoverPairwiseLabel.card_a_score.isnot(None),
            DiscoverPairwiseLabel.card_b_score.isnot(None),
        )
    )
    cat_rows = cat_query.all()
    cat_stats: dict[str, dict[str, int]] = {}
    for cat, choice, a_score, b_score in cat_rows:
        cat_key = cat or "unknown"
        if cat_key not in cat_stats:
            cat_stats[cat_key] = {"agree": 0, "total": 0}
        cat_stats[cat_key]["total"] += 1
        if choice == "a" and a_score >= b_score:
            cat_stats[cat_key]["agree"] += 1
        elif choice == "b" and b_score >= a_score:
            cat_stats[cat_key]["agree"] += 1
    per_category_agreement = {
        cat: round(v["agree"] / v["total"], 4) if v["total"] > 0 else None
        for cat, v in cat_stats.items()
    }

    # Recent labels (last 20)
    recent_result = await db.execute(
        select(DiscoverPairwiseLabel)
        .order_by(DiscoverPairwiseLabel.created_at.desc())
        .limit(20)
    )
    recent = recent_result.scalars().all()
    # Fetch market names for recent labels
    market_ids = set()
    for lbl in recent:
        market_ids.add(lbl.card_a_market_id)
        market_ids.add(lbl.card_b_market_id)
    market_names: dict[int, str] = {}
    if market_ids:
        names_result = await db.execute(
            select(FuturesMarket.id, FuturesMarket.name).where(
                FuturesMarket.id.in_(market_ids)
            )
        )
        for mid, mname in names_result.all():
            market_names[mid] = mname

    recent_labels = [
        {
            "id": lbl.id,
            "reviewer": lbl.reviewer,
            "card_a_name": market_names.get(lbl.card_a_market_id, f"#{lbl.card_a_market_id}"),
            "card_b_name": market_names.get(lbl.card_b_market_id, f"#{lbl.card_b_market_id}"),
            "card_a_score": lbl.card_a_score,
            "card_b_score": lbl.card_b_score,
            "choice": lbl.choice,
            "pair_id": lbl.pair_id,
            "pair_strategy": lbl.pair_strategy,
            "surface": lbl.surface,
            "ranking_error": lbl.ranking_error,
            "created_at": lbl.created_at.isoformat() if lbl.created_at else None,
        }
        for lbl in recent
    ]

    return {
        "total_labels": total_labels,
        "labels_by_choice": labels_by_choice,
        "agreement_rate": agreement_rate,
        "total_comparable": total_comparable,
        "per_category_agreement": per_category_agreement,
        "recent_labels": recent_labels,
    }


# ---------------------------------------------------------------------------
# Include sub-routers (at bottom to avoid circular imports)
# ---------------------------------------------------------------------------
from app.routes.admin_celery import router as celery_router  # noqa: E402
from app.routes.admin_matching import router as matching_router  # noqa: E402
from app.routes.admin_taxonomy import router as taxonomy_router  # noqa: E402
from app.routes.admin_engagement import router as engagement_router  # noqa: E402
from app.routes.admin_data_quality import router as data_quality_router  # noqa: E402
from app.routes.admin_providers import router as providers_router  # noqa: E402
from app.routes.admin_events import router as events_router  # noqa: E402
from app.routes.admin_teams import router as teams_router  # noqa: E402
from app.routes.admin_repairs import router as repairs_router  # noqa: E402
from app.routes.admin_grader_invites import router as grader_invites_router  # noqa: E402
from app.routes.admin_helper_payouts import router as helper_payouts_router  # noqa: E402

router.include_router(celery_router)
router.include_router(matching_router)
router.include_router(taxonomy_router)
router.include_router(engagement_router)
router.include_router(data_quality_router)
router.include_router(providers_router)
router.include_router(events_router)
router.include_router(teams_router)
router.include_router(repairs_router)
router.include_router(grader_invites_router)
router.include_router(helper_payouts_router)
