"""Public /evals summary endpoints — no auth required, cached like /api/calibration (#14083)."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
import time
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import RankingGrade, RankingJudgment, RankingSlateSnapshot
from app.services import get_db
from app.utils import request_cache as _rc
from app.utils.machinery_proposal_feedback import (
    MACHINERY_PROPOSAL_SURFACE,
    VALID_PROPOSAL_LABELS,
    compute_keep_rate_by_day,
)
from app.utils.search_eval_batch import (
    SEARCH_EVAL_SLATE_ID,
    SEARCH_EVAL_SURFACE,
    decode_search_eval_grade_row,
    score_search_eval_grades,
)

logger = logging.getLogger(__name__)

router = APIRouter()

_daily_scores: dict[str, Any] = {}


@router.get("/evals/daily-ranking")
async def daily_ranking(db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """Last seven closed comparisons. No current orders or per-person breakdowns."""
    from app.services.fun_night import timeline
    from app.utils.daily_label_set import today_daily_date_str, utc_now

    now = utc_now()
    today = today_daily_date_str(now)
    if _daily_scores.get("day") == today and time.monotonic() < _daily_scores["expires"]:
        return _daily_scores["payload"]
    try:
        rows, _ = await timeline(db, now)
    except Exception:
        logger.exception("Daily ranking unavailable")
        raise HTTPException(503, "Daily ranking unavailable") from None
    payload = {"days": rows}
    _daily_scores.update(day=today, expires=time.monotonic() + _CACHE_TTL_S, payload=payload)
    return payload

_CACHE_TTL_S = 300.0
_REDIS_KEY = "evals:search_summary:v1"
_GROUPINGS_REDIS_KEY = "evals:groupings_summary:v1"
_cache: dict[str, Any] = {"data": None, "timestamp": 0.0}
_groupings_cache: dict[str, Any] = {"data": None, "timestamp": 0.0}
_live_summary_cache: dict[str, Any] = {"data": None, "expires_at": 0.0}


def _clear_evals_live_summary_cache() -> None:
    _live_summary_cache["data"] = None
    _live_summary_cache["expires_at"] = 0.0


def _live_summary_has_available_section(payload: dict[str, Any]) -> bool:
    for sec in ("watchers_detail", "watchers", "latency", "source_coverage", "daily_card_ratings"):
        val = payload.get(sec)
        if isinstance(val, dict) and val.get("status") not in (None, "unavailable"):
            return True
    return False


def _remaining_ttl_from_as_of(payload: dict[str, Any], max_ttl_s: float) -> float | None:
    raw_as_of = payload.get("as_of") or payload.get("generated_at")
    if not isinstance(raw_as_of, str) or not raw_as_of.strip():
        return None
    try:
        normalized = raw_as_of[:-1] + "+00:00" if raw_as_of.endswith("Z") else raw_as_of
        dt = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    else:
        dt = dt.astimezone(timezone.utc)
    age_s = (datetime.now(timezone.utc) - dt).total_seconds()
    return min(max_ttl_s, max_ttl_s - max(0.0, age_s))


def _utc_sort_key(dt: datetime | None, row_id: int | None) -> tuple[datetime, int]:
    if dt is None:
        return (datetime.min.replace(tzinfo=timezone.utc), int(row_id or 0))
    aware = dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
    return (aware, int(row_id or 0))


def _clear_evals_search_cache() -> None:
    _cache["data"] = None
    _cache["timestamp"] = 0.0


def _clear_evals_groupings_cache() -> None:
    _groupings_cache["data"] = None
    _groupings_cache["timestamp"] = 0.0


@router.get("/evals/search")
async def get_public_evals_search(
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Return owner Search-eval totals for /evals: practice results + held-back counts only."""
    now_mono = time.monotonic()
    if _cache["data"] is not None and (now_mono - float(_cache["timestamp"] or 0.0)) < _CACHE_TTL_S:
        return _cache["data"]

    try:
        redis = await _rc.get_shared_async_redis()
        if redis is not None:
            cached_raw = await _rc.bounded_redis_call(lambda: redis.get(_REDIS_KEY))
            if cached_raw:
                payload = json.loads(cached_raw)
                _cache["data"] = payload
                _cache["timestamp"] = now_mono
                return payload
    except Exception:
        logger.debug("evals search redis read skipped", exc_info=True)

    try:
        snap = (
            await db.execute(
                select(RankingSlateSnapshot)
                .where(
                    RankingSlateSnapshot.surface == SEARCH_EVAL_SURFACE,
                    RankingSlateSnapshot.slate_id == SEARCH_EVAL_SLATE_ID,
                )
                .order_by(RankingSlateSnapshot.captured_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if snap is None or not snap.candidates:
            raise HTTPException(status_code=503, detail="Search evals unavailable")

        graded_rows = (
            await db.execute(
                select(RankingGrade).where(
                    RankingGrade.surface == SEARCH_EVAL_SURFACE,
                    RankingGrade.slate_id == SEARCH_EVAL_SLATE_ID,
                    RankingGrade.expert.is_(True),
                )
            )
        ).scalars().all()
    except HTTPException:
        raise
    except Exception as exc:
        logger.warning("evals search DB read failed: %s", exc)
        raise HTTPException(status_code=503, detail="Search evals unavailable") from exc

    candidates = [c for c in (snap.candidates or []) if isinstance(c, dict)]
    if not candidates:
        raise HTTPException(status_code=503, detail="Search evals unavailable")

    practice_items = [c for c in candidates if not c.get("holdout")]
    held_back_items = [c for c in candidates if bool(c.get("holdout"))]

    practice_keys = {str(c.get("item_key") or c.get("draw_index") or "") for c in practice_items}
    held_back_keys = {str(c.get("item_key") or c.get("draw_index") or "") for c in held_back_items}

    candidate_by_key = {
        str(c.get("item_key") or c.get("draw_index") or ""): c for c in candidates
    }
    latest_by_key: dict[str, dict[str, Any]] = {}
    latest_practice_dt: datetime | None = None
    for row in sorted(graded_rows, key=lambda r: _utc_sort_key(getattr(r, "graded_at", None), getattr(r, "id", None))):
        decoded = decode_search_eval_grade_row(row, candidate_by_key)
        latest_by_key[decoded["item_key"]] = decoded
        if decoded["item_key"] in practice_keys and getattr(row, "graded_at", None) is not None:
            row_dt = _utc_sort_key(getattr(row, "graded_at", None), 0)[0]
            if latest_practice_dt is None or row_dt > latest_practice_dt:
                latest_practice_dt = row_dt

    scored = score_search_eval_grades(
        candidates,
        list(latest_by_key.values()),
        include_held_back=False,
    )
    weighted = scored["weighted_headline"]
    per_group = scored["per_group"]

    scored_searches = sum(
        int(bucket.get("right_first", 0))
        + int(bucket.get("wrong_first", 0))
        + int(bucket.get("unclear", 0))
        + int(bucket.get("nothing_shown_something_fit", 0))
        + int(bucket.get("nothing_shown_nothing_fit", 0))
        for bucket in per_group.values()
    )
    total_practice_graded = sum(1 for k in practice_keys if k in latest_by_key)
    excluded_searches = max(0, total_practice_graded - scored_searches)

    right_first = int(weighted["right_first"])
    wrong_first = int(weighted["wrong_first"])
    unclear = int(weighted["unclear"])
    nothing_shown = int(weighted["nothing_shown_something_fit"]) + int(weighted["nothing_shown_nothing_fit"])
    shown_weight = right_first + wrong_first + unclear + nothing_shown

    if scored_searches <= 0 or shown_weight <= 0 or latest_practice_dt is None:
        raise HTTPException(status_code=503, detail="Search evals not graded yet")

    payload = {
        "as_of": latest_practice_dt.isoformat(),
        "weighted_by": "search_count",
        "practice": {
            "searches": len(practice_items),
            "graded": scored_searches,
            "excluded": excluded_searches,
            "total_weight": shown_weight,
            "right_first": right_first,
            "wrong_first": wrong_first,
            "unclear": unclear,
            "nothing_shown": nothing_shown,
        },
        "held_back": {
            "searches": len(held_back_items),
            "graded": sum(1 for k in held_back_keys if k in latest_by_key),
        },
    }

    _cache["data"] = payload
    _cache["timestamp"] = now_mono
    try:
        redis = await _rc.get_shared_async_redis()
        if redis is not None:
            await _rc.bounded_redis_call(lambda: redis.set(_REDIS_KEY, json.dumps(payload), ex=int(_CACHE_TTL_S)))
    except Exception:
        logger.debug("evals search redis write skipped", exc_info=True)

    return payload


@router.get("/evals/groupings")
async def get_public_evals_groupings(
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Return owner Keep/Kill totals for proposed groupings on /evals (#14083, #14353)."""
    now_mono = time.monotonic()
    if (
        _groupings_cache["data"] is not None
        and (now_mono - float(_groupings_cache["timestamp"] or 0.0)) < _CACHE_TTL_S
    ):
        return _groupings_cache["data"]

    try:
        redis = await _rc.get_shared_async_redis()
        if redis is not None:
            cached_raw = await _rc.bounded_redis_call(lambda: redis.get(_GROUPINGS_REDIS_KEY))
            if cached_raw:
                payload = json.loads(cached_raw)
                _groupings_cache["data"] = payload
                _groupings_cache["timestamp"] = now_mono
                return payload
    except Exception:
        logger.debug("evals groupings redis read skipped", exc_info=True)

    try:
        rows = (
            await db.execute(
                select(RankingJudgment).where(
                    RankingJudgment.surface == MACHINERY_PROPOSAL_SURFACE,
                )
            )
        ).scalars().all()
    except Exception as exc:
        logger.warning("evals groupings DB read failed: %s", exc)
        raise HTTPException(status_code=503, detail="Groupings evals unavailable") from exc

    feedback_rows: list[dict[str, Any]] = []
    latest_dt: datetime | None = None
    for row in sorted(
        rows,
        key=lambda r: _utc_sort_key(getattr(r, "created_at", None), getattr(r, "id", None)),
    ):
        meta = row.label_metadata if isinstance(getattr(row, "label_metadata", None), dict) else {}
        gid = str(meta.get("grouping_id") or getattr(row, "market_name", "") or "").strip()
        label = str(getattr(row, "label", "") or "").strip().lower()
        if not gid or label not in VALID_PROPOSAL_LABELS:
            continue
        dt = getattr(row, "created_at", None)
        feedback_rows.append(
            {
                "grouping_id": gid,
                "label": label,
                "review_day": meta.get("review_day"),
                "created_at": dt,
            }
        )
        if dt is not None:
            aware = _utc_sort_key(dt, 0)[0]
            if latest_dt is None or aware > latest_dt:
                latest_dt = aware

    overall = compute_keep_rate_by_day(feedback_rows)["overall"]
    total = int(overall.get("total") or 0)
    if total <= 0 or latest_dt is None:
        raise HTTPException(status_code=503, detail="Groupings evals not graded yet")

    payload = {
        "as_of": latest_dt.isoformat(),
        "total": total,
        "keep": int(overall.get("keep") or 0),
        "kill": int(overall.get("kill") or 0),
        "keep_rate": float(overall.get("keep_rate") or 0.0),
    }

    _groupings_cache["data"] = payload
    _groupings_cache["timestamp"] = now_mono
    try:
        redis = await _rc.get_shared_async_redis()
        if redis is not None:
            await _rc.bounded_redis_call(
                lambda: redis.set(_GROUPINGS_REDIS_KEY, json.dumps(payload), ex=int(_CACHE_TTL_S))
            )
    except Exception:
        logger.debug("evals groupings redis write skipped", exc_info=True)

    return payload


@router.get("/evals/live-summary")
async def get_public_evals_live_summary(
    response: Response,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Cached, read-only public live summary feeding /evals and /admin.

    Zero secrets, zero private URLs, zero user data. Each section fails closed
    with ``status: "unavailable"`` instead of fabricating zeros when its backing
    source is missing or unreadable.
    """
    from app.services.evals_live_summary import (
        LIVE_SUMMARY_CACHE_TTL_S,
        LIVE_SUMMARY_REDIS_KEY,
        build_evals_live_summary,
    )

    now_mono = time.monotonic()
    if (
        _live_summary_cache["data"] is not None
        and now_mono < float(_live_summary_cache["expires_at"] or 0.0)
    ):
        has_any = _live_summary_has_available_section(_live_summary_cache["data"])
        response.headers["Cache-Control"] = "public, max-age=60" if has_any else "no-store"
        return _live_summary_cache["data"]

    try:
        redis = await _rc.get_shared_async_redis()
        if redis is not None:
            cached_res = await _rc.bounded_redis_call(lambda: redis.get(LIVE_SUMMARY_REDIS_KEY))
            cached_raw = cached_res.value if cached_res.is_ok else None
            if cached_raw:
                payload = json.loads(cached_raw)
                remaining_ttl: float | None = None
                if hasattr(redis, "ttl"):
                    ttl_res = await _rc.bounded_redis_call(
                        lambda: redis.ttl(LIVE_SUMMARY_REDIS_KEY)
                    )
                    ttl_val = ttl_res.value if ttl_res.is_ok else None
                    if isinstance(ttl_val, (int, float)) and not isinstance(ttl_val, bool):
                        if ttl_val > 0:
                            remaining_ttl = min(float(ttl_val), LIVE_SUMMARY_CACHE_TTL_S)
                        elif ttl_val != -1:
                            remaining_ttl = 0.0
                if remaining_ttl is None:
                    remaining_ttl = _remaining_ttl_from_as_of(payload, LIVE_SUMMARY_CACHE_TTL_S)
                if remaining_ttl is not None and remaining_ttl > 0.0:
                    has_any = _live_summary_has_available_section(payload)
                    if has_any:
                        _live_summary_cache["data"] = payload
                        _live_summary_cache["expires_at"] = now_mono + remaining_ttl
                        response.headers["Cache-Control"] = "public, max-age=60"
                        return payload
    except Exception:
        logger.debug("evals live-summary redis read skipped", exc_info=True)

    payload = await build_evals_live_summary(db)
    any_available = _live_summary_has_available_section(payload)
    if any_available:
        response.headers["Cache-Control"] = "public, max-age=60"
        _live_summary_cache["data"] = payload
        _live_summary_cache["expires_at"] = now_mono + LIVE_SUMMARY_CACHE_TTL_S
        try:
            redis = await _rc.get_shared_async_redis()
            if redis is not None:
                await _rc.bounded_redis_call(
                    lambda: redis.set(
                        LIVE_SUMMARY_REDIS_KEY,
                        json.dumps(payload),
                        ex=int(LIVE_SUMMARY_CACHE_TTL_S),
                    )
                )
        except Exception:
            logger.debug("evals live-summary redis write skipped", exc_info=True)
    else:
        response.headers["Cache-Control"] = "no-store"

    return payload
