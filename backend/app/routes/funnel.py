"""Anonymous aggregate new-person funnel counter endpoints (#14566, Ruling 608: A).

Counts steps per door (``G`` / ``S`` / ``E``), Pacific day, and ``app_version``
into aggregate integer counters with ZERO per-request rows and ZERO user,
device, session, card, answer, or IP storage.

Global ``RateLimitMiddleware`` meters ``POST /api/funnel/count`` at the normal
anonymous rate because ``/api/funnel`` is deliberately not in ``_EXEMPT_PREFIXES``.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta
import logging
import re
from typing import Any, Dict, List, Literal, Tuple, Union
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import FunnelStepCounter
from app.routes.admin_utils import _check_admin_secret, admin_account_identity
from app.services import get_db, get_db_rw

logger = logging.getLogger(__name__)

_PT_TZ = ZoneInfo("America/Los_Angeles")

FUNNEL_DOORS: Tuple[str, ...] = ("G", "S", "E")
FUNNEL_CAMPAIGN_SLOTS: Tuple[str, ...] = tuple(f"m{i:02d}" for i in range(1, 41))
FUNNEL_CAMPAIGNS: Tuple[str, ...] = (
    "family",
    "friends",
    "post1",
    "post2",
    "test",
    "invite",
    *FUNNEL_CAMPAIGN_SLOTS,
    "none",
)
ALLOWED_FUNNEL_CAMPAIGNS = frozenset(FUNNEL_CAMPAIGNS)
DEFAULT_FUNNEL_CAMPAIGN = "none"
FUNNEL_STEPS: Tuple[str, ...] = (
    "arrived",
    "first_card_answered",
    "easy_finished",
    "all_fifteen_finished",
    "market_tap_through",
    "first_follow",
    "reminder_yes",
    "reminder_no",
    "account_yes",
    "account_no",
    "invite_sent",
    "opened_next_day",
    "opened_within_week",
    "d1_easy_finished",
    "d1_all_fifteen_finished",
    "d1_back_yes",
    "d1_back_maybe",
    "d1_back_no",
    "d1_reminder_yes",
    "d1_invite_sent",
    "d1_first_follow",
    "d1_account_yes",
    "back_after_easy_finished",
    "back_after_all_fifteen_finished",
    "back_after_back_yes",
    "back_after_back_maybe",
    "back_after_back_no",
    "back_after_reminder_yes",
    "back_after_invite_sent",
    "back_after_first_follow",
    "back_after_account_yes",
    "bet_check_yes",
    "bet_check_no",
    "get_app_tap",
    "tell_app",
    "tell_email",
    "tell_none",
    "start_door_today",
    "start_door_rodeo",
    "start_door_showdown",
    "more_ways_door_rodeo",
    "more_ways_door_showdown",
    "sign_in_gate_apple",
    "sign_in_gate_google",
    "board_open",
    "showdown_start",
    "showdown_finish",
    "check_in_length_shorter",
    "check_in_length_right",
    "check_in_length_longer",
    "check_in_difficulty_easier",
    "check_in_difficulty_right",
    "check_in_difficulty_harder",
    # Which of the four moments asked for the account, beside the plain yes and no: #15210.
    "account_yes_first_pin",
    "account_yes_first_guess_finish",
    "account_yes_discover_like",
    "account_yes_my_stuff",
    "account_no_first_pin",
    "account_no_first_guess_finish",
    "account_no_discover_like",
    "account_no_my_stuff",
)

FunnelDoor = Literal["G", "S", "E"]
FunnelStep = Literal[
    "arrived",
    "first_card_answered",
    "easy_finished",
    "all_fifteen_finished",
    "market_tap_through",
    "first_follow",
    "reminder_yes",
    "reminder_no",
    "account_yes",
    "account_no",
    "invite_sent",
    "opened_next_day",
    "opened_within_week",
    "d1_easy_finished",
    "d1_all_fifteen_finished",
    "d1_back_yes",
    "d1_back_maybe",
    "d1_back_no",
    "d1_reminder_yes",
    "d1_invite_sent",
    "d1_first_follow",
    "d1_account_yes",
    "back_after_easy_finished",
    "back_after_all_fifteen_finished",
    "back_after_back_yes",
    "back_after_back_maybe",
    "back_after_back_no",
    "back_after_reminder_yes",
    "back_after_invite_sent",
    "back_after_first_follow",
    "back_after_account_yes",
    "bet_check_yes",
    "bet_check_no",
    "get_app_tap",
    "tell_app",
    "tell_email",
    "tell_none",
    "start_door_today",
    "start_door_rodeo",
    "start_door_showdown",
    "more_ways_door_rodeo",
    "more_ways_door_showdown",
    "sign_in_gate_apple",
    "sign_in_gate_google",
    "board_open",
    "showdown_start",
    "showdown_finish",
    "check_in_length_shorter",
    "check_in_length_right",
    "check_in_length_longer",
    "check_in_difficulty_easier",
    "check_in_difficulty_right",
    "check_in_difficulty_harder",
    "account_yes_first_pin",
    "account_yes_first_guess_finish",
    "account_yes_discover_like",
    "account_yes_my_stuff",
    "account_no_first_pin",
    "account_no_first_guess_finish",
    "account_no_discover_like",
    "account_no_my_stuff",
]

_APP_VERSION_RE = re.compile(r"^(?:web|[0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,4})$")
MAX_VERSIONS_PER_DAY = 12
OVERFLOW_APP_VERSION = "other"

router = APIRouter(prefix="/api/funnel", tags=["Funnel"])
admin_router = APIRouter(prefix="/api/admin", tags=["Admin Funnel"])


def _today_pt() -> date:
    return datetime.now(_PT_TZ).date()


class FunnelCountItem(BaseModel):
    """Single anonymous funnel increment carrying ONLY closed fields (608: A, 617: A)."""

    model_config = ConfigDict(extra="forbid")

    step: FunnelStep
    door: FunnelDoor
    day_pt: date
    app_version: str = Field(min_length=1, max_length=32)
    campaign: str = Field(default=DEFAULT_FUNNEL_CAMPAIGN, min_length=1, max_length=16)
    count: int = Field(default=1, ge=1, le=1)

    @field_validator("campaign", mode="before")
    @classmethod
    def _normalize_campaign(cls, value: Any) -> str:
        if isinstance(value, str):
            cleaned = value.strip().lower()
            if cleaned in ALLOWED_FUNNEL_CAMPAIGNS:
                return cleaned
        return DEFAULT_FUNNEL_CAMPAIGN

    @field_validator("day_pt")
    @classmethod
    def _validate_day(cls, value: date) -> date:
        today = _today_pt()
        if abs((value - today).days) > 1:
            raise ValueError("day_pt must be within one day of today (Pacific)")
        return value

    @field_validator("app_version")
    @classmethod
    def _validate_app_version(cls, value: str) -> str:
        cleaned = value.strip()
        if not _APP_VERSION_RE.match(cleaned):
            raise ValueError("app_version must be 'web' or three numeric parts like '1.0.10'")
        return cleaned


class FunnelCountBatch(BaseModel):
    """Coalesced batch of anonymous funnel increments."""

    model_config = ConfigDict(extra="forbid")

    items: List[FunnelCountItem] = Field(min_length=1, max_length=len(FUNNEL_STEPS))


async def _upsert_counters(
    db: AsyncSession,
    totals: Dict[Tuple[date, str, str, str, str], int],
) -> None:
    bind = db.get_bind()
    dialect_name = getattr(getattr(bind, "dialect", None), "name", "")

    for (day_pt, door, step, app_version, campaign), delta in totals.items():
        if dialect_name == "postgresql":
            stmt = pg_insert(FunnelStepCounter).values(
                day_pt=day_pt,
                door=door,
                step=step,
                app_version=app_version,
                campaign=campaign,
                count=delta,
            )
            stmt = stmt.on_conflict_do_update(
                index_elements=["day_pt", "door", "step", "app_version", "campaign"],
                set_={
                    "count": FunnelStepCounter.count + stmt.excluded.count,
                    "updated_at": func.now(),
                },
            )
            await db.execute(stmt)
        elif dialect_name == "sqlite":
            stmt = sqlite_insert(FunnelStepCounter).values(
                day_pt=day_pt,
                door=door,
                step=step,
                app_version=app_version,
                campaign=campaign,
                count=delta,
            )
            stmt = stmt.on_conflict_do_update(
                index_elements=["day_pt", "door", "step", "app_version", "campaign"],
                set_={
                    "count": FunnelStepCounter.count + stmt.excluded.count,
                    "updated_at": func.now(),
                },
            )
            await db.execute(stmt)
        else:
            existing = await db.scalar(
                select(FunnelStepCounter).where(
                    FunnelStepCounter.day_pt == day_pt,
                    FunnelStepCounter.door == door,
                    FunnelStepCounter.step == step,
                    FunnelStepCounter.app_version == app_version,
                    FunnelStepCounter.campaign == campaign,
                )
            )
            if existing is None:
                db.add(
                    FunnelStepCounter(
                        day_pt=day_pt,
                        door=door,
                        step=step,
                        app_version=app_version,
                        campaign=campaign,
                        count=delta,
                    )
                )
            else:
                existing.count = int(existing.count or 0) + delta


@router.post("/count", status_code=202)
async def increment_funnel_counter(
    body: Union[FunnelCountItem, FunnelCountBatch],
    db: AsyncSession = Depends(get_db_rw),
) -> Dict[str, Any]:
    """Increment aggregate funnel counters without persisting identity or request rows."""
    items = body.items if isinstance(body, FunnelCountBatch) else [body]
    distinct_days = sorted({item.day_pt for item in items})
    known_versions_by_day: Dict[date, set[str]] = {day: set() for day in distinct_days}

    if distinct_days:
        existing_pairs = (
            await db.execute(
                select(FunnelStepCounter.day_pt, FunnelStepCounter.app_version)
                .where(
                    FunnelStepCounter.day_pt.in_(distinct_days),
                    FunnelStepCounter.app_version != OVERFLOW_APP_VERSION,
                )
                .distinct()
            )
        ).all()
        for existing_day, existing_version in existing_pairs:
            known_versions_by_day.setdefault(existing_day, set()).add(existing_version)

    totals: Dict[Tuple[date, str, str, str, str], int] = defaultdict(int)
    for item in items:
        known_for_day = known_versions_by_day.setdefault(item.day_pt, set())
        if item.app_version in known_for_day:
            stored_version = item.app_version
        elif len(known_for_day) < MAX_VERSIONS_PER_DAY:
            known_for_day.add(item.app_version)
            stored_version = item.app_version
        else:
            stored_version = OVERFLOW_APP_VERSION
        totals[(item.day_pt, item.door, item.step, stored_version, item.campaign)] += item.count

    await _upsert_counters(db, totals)
    try:
        await db.commit()
    except Exception:
        await db.rollback()
        raise

    return {
        "accepted": len(items),
        "incremented_total": sum(totals.values()),
    }


@admin_router.get(
    "/funnel-summary",
    dependencies=[Depends(admin_account_identity)],
)
async def get_funnel_summary(
    request: Request,
    days: int = Query(default=7, ge=1, le=30),
    end_day: date | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
) -> Dict[str, Any]:
    """Read daily aggregate funnel counts grouped by door (G, S, E) and step."""
    if "secret" in request.query_params:
        raise HTTPException(
            status_code=403,
            detail="Query-string secret is not accepted; use Authorization: Bearer header.",
        )
    _check_admin_secret(None, request=request, allow_readonly=True)

    target_end = end_day or _today_pt()
    start_day = target_end - timedelta(days=days - 1)
    ordered_days = [start_day + timedelta(days=offset) for offset in range(days)]

    rows: List[FunnelStepCounter] = []
    available = True
    error: str | None = None
    try:
        rows = list(
            (
                await db.scalars(
                    select(FunnelStepCounter).where(
                        FunnelStepCounter.day_pt >= start_day,
                        FunnelStepCounter.day_pt <= target_end,
                    )
                )
            ).all()
        )
    except Exception as exc:
        if "funnel_step_counters" in str(exc):
            available = False
            error = "table_missing"
            logger.warning("funnel-summary table missing (pending migration): %s", exc)
        else:
            raise

    by_door_day_step: Dict[str, Dict[date, Dict[str, int]]] = {
        door: {day: {step: 0 for step in FUNNEL_STEPS} for day in ordered_days}
        for door in FUNNEL_DOORS
    }
    by_door_totals: Dict[str, Dict[str, int]] = {
        door: {step: 0 for step in FUNNEL_STEPS} for door in FUNNEL_DOORS
    }
    by_campaign_totals: Dict[str, Dict[str, int]] = {
        campaign: {step: 0 for step in FUNNEL_STEPS} for campaign in FUNNEL_CAMPAIGNS
    }
    by_campaign_door_totals: Dict[str, Dict[str, Dict[str, int]]] = {
        campaign: {
            door: {step: 0 for step in FUNNEL_STEPS} for door in FUNNEL_DOORS
        }
        for campaign in FUNNEL_CAMPAIGNS
    }

    for row in rows:
        if row.door not in by_door_day_step or row.step not in FUNNEL_STEPS:
            continue
        day_map = by_door_day_step[row.door].get(row.day_pt)
        value = int(row.count or 0)
        if day_map is not None:
            day_map[row.step] = day_map.get(row.step, 0) + value
        by_door_totals[row.door][row.step] = by_door_totals[row.door].get(row.step, 0) + value
        campaign_key = row.campaign if row.campaign in by_campaign_totals else DEFAULT_FUNNEL_CAMPAIGN
        by_campaign_totals[campaign_key][row.step] = (
            by_campaign_totals[campaign_key].get(row.step, 0) + value
        )
        by_campaign_door_totals[campaign_key][row.door][row.step] = (
            by_campaign_door_totals[campaign_key][row.door].get(row.step, 0) + value
        )

    doors_payload = [
        {
            "door": door,
            "totals": by_door_totals[door],
            "per_day": [
                {
                    "day": day.isoformat(),
                    "counts": by_door_day_step[door][day],
                }
                for day in reversed(ordered_days)
            ],
        }
        for door in FUNNEL_DOORS
    ]
    campaigns_payload = [
        {
            "campaign": campaign,
            "totals": by_campaign_totals[campaign],
            "by_door": by_campaign_door_totals[campaign],
        }
        for campaign in FUNNEL_CAMPAIGNS
        if any(v > 0 for v in by_campaign_totals[campaign].values())
    ]

    return {
        "window_days": days,
        "start_day": start_day.isoformat(),
        "end_day": target_end.isoformat(),
        "available": available,
        "error": error,
        "steps": list(FUNNEL_STEPS),
        "doors": doors_payload,
        "campaigns": campaigns_payload,
    }
