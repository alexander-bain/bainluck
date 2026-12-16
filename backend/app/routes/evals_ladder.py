"""Public /evals ladder human-grade counts — totals + newest date only (#14083)."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
import time
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import RankingGrade, RankingSlateSnapshot
from app.services import get_db
from app.utils import request_cache as _rc
from app.utils.game_cards_label_batch import BATCH_GAME_CARDS_TRIAGE
from app.utils.owner_card_ratings import (
    load_owner_card_ratings_rows,
    owner_statement_hash,
    parse_owner_rating_src,
)
from app.utils.unified_labeling import SURFACE_LABEL_TRIAGE

logger = logging.getLogger(__name__)

router = APIRouter()

_CACHE_TTL_S = 300.0
_REDIS_KEY = "evals:ladder_grades:v1"
_cache: dict[str, Any] = {"data": None, "timestamp": 0.0}

SURFACE_GROUPING = "grouping"


def _clear_evals_ladder_cache() -> None:
    _cache["data"] = None
    _cache["timestamp"] = 0.0


def _to_utc_iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    aware = dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
    return aware.isoformat()


def _summarize_rows(
    rows: list[Any],
    *,
    file_hashes: tuple[str, ...] = (),
    stmt_hashes: dict[tuple[str, str], str] | None = None,
) -> dict[str, Any]:
    keys: set[str] = set()
    covered_hashes: set[str] = set()
    latest: datetime | None = None
    for row in rows:
        ikey = str(getattr(row, "item_key", "") or "")
        sid = str(getattr(row, "slate_id", "") or "")
        if ikey:
            keys.add(ikey)
            if stmt_hashes and sid:
                h = stmt_hashes.get((sid, ikey))
                if h:
                    covered_hashes.add(h)
        dt = getattr(row, "graded_at", None)
        if dt is not None:
            aware = dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
            if latest is None or aware > latest:
                latest = aware
    extra_hashes = {h for h in file_hashes if h and h not in covered_hashes}
    return {
        "graded": len(keys) + len(extra_hashes),
        "latest_at": _to_utc_iso(latest),
    }


def _extract_candidate_statement(cand: dict[str, Any]) -> str:
    card = cand.get("card")
    if isinstance(card, dict):
        for field in ("headline", "title", "prompt"):
            val = str(card.get(field) or "").strip()
            if val:
                return val
    for field in ("statement", "title", "question", "prompt"):
        val = str(cand.get(field) or "").strip()
        if val:
            return val
    return ""


def _collect_snapshot_statement_hashes(snapshot_rows: list[Any]) -> dict[tuple[str, str], str]:
    out: dict[tuple[str, str], str] = {}
    for slate_id, candidates in snapshot_rows:
        sid = str(slate_id or "")
        if not sid or not isinstance(candidates, list):
            continue
        for cand in candidates:
            if not isinstance(cand, dict):
                continue
            ikey = str(cand.get("item_key") or "").strip()
            stmt = _extract_candidate_statement(cand)
            if ikey and stmt:
                out[(sid, ikey)] = owner_statement_hash(stmt)
    return out


@router.get("/evals/ladder-grades")
async def get_public_evals_ladder_grades(
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Return distinct graded count + newest grade date for Daily cards, Rodeo cards, and Groupings."""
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
        logger.debug("evals ladder redis read skipped", exc_info=True)

    try:
        daily_rows = (
            await db.execute(
                select(RankingGrade.slate_id, RankingGrade.item_key, RankingGrade.graded_at).where(
                    RankingGrade.surface == SURFACE_LABEL_TRIAGE,
                    RankingGrade.slate_id == BATCH_GAME_CARDS_TRIAGE,
                    or_(
                        RankingGrade.item_key.like("daily:%"),
                        RankingGrade.item_key.like("daily-draft:%"),
                    ),
                    RankingGrade.expert.is_(True),
                )
            )
        ).all()
        rodeo_rows = (
            await db.execute(
                select(RankingGrade.slate_id, RankingGrade.item_key, RankingGrade.graded_at).where(
                    RankingGrade.surface == SURFACE_LABEL_TRIAGE,
                    or_(
                        RankingGrade.slate_id.in_(
                            (
                                "label-rodeo-in-play-v1",
                                "label-rodeo-pair-v1",
                                "label-rodeo-pair-v2",
                            )
                        ),
                        and_(
                            RankingGrade.slate_id == BATCH_GAME_CARDS_TRIAGE,
                            RankingGrade.item_key.like("rodeo:%"),
                        ),
                    ),
                    RankingGrade.expert.is_(True),
                )
            )
        ).all()
        grouping_rows = (
            await db.execute(
                select(RankingGrade.slate_id, RankingGrade.item_key, RankingGrade.graded_at).where(
                    RankingGrade.surface == SURFACE_GROUPING,
                    RankingGrade.expert.is_(True),
                )
            )
        ).all()
    except Exception as exc:
        logger.warning("evals ladder grades DB read failed: %s", exc)
        raise HTTPException(status_code=503, detail="Ladder grades unavailable") from exc

    owner_rows = load_owner_card_ratings_rows()
    daily_file_hashes = tuple(
        str(r.get("h") or "").strip().lower()
        for r in owner_rows
        if parse_owner_rating_src(str(r.get("src") or ""))[0] == "daily"
    )
    rodeo_file_hashes = tuple(
        str(r.get("h") or "").strip().lower()
        for r in owner_rows
        if parse_owner_rating_src(str(r.get("src") or ""))[0] == "rodeo"
    )
    stmt_hashes: dict[tuple[str, str], str] = {}
    if daily_file_hashes or rodeo_file_hashes:
        try:
            snap_rows = (
                await db.execute(
                    select(RankingSlateSnapshot.slate_id, RankingSlateSnapshot.candidates).where(
                        RankingSlateSnapshot.slate_id.in_(
                            (
                                BATCH_GAME_CARDS_TRIAGE,
                                "label-rodeo-in-play-v1",
                                "label-rodeo-pair-v1",
                                "label-rodeo-pair-v2",
                            )
                        )
                    )
                )
            ).all()
            stmt_hashes = _collect_snapshot_statement_hashes(list(snap_rows))
        except Exception:
            logger.debug("evals ladder snapshot lookup skipped", exc_info=True)

    payload = {
        "daily_cards": _summarize_rows(
            list(daily_rows),
            file_hashes=daily_file_hashes,
            stmt_hashes=stmt_hashes,
        ),
        "rodeo_cards": _summarize_rows(
            list(rodeo_rows),
            file_hashes=rodeo_file_hashes,
            stmt_hashes=stmt_hashes,
        ),
        "groupings": _summarize_rows(list(grouping_rows)),
    }

    _cache["data"] = payload
    _cache["timestamp"] = now_mono
    try:
        redis = await _rc.get_shared_async_redis()
        if redis is not None:
            await _rc.bounded_redis_call(lambda: redis.set(_REDIS_KEY, json.dumps(payload), ex=int(_CACHE_TTL_S)))
    except Exception:
        logger.debug("evals ladder redis write skipped", exc_info=True)

    return payload
