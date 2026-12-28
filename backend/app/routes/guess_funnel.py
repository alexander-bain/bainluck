"""100% cookieless, privacy-safe first-party Daily Challenge funnel & UTM attribution (#16556).

Stores ONLY aggregate integer counters per Pacific day inside the existing
``durable_snapshots`` table (zero schema migration required), keyed by:
``(day_pt, utm_source, utm_medium, utm_campaign, utm_content, device_class, step)``

Privacy & safety invariants:
- ZERO cookies, ZERO user/session/device IDs, ZERO IP addresses, ZERO user-agent strings.
- Strict Pydantic ``extra="forbid"`` rejects any unexpected/identifying fields.
- Strict lowercase allowlist sanitizer collapses missing/invalid ``utm_source`` to
  ``"direct"`` and missing/invalid other tags to ``"none"``.
- Hard per-day cardinality cap (``MAX_DISTINCT_KEYS_PER_DAY = 250``) collapses any
  unseen UTM 5-tuple once the cap is hit into ``other|other|other|other|<device>``
  so query-string spam cannot bloat storage.
- Public write endpoint ``POST /api/guess/funnel/event`` is deliberately NOT in
  ``_EXEMPT_PREFIXES`` so the global anonymous rate limiter applies.
- Admin read endpoint ``GET /api/admin/analytics/daily-funnel`` requires
  ``admin_account_identity`` + ``_check_admin_secret(..., allow_readonly=True)``.
- Conversion ratios compare aggregate step event counts rather than unique
  visitors (a returning tab records a fresh ``landing`` event).
- ``card_1_tap`` is the first tap on a card 1 answer; ``card_1`` is that answer
  locked in; ``card_2`` is card 2 locked in; ``share`` is a completed native
  share or link copy from the Daily results screen (tracked separately from
  ``board_posted``). Days stored before these steps existed read as 0.
- Each stored count also writes one ``daily_funnel_count`` line to the private
  server log with that campaign row's running totals for the Pacific day. It
  holds the same aggregate values as the snapshot and nothing else, so a
  scheduled report can read them without an admin sign-in.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
import logging
import re
from typing import Any, Dict, List, Literal, Optional, Tuple
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy.ext.asyncio import AsyncSession

from app.routes.admin_utils import _check_admin_secret, admin_account_identity
from app.services import get_db, get_db_rw
from app.services.durable_snapshots import (
    STATUS_CAS_MISS,
    publish_cas_snapshot,
    read_snapshot,
)
from app.utils.durable_state import DurableEnvelope, generation_for
from app.utils.log_safe import log_safe

logger = logging.getLogger(__name__)

_PT_TZ = ZoneInfo("America/Los_Angeles")

router = APIRouter(prefix="/api/guess/funnel", tags=["Guess Funnel"])
admin_router = APIRouter(prefix="/api/admin/analytics", tags=["Admin Analytics"])

DAILY_FUNNEL_STEPS: Tuple[str, ...] = (
    "landing",
    "card_1_tap",
    "card_1",
    "card_2",
    "card_5",
    "card_10",
    "card_15_finish",
    "board_posted",
    "share",
)
DAILY_FUNNEL_DEVICES: Tuple[str, ...] = ("mobile", "tablet", "desktop", "unknown")
PER_CARD_DROPOFF_SEQUENCE: Tuple[str, ...] = (
    "card_1",
    "card_2",
    "card_5",
    "card_10",
    "card_15_finish",
    "share",
)

DailyFunnelStep = Literal[
    "landing",
    "card_1_tap",
    "card_1",
    "card_2",
    "card_5",
    "card_10",
    "card_15_finish",
    "board_posted",
    "share",
]
DailyFunnelDevice = Literal["mobile", "tablet", "desktop", "unknown"]

DAILY_FUNNEL_SNAPSHOT_PREFIX = "daily-funnel-utm:"
DAILY_FUNNEL_SCHEMA_VERSION = "1"
MAX_DISTINCT_KEYS_PER_DAY = 250
MAX_CAS_RETRIES = 6

DEFAULT_SOURCE = "direct"
DEFAULT_TAG = "none"
OVERFLOW_TAG = "other"
_UTM_SAFE_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _today_pt() -> date:
    return _now_utc().astimezone(_PT_TZ).date()


def snapshot_identity_for_day(day_pt: date) -> str:
    return f"{DAILY_FUNNEL_SNAPSHOT_PREFIX}{day_pt.isoformat()}"


def sanitize_utm_tag(raw: Optional[str], fallback: str) -> str:
    if not isinstance(raw, str):
        return fallback
    cleaned = raw.strip().lower()
    if not cleaned or not _UTM_SAFE_RE.match(cleaned):
        return fallback
    return cleaned


def _compose_dim_key(
    utm_source: str,
    utm_medium: str,
    utm_campaign: str,
    utm_content: str,
    device_class: str,
) -> str:
    return f"{utm_source}|{utm_medium}|{utm_campaign}|{utm_content}|{device_class}"


def _parse_dim_key(dim_key: str) -> Optional[Tuple[str, str, str, str, str]]:
    parts = str(dim_key).split("|")
    if len(parts) != 5:
        return None
    src, med, camp, content, dev = parts
    if dev not in DAILY_FUNNEL_DEVICES:
        return None
    return (src, med, camp, content, dev)


def _pct(numerator: int, denominator: int) -> Optional[float]:
    if denominator <= 0:
        return None
    return round((numerator / denominator) * 100.0, 1)


def _rates_for_counts(counts: Dict[str, int]) -> Dict[str, Optional[float]]:
    landing = counts.get("landing", 0)
    card_1_tap = counts.get("card_1_tap", 0)
    card_1 = counts.get("card_1", 0)
    card_2 = counts.get("card_2", 0)
    card_5 = counts.get("card_5", 0)
    card_10 = counts.get("card_10", 0)
    finish = counts.get("card_15_finish", 0)
    board = counts.get("board_posted", 0)
    share = counts.get("share", 0)
    return {
        "landing_to_card_1_tap": _pct(card_1_tap, landing),
        "landing_to_card_1": _pct(card_1, landing),
        "card_1_to_card_2": _pct(card_2, card_1),
        "card_2_to_card_5": _pct(card_5, card_2),
        "card_1_to_card_5": _pct(card_5, card_1),
        "card_5_to_card_10": _pct(card_10, card_5),
        "card_10_to_finish": _pct(finish, card_10),
        "finish_to_board": _pct(board, finish),
        "finish_to_share": _pct(share, finish),
        "landing_to_finish": _pct(finish, landing),
        "landing_to_board": _pct(board, landing),
        "landing_to_share": _pct(share, landing),
    }


def compute_per_card_dropoff(counts: Dict[str, int]) -> Dict[str, Any]:
    """Build adjacent Card 1 -> Card 2 -> Card 5 -> Card 10 -> Card 15 -> Share drop-offs.

    Skips zero denominators when selecting ``biggest_drop``.
    """
    transitions: List[Dict[str, Any]] = []
    biggest_drop: Optional[Dict[str, Any]] = None
    for idx in range(len(PER_CARD_DROPOFF_SEQUENCE) - 1):
        from_step = PER_CARD_DROPOFF_SEQUENCE[idx]
        to_step = PER_CARD_DROPOFF_SEQUENCE[idx + 1]
        from_count = max(0, int(counts.get(from_step, 0) or 0))
        to_count = max(0, int(counts.get(to_step, 0) or 0))
        if from_count > 0:
            drop_count = max(0, from_count - to_count)
            retain_pct = _pct(to_count, from_count)
            drop_pct = round(max(0.0, ((from_count - to_count) / from_count) * 100.0), 1)
        else:
            drop_count = 0
            retain_pct = None
            drop_pct = None
        entry: Dict[str, Any] = {
            "from_step": from_step,
            "to_step": to_step,
            "from_count": from_count,
            "to_count": to_count,
            "drop_count": drop_count,
            "retain_pct": retain_pct,
            "drop_pct": drop_pct,
        }
        transitions.append(entry)
        if drop_pct is not None and drop_pct > 0:
            if biggest_drop is None or (
                drop_pct > biggest_drop["drop_pct"]
                or (
                    drop_pct == biggest_drop["drop_pct"]
                    and drop_count > biggest_drop["drop_count"]
                )
            ):
                biggest_drop = entry
    return {
        "steps": list(PER_CARD_DROPOFF_SEQUENCE),
        "transitions": transitions,
        "biggest_drop": biggest_drop,
    }


def _empty_step_counts() -> Dict[str, int]:
    return {step: 0 for step in DAILY_FUNNEL_STEPS}


def _apply_increment_to_payload(
    existing_payload: Optional[Dict[str, Any]],
    *,
    day_pt: date,
    utm_source: str,
    utm_medium: str,
    utm_campaign: str,
    utm_content: str,
    device_class: str,
    step: str,
) -> Tuple[Dict[str, Any], bool, str]:
    """Pure fold of one increment into a day's aggregate snapshot payload."""
    raw_rows = existing_payload.get("rows") if isinstance(existing_payload, dict) else None
    rows: Dict[str, Dict[str, int]] = {}
    if isinstance(raw_rows, dict):
        for k, v in raw_rows.items():
            if not isinstance(k, str) or not isinstance(v, dict):
                continue
            rows[k] = {
                s: max(0, int(v.get(s, 0) or 0))
                for s in DAILY_FUNNEL_STEPS
            }

    dim_key = _compose_dim_key(
        utm_source, utm_medium, utm_campaign, utm_content, device_class
    )
    capped = False
    if dim_key not in rows and len(rows) >= MAX_DISTINCT_KEYS_PER_DAY:
        dim_key = _compose_dim_key(
            OVERFLOW_TAG, OVERFLOW_TAG, OVERFLOW_TAG, OVERFLOW_TAG, device_class
        )
        capped = True

    bucket = rows.get(dim_key)
    if bucket is None:
        bucket = _empty_step_counts()
        rows[dim_key] = bucket
    bucket[step] = bucket.get(step, 0) + 1

    prev_capped = bool(existing_payload.get("capped", False)) if isinstance(existing_payload, dict) else False
    return (
        {
            "day_pt": day_pt.isoformat(),
            "distinct_keys": len(rows),
            "capped": prev_capped or capped,
            "rows": rows,
        },
        capped,
        dim_key,
    )


