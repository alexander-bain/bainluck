"""Owner-only unified helper work & payouts endpoints (#16556).

Mounted inside ``admin.router`` at ``/api/admin/helper-payouts*``, keeping
``main.py`` and ``routes/__init__.py`` untouched.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import User
from app.routes.admin_utils import (
    effective_access_level,
    normalize_access_level,
    require_owner_account,
)
from app.services import get_db, get_db_rw, helper_payouts
from app.services import taste_arena_service as arena

router = APIRouter()


class UnifiedRateIn(BaseModel):
    user_id: int = Field(..., gt=0)
    rate_cents: int = Field(..., ge=arena.MIN_RATE_CENTS, le=arena.MAX_RATE_CENTS)


class UnifiedMarkPaidIn(BaseModel):
    user_id: int = Field(..., gt=0)
    amount_cents: int = Field(..., gt=0, le=1_000_000)
    note: Optional[str] = Field(default=None, max_length=120)
    idempotency_key: Optional[str] = Field(default=None, max_length=80)


async def build_helper_row(
    db: AsyncSession,
    *,
    user: User,
    config: dict[str, Any],
    work: Optional[dict[str, Any]],
    today_pt_iso: str,
) -> dict[str, Any]:
    """Assemble one helper's unified record using ``taste_arena_service`` state + all grades."""
    uid = int(user.id)
    stored_level = normalize_access_level(getattr(user, "access_level", None))
    eff_level = effective_access_level(user)
    rate_cents = arena._rate_for_user(config, uid, stored_level)
    profile = await arena.load_profile(db, uid, today_str=today_pt_iso)
    label_state = await helper_payouts.load_label_inbox_settlement_state(db, uid)
    work_summary = work or helper_payouts._empty_work_summary()
    balance = helper_payouts.compute_unified_balance(
        profile=profile,
        work=work_summary,
        rate_cents=rate_cents,
        label_state=label_state,
        earned_fallback_rate_cents=arena._fallback_earned_rate_for_user(config, uid, stored_level),
    )

    display_name = (getattr(user, "display_name", None) or "").strip() or (user.email or f"User {uid}")
    daily_counts = profile.get("daily_counts") or {}
    today_d = datetime.fromisoformat(today_pt_iso).date()
    week_days = {(today_d - timedelta(days=i)).isoformat() for i in range(7)}
    arena_7d = sum(int(v) for k, v in daily_counts.items() if k in week_days)
    total_items = max(int(work_summary["total_items"]), int(profile.get("duels_total", 0)))
    items_today = max(int(work_summary["items_today"]), int(profile.get("duels_today", 0)))
    items_7d = max(int(work_summary["items_7d"]), arena_7d)

    has_explicit_rate = str(uid) in (config.get("helper_rates") or {})
    return {
        "user_id": uid,
        "display_name": display_name,
        "email": user.email,
        "access_level": stored_level,
        "effective_level": eff_level,
        "rate_cents": rate_cents,
        "rate_is_custom": has_explicit_rate,
        "owed_cents": balance["owed_cents"],
        "lifetime_earned_cents": balance["lifetime_earned_cents"],
        "lifetime_paid_cents": balance["lifetime_paid_cents"],
        "last_paid_at": balance["last_paid_at"],
        "last_active_at": balance["last_active_at"],
        "total_items": total_items,
        "items_today": items_today,
        "items_7d": items_7d,
        "items_since_last_paid": balance["items_since_last_paid"],
        "arena_booked_items": int(work_summary["arena_booked_items"]),
        "extra_items": int(work_summary["extra_items"]),
        "free_items": int(work_summary.get("free_items", 0)),
        "by_surface": helper_payouts.format_by_surface(work_summary["by_bucket"]),
        "recent_payouts": balance["recent_payouts"],
    }


