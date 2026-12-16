"""832: Owner's 'Great' grade in 'Fun or not' acts as the fun flag (no new stored field)."""

from __future__ import annotations

import logging
from typing import Iterable

from sqlalchemy import select, tuple_
from sqlalchemy.exc import DBAPIError, OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import FuturesMarket, RankingGrade

logger = logging.getLogger(__name__)

FUN_OR_NOT_SLATE_PREFIX = "label-fun-or-not"
FUN_FLAG_SURFACE = "label_triage"
FUN_FLAG_GRADE = "great"


def _is_missing_table_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return "no such table" in msg or "undefinedtable" in msg or "does not exist" in msg


def _parse_fun_item_key(item_key: str) -> tuple[int | None, tuple[str, str] | None]:
    """Parse ``item_key`` into either a numeric ``FuturesMarket.id`` or ``(source, external_id)``."""
    raw = str(item_key or "").strip()
    if not raw:
        return None, None
    if raw.startswith("fun:"):
        rest = raw[4:]
        if ":" in rest:
            src, ext = rest.split(":", 1)
            if src.strip() and ext.strip():
                return None, (src.strip().lower(), ext.strip())
        elif rest.isdigit():
            return int(rest), None
    if raw.startswith("market:") and raw[7:].isdigit():
        return int(raw[7:]), None
    if raw.isdigit():
        return int(raw), None
    if ":" in raw:
        src, ext = raw.split(":", 1)
        if src.strip().lower() in ("kalshi", "polymarket") and ext.strip():
            return None, (src.strip().lower(), ext.strip())
    return None, None


async def load_fun_flagged_market_ids(db: AsyncSession | None) -> set[int]:
    """Return ``FuturesMarket.id`` values whose latest owner 'Fun or not' grade is ``great``."""
    if db is None or not hasattr(db, "get_bind"):
        return set()
    try:
        rows = (
            await db.execute(
                select(
                    RankingGrade.slate_id,
                    RankingGrade.item_key,
                    RankingGrade.grade,
                    RankingGrade.graded_at,
                    RankingGrade.id,
                )
                .where(
                    RankingGrade.surface == FUN_FLAG_SURFACE,
                    RankingGrade.expert.is_(True),
                    RankingGrade.slate_id.like(f"{FUN_OR_NOT_SLATE_PREFIX}%"),
                )
                .order_by(RankingGrade.graded_at.asc(), RankingGrade.id.asc())
            )
        ).all()
    except (OperationalError, DBAPIError) as exc:
        if _is_missing_table_error(exc):
            if hasattr(db, "rollback"):
                try:
                    await db.rollback()
                except Exception:
                    pass
            return set()
        raise

    latest_by_key: dict[str, str] = {}
    for row in rows:
        ikey = str(getattr(row, "item_key", "") or "").strip()
        grade = str(getattr(row, "grade", "") or "").strip().lower()
        if ikey:
            latest_by_key[ikey] = grade

    direct_ids: set[int] = set()
    venue_ext_keys: list[tuple[str, str]] = []
    for ikey, grade in latest_by_key.items():
        if grade != FUN_FLAG_GRADE:
            continue
        mid, vkey = _parse_fun_item_key(ikey)
        if mid is not None:
            direct_ids.add(mid)
        elif vkey is not None:
            venue_ext_keys.append(vkey)

    if venue_ext_keys:
        unique_vkeys: Iterable[tuple[str, str]] = list(dict.fromkeys(venue_ext_keys))
        try:
            matched_ids = (
                await db.execute(
                    select(FuturesMarket.id).where(
                        tuple_(FuturesMarket.source, FuturesMarket.external_id).in_(list(unique_vkeys))
                    )
                )
            ).scalars().all()
            for mid in matched_ids:
                if mid is not None:
                    direct_ids.add(int(mid))
        except (OperationalError, DBAPIError) as exc:
            if not _is_missing_table_error(exc):
                raise
            if hasattr(db, "rollback"):
                try:
                    await db.rollback()
                except Exception:
                    pass

    return direct_ids