def _log_running_totals(
    *, day_pt: date, dim_key: str, step: str, counts: Dict[str, int]
) -> None:
    """Log one campaign row's running totals for the day, after they are stored.

    Totals only rise within a stored day, so a reader takes the highest value per
    row and day, and a lost or out-of-order line corrects itself on the row's next
    count. If a day's snapshot is ever rebuilt from empty, its totals restart.
    """
    parsed = _parse_dim_key(dim_key)
    if parsed is None:
        return
    src, med, camp, content, dev = parsed
    totals = " ".join(f"{s}={counts.get(s, 0)}" for s in DAILY_FUNNEL_STEPS)
    logger.info(
        "daily_funnel_count day_pt=%s utm_source=%s utm_medium=%s utm_campaign=%s "
        "utm_content=%s device=%s step=%s %s",
        day_pt.isoformat(),
        log_safe(src),
        log_safe(med),
        log_safe(camp),
        log_safe(content),
        log_safe(dev),
        log_safe(step),
        totals,
    )


class DailyFunnelEventIn(BaseModel):
    """Strict, privacy-safe aggregate increment payload (extra fields forbidden)."""

    model_config = ConfigDict(extra="forbid")

    step: DailyFunnelStep
    utm_source: Optional[str] = Field(default=None, max_length=120)
    utm_medium: Optional[str] = Field(default=None, max_length=120)
    utm_campaign: Optional[str] = Field(default=None, max_length=120)
    utm_content: Optional[str] = Field(default=None, max_length=120)
    device_class: Optional[DailyFunnelDevice] = "unknown"
    day_pt: Optional[date] = None

    @field_validator("day_pt")
    @classmethod
    def _validate_day_pt(cls, value: Optional[date]) -> Optional[date]:
        if value is None:
            return None
        today = _today_pt()
        if abs((value - today).days) > 1:
            raise ValueError("day_pt must be within one day of today (Pacific)")
        return value


