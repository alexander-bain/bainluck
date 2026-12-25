"""Owner-only unified helper work & payouts endpoints (#16556).

Mounted inside ``admin.router`` at ``/api/admin/helper-payouts*``, keeping
``main.py`` and ``routes/__init__.py`` untouched.
"""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import User
from app.routes.admin_utils import normalize_access_level, require_owner_account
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
    return await helper_payouts.build_helper_row(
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
        return await helper_payouts.list_unified_helpers(db)
    except arena.DurableWriteError as exc:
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
    except arena.DurableWriteError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return {
        "status": "ok",
        "helper": await _load_helper_row_or_404(db, body.user_id),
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
    except ValueError as validation_err:
        raise HTTPException(status_code=422, detail=str(validation_err)) from validation_err
    except arena.DurableWriteError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return {
        **result,
        "helper": await _load_helper_row_or_404(db, body.user_id),
    }