async def list_unified_helpers(db: AsyncSession) -> dict[str, Any]:
    """Return summary totals + unified helper rows for ``/admin/access``."""
    day = arena.today_pt_str()
    config = await arena.load_config(db)

    users = list(
        (await db.execute(select(User).order_by(User.id.asc()))).scalars().all()
    )
    user_levels: dict[int, str] = {}
    free_keys_by_uid: dict[int, set[str]] = {}
    paid_keys_by_uid: dict[int, set[str]] = {}
    for user in users:
        uid = int(user.id)
        if effective_access_level(user) == "owner":
            continue
        user_levels[uid] = normalize_access_level(getattr(user, "access_level", None))
        prof = await arena.load_profile(db, uid, today_str=day)
        raw_free = prof.get("free_grade_keys") or []
        if raw_free:
            free_keys_by_uid[uid] = {str(k) for k in raw_free if k}
        raw_paid = set(str(k) for k in (prof.get("paid_grade_keys") or []) if k)
        raw_paid.update(str(k) for k in (prof.get("booked_extra_rates") or {}).keys() if k)
        if raw_paid:
            paid_keys_by_uid[uid] = raw_paid

    work_by_uid = await helper_payouts.load_work_summaries(
        db,
        user_levels=user_levels,
        free_grade_keys_by_uid=free_keys_by_uid,
        paid_grade_keys_by_uid=paid_keys_by_uid,
        today_pt_iso=day,
    )

    helpers: list[dict[str, Any]] = []
    for user in users:
        uid = int(user.id)
        eff_level = effective_access_level(user)
        if eff_level == "owner":
            continue
        stored_level = user_levels[uid]
        is_helper_role = stored_level in ("labeler", "admin", "friend") or eff_level in ("labeler", "admin", "friend")
        has_work = uid in work_by_uid and work_by_uid[uid]["total_items"] > 0
        if not (is_helper_role or has_work):
            continue
        row = await build_helper_row(
            db,
            user=user,
            config=config,
            work=work_by_uid.get(uid),
            today_pt_iso=day,
        )
        # A removed friend (set to reader) with zero balance and zero paid history stays out of payouts.
        if stored_level == "reader" and eff_level == "reader" and row["owed_cents"] == 0 and row["lifetime_paid_cents"] == 0:
            continue
        helpers.append(row)

    helpers.sort(
        key=lambda row: (
            -(1 if row["owed_cents"] > 0 else 0),
            -row["owed_cents"],
            -row["total_items"],
            row["user_id"],
        )
    )
    return {
        "summary": {
            "total_owed_cents": sum(int(h["owed_cents"]) for h in helpers),
            "total_paid_cents": sum(int(h["lifetime_paid_cents"]) for h in helpers),
            "active_helpers_count": sum(1 for h in helpers if h["total_items"] > 0),
            "helpers_count": len(helpers),
        },
        "helpers": helpers,
        "default_helper_rate_cents": int(config.get("default_rate_cents", arena.DEFAULT_HELPER_RATE_CENTS)),
    }


async def _load_helper_row_or_404(db: AsyncSession, user_id: int) -> dict:
    user = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
    if user is None:
        raise HTTPException(status_code=404, detail="Helper account not found")
    day = arena.today_pt_str()
    config = await arena.load_config(db)
    stored_level = normalize_access_level(getattr(user, "access_level", None))
    profile = await arena.load_profile(db, user_id, today_str=day)
    raw_free = {str(k) for k in (profile.get("free_grade_keys") or []) if k}
    raw_paid = {str(k) for k in (profile.get("paid_grade_keys") or []) if k} | {
        str(k) for k in (profile.get("booked_extra_rates") or {}).keys() if k
    }
    work_by_uid = await helper_payouts.load_work_summaries(
        db,
        user_ids=[user_id],
        user_levels={user_id: stored_level},
        free_grade_keys_by_uid={user_id: raw_free} if raw_free else None,
        paid_grade_keys_by_uid={user_id: raw_paid} if raw_paid else None,
        today_pt_iso=day,
    )
    return await build_helper_row(
        db,
        user=user,
        config=config,
        work=work_by_uid.get(user_id),
        today_pt_iso=day,
    )


@router.get("/helper-payouts")
async def get_helper_payouts(
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
):
    """Owner-only unified view of every helper's work and single balance owed."""
    require_owner_account(request)
    response.headers["Cache-Control"] = "no-store"
    try:
        return await list_unified_helpers(db)
    except (arena.DurableWriteError, helper_payouts.SettlementStateUnavailableError) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/helper-payouts/rate")
async def set_helper_payout_rate(
    body: UnifiedRateIn,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db_rw),
):
    """Owner-only update for one helper's per-item rate (0 for unpaid, or 5..500 cents)."""
    require_owner_account(request)
    response.headers["Cache-Control"] = "no-store"
    user = (await db.execute(select(User).where(User.id == body.user_id))).scalar_one_or_none()
    if user is None:
        raise HTTPException(status_code=404, detail="Helper account not found")
    try:
        await arena.update_helper_rate(
            db,
            helper_user_id=body.user_id,
            rate_cents=body.rate_cents,
            allow_zero=True,
        )
        helper_row = await _load_helper_row_or_404(db, body.user_id)
    except (arena.DurableWriteError, helper_payouts.SettlementStateUnavailableError) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return {
        "status": "ok",
        "helper": helper_row,
    }


@router.post("/helper-payouts/mark-paid")
async def mark_helper_payout_paid(
    body: UnifiedMarkPaidIn,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db_rw),
):
    """Owner-only idempotent payout recording across all grading surfaces."""
    owner_uid, _owner_email = require_owner_account(request)
    response.headers["Cache-Control"] = "no-store"
    try:
        result = await arena.mark_helper_paid(
            db,
            helper_user_id=body.user_id,
            amount_cents=body.amount_cents,
            note=body.note,
            owner_user_id=owner_uid,
            idempotency_key=body.idempotency_key,
        )
        helper_row = await _load_helper_row_or_404(db, body.user_id)
    except ValueError as validation_err:
        raise HTTPException(status_code=422, detail=str(validation_err)) from validation_err
    except (arena.DurableWriteError, helper_payouts.SettlementStateUnavailableError) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return {
        **result,
        "helper": helper_row,
    }