@router.post("/event", status_code=202)
async def record_daily_funnel_event(
    body: DailyFunnelEventIn,
    db: AsyncSession = Depends(get_db_rw),
) -> Dict[str, Any]:
    """Increment one cookieless aggregate Daily funnel counter via CAS snapshot."""
    target_day = body.day_pt or _today_pt()
    utm_source = sanitize_utm_tag(body.utm_source, DEFAULT_SOURCE)
    utm_medium = sanitize_utm_tag(body.utm_medium, DEFAULT_TAG)
    utm_campaign = sanitize_utm_tag(body.utm_campaign, DEFAULT_TAG)
    utm_content = sanitize_utm_tag(body.utm_content, DEFAULT_TAG)
    device_class = body.device_class or "unknown"
    identity = snapshot_identity_for_day(target_day)

    last_status = "error"
    for _ in range(MAX_CAS_RETRIES):
        read = await read_snapshot(
            db,
            identity,
            expected_version=DAILY_FUNNEL_SCHEMA_VERSION,
            max_age_s=float("inf"),
        )
        if read.status == "unavailable":
            raise HTTPException(
                status_code=503,
                detail="Daily funnel storage is temporarily unavailable.",
            )
        existing_payload: Optional[Dict[str, Any]] = None
        expected_gen: Optional[int] = None
        if read.ok and read.envelope is not None and isinstance(read.envelope.payload, dict):
            existing_payload = read.envelope.payload
            expected_gen = read.envelope.generation
        elif read.status not in ("missing",):
            # Corrupt/version-mismatched envelope: log distinctly and still respect
            # expected_gen if present so we never silently stomp a concurrent valid write.
            logger.warning(
                "daily_funnel_utm write read returned status=%s for %s (generation=%s)",
                read.status,
                identity,
                read.envelope.generation if read.envelope is not None else None,
            )
            if read.envelope is not None:
                expected_gen = read.envelope.generation

        new_payload, capped, dim_key = _apply_increment_to_payload(
            existing_payload,
            day_pt=target_day,
            utm_source=utm_source,
            utm_medium=utm_medium,
            utm_campaign=utm_campaign,
            utm_content=utm_content,
            device_class=device_class,
            step=body.step,
        )
        now = _now_utc()
        next_gen = generation_for(now)
        if expected_gen is not None and next_gen <= expected_gen:
            next_gen = expected_gen + 1

        envelope = DurableEnvelope.build(
            identity=identity,
            schema_version=DAILY_FUNNEL_SCHEMA_VERSION,
            payload=new_payload,
            generated_at=now,
            generation=next_gen,
            complete=True,
            source="guess_funnel",
        )
        result = await publish_cas_snapshot(
            db, envelope, expected_generation=expected_gen
        )
        last_status = str(result.get("status") or "error")
        if last_status == "ok":
            _log_running_totals(
                day_pt=target_day,
                dim_key=dim_key,
                step=body.step,
                counts=new_payload["rows"][dim_key],
            )
            return {
                "accepted": True,
                "day_pt": target_day.isoformat(),
                "step": body.step,
                "utm_source": utm_source,
                "capped": capped,
            }
        if last_status != STATUS_CAS_MISS:
            break

    logger.warning(
        "daily_funnel_utm CAS write did not succeed for %s (status=%s)",
        identity,
        last_status,
    )
    raise HTTPException(
        status_code=503,
        detail="Could not persist Daily funnel count right now.",
    )


@admin_router.get(
    "/daily-funnel",
    dependencies=[Depends(admin_account_identity)],
)
async def get_daily_funnel_summary(
    request: Request,
    days: int = Query(default=7, ge=1, le=30),
    end_day: Optional[date] = Query(default=None),
    utm_source: Optional[str] = Query(default=None, max_length=60),
    utm_campaign: Optional[str] = Query(default=None, max_length=60),
    device_class: Optional[str] = Query(default=None, max_length=20),
    db: AsyncSession = Depends(get_db),
) -> Dict[str, Any]:
    """Read cookieless aggregate Daily Challenge funnel counts for admin analytics."""
    if "secret" in request.query_params:
        raise HTTPException(
            status_code=403,
            detail="Query-string secret is not accepted; use Authorization: Bearer header.",
        )
    _check_admin_secret(None, request=request, allow_readonly=True)

    target_end = end_day or _today_pt()
    start_day = target_end - timedelta(days=days - 1)
    ordered_days = [start_day + timedelta(days=offset) for offset in range(days)]

    src_filter = sanitize_utm_tag(utm_source, "") if utm_source else ""
    camp_filter = sanitize_utm_tag(utm_campaign, "") if utm_campaign else ""
    dev_filter = device_class.strip().lower() if device_class else ""
    if dev_filter and dev_filter not in DAILY_FUNNEL_DEVICES:
        dev_filter = ""

    available_sources: set[str] = set()
    available_campaigns: set[str] = set()
    available_devices: set[str] = set()
    capped_days: List[str] = []

    summary_totals = _empty_step_counts()
    grouped_rows: Dict[Tuple[str, str, str, str, str], Dict[str, int]] = defaultdict(
        _empty_step_counts
    )
    by_day_rows: List[Dict[str, Any]] = []

    for day in reversed(ordered_days):
        identity = snapshot_identity_for_day(day)
        read = await read_snapshot(
            db,
            identity,
            expected_version=DAILY_FUNNEL_SCHEMA_VERSION,
            max_age_s=float("inf"),
        )
        day_counts = _empty_step_counts()
        day_capped = False
        if read.status == "unavailable":
            logger.warning(
                "daily_funnel_utm read unavailable for %s",
                identity,
            )
            raise HTTPException(
                status_code=503,
                detail="Daily funnel storage is temporarily unavailable.",
            )
        if read.status == "missing":
            by_day_rows.append(
                {
                    "day_pt": day.isoformat(),
                    "counts": day_counts,
                    "capped": day_capped,
                }
            )
            continue
        if not read.ok or read.envelope is None or not isinstance(read.envelope.payload, dict):
            logger.warning(
                "daily_funnel_utm read returned unreadable status=%s for %s",
                read.status,
                identity,
            )
            raise HTTPException(
                status_code=503,
                detail="Daily funnel snapshot could not be read.",
            )

        payload = read.envelope.payload
        day_capped = bool(payload.get("capped", False))
        if day_capped:
            capped_days.append(day.isoformat())
        raw_rows = payload.get("rows")
        if isinstance(raw_rows, dict):
            for dim_key, step_map in raw_rows.items():
                parsed = _parse_dim_key(dim_key)
                if parsed is None or not isinstance(step_map, dict):
                    continue
                src, med, camp, content, dev = parsed
                available_sources.add(src)
                if camp != DEFAULT_TAG:
                    available_campaigns.add(camp)
                available_devices.add(dev)

                if src_filter and src != src_filter:
                    continue
                if camp_filter and camp != camp_filter:
                    continue
                if dev_filter and dev != dev_filter:
                    continue

                agg_bucket = grouped_rows[parsed]
                for step in DAILY_FUNNEL_STEPS:
                    val = max(0, int(step_map.get(step, 0) or 0))
                    if val == 0:
                        continue
                    agg_bucket[step] += val
                    day_counts[step] += val
                    summary_totals[step] += val

        by_day_rows.append(
            {
                "day_pt": day.isoformat(),
                "counts": day_counts,
                "capped": day_capped,
            }
        )

    rows_payload = [
        {
            "utm_source": src,
            "utm_medium": med,
            "utm_campaign": camp,
            "utm_content": content,
            "device_class": dev,
            "counts": counts,
            "rates": _rates_for_counts(counts),
        }
        for (src, med, camp, content, dev), counts in grouped_rows.items()
    ]
    rows_payload.sort(
        key=lambda r: (
            -r["counts"]["landing"],
            -r["counts"]["card_15_finish"],
            r["utm_source"],
            r["utm_campaign"],
            r["device_class"],
        )
    )

    return {
        "window_days": days,
        "start_day": start_day.isoformat(),
        "end_day": target_end.isoformat(),
        "summary_totals": summary_totals,
        "conversion_rates": _rates_for_counts(summary_totals),
        "per_card_dropoff": compute_per_card_dropoff(summary_totals),
        "rows": rows_payload,
        "by_day": by_day_rows,
        "filters": {
            "utm_sources": sorted(available_sources),
            "utm_campaigns": sorted(available_campaigns),
            "device_classes": [
                d for d in DAILY_FUNNEL_DEVICES if d in available_devices
            ] or list(DAILY_FUNNEL_DEVICES),
        },
        "capped_days": sorted(capped_days),
        "max_distinct_keys_per_day": MAX_DISTINCT_KEYS_PER_DAY,
    }
