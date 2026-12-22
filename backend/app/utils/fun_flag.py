"""832: Owner's 'Great' grade in 'Fun or not' acts as the fun flag (no new stored field)."""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import and_, or_, select, tuple_
from sqlalchemy.exc import DBAPIError, OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import FuturesMarket, RankingGrade

logger = logging.getLogger(__name__)

FUN_OR_NOT_SLATE_PREFIX = "label-fun-or-not"
FUN_FLAG_SURFACE = "label_triage"
FUN_FLAG_GRADE = "great"
TASTE_ARENA_SURFACE = "taste_arena_duel"
SYNTHETIC_STAGED_ID_MIN = 800_000_000
FALLBACK_DECK_IDS = frozenset(range(900_001, 900_009))


def _parse_real_arena_market_id(raw: Any) -> int | None:
    """Return a real ``FuturesMarket.id``, excluding staged (>=8e8) and fallback deck IDs."""
    if isinstance(raw, bool) or raw is None:
        return None
    if isinstance(raw, int):
        mid = raw
    elif isinstance(raw, str) and raw.strip().isdigit():
        mid = int(raw.strip())
    else:
        return None
    if 0 < mid < SYNTHETIC_STAGED_ID_MIN and mid not in FALLBACK_DECK_IDS:
        return mid
    return None


def _resolve_single_owner_uid() -> int | None:
    """Return the unique built-in owner user ID when unambiguous, else ``None``."""
    from app.routes import admin_utils

    owner_ids = admin_utils.DEFAULT_ADMIN_USER_IDS
    if len(owner_ids) != 1:
        return None
    uid = next(iter(owner_ids))
    if isinstance(uid, bool) or not isinstance(uid, int):
        return None
    return int(uid)


def _is_intended_owner_arena_row(row: Any, owner_uid: int | None) -> bool:
    """Return True only when a ``taste_arena_duel`` row comes from the designated owner."""
    if owner_uid is None:
        return False
    served = getattr(row, "served_card_json", None)
    if not isinstance(served, dict):
        return False
    raw_uid = served.get("user_id")
    if raw_uid is None or isinstance(raw_uid, bool) or isinstance(raw_uid, float):
        return False
    if isinstance(raw_uid, str):
        if not raw_uid.strip().isdigit():
            return False
        row_uid = int(raw_uid.strip())
    elif isinstance(raw_uid, int):
        row_uid = raw_uid
    else:
        return False
    if row_uid != int(owner_uid):
        return False
    grader = getattr(row, "grader", None)
    if grader is not None:
        grader_str = str(grader).strip()
        if grader_str.startswith("user:") and grader_str != f"user:{owner_uid}":
            return False
    return True


def _extract_arena_duel_signal(row: Any) -> tuple[int | None, int | None, str, set[str]]:
    """Extract ``(mid_a, mid_b, verdict, issue_tags)`` from a ``taste_arena_duel`` row."""
    served = getattr(row, "served_card_json", None)
    if not isinstance(served, dict):
        served = {}
    mid_a = _parse_real_arena_market_id(served.get("card_a_id"))
    mid_b = _parse_real_arena_market_id(served.get("card_b_id"))
    if mid_a is None or mid_b is None:
        ikey = str(getattr(row, "item_key", "") or "").strip()
        if ":" in ikey:
            parts = ikey.split(":")
            if len(parts) == 2:
                if mid_a is None:
                    mid_a = _parse_real_arena_market_id(parts[0])
                if mid_b is None:
                    mid_b = _parse_real_arena_market_id(parts[1])

    verdict = str(served.get("verdict") or "").strip().lower()
    if not verdict:
        grade = str(getattr(row, "grade", "") or "").strip().lower()
        if grade == "great":
            verdict = "both_great"
        elif grade == "dull":
            verdict = "both_dull"

    raw_tags = served.get("issue_tags")
    issue_tags: set[str] = set()
    if isinstance(raw_tags, (list, tuple, set)):
        issue_tags = {str(t).strip().lower() for t in raw_tags if str(t).strip()}
    return mid_a, mid_b, verdict, issue_tags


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


async def _execute_in_savepoint(db: AsyncSession, stmt: Any) -> Any:
    """Execute a read inside a savepoint when supported so missing-table errors never abort the caller's tx."""
    if hasattr(db, "begin_nested"):
        async with db.begin_nested():
            return await db.execute(stmt)
    return await db.execute(stmt)


async def load_fun_flagged_market_ids(db: AsyncSession | None) -> set[int]:
    """Return ``FuturesMarket.id`` values whose latest owner grade is ``great`` (Fun or not + Taste Arena)."""
    if db is None:
        return set()
    stmt = (
        select(
            RankingGrade.surface,
            RankingGrade.slate_id,
            RankingGrade.item_key,
            RankingGrade.grade,
            RankingGrade.grader,
            RankingGrade.served_card_json,
            RankingGrade.graded_at,
            RankingGrade.id,
        )
        .where(
            RankingGrade.expert.is_(True),
            or_(
                and_(
                    RankingGrade.surface == FUN_FLAG_SURFACE,
                    RankingGrade.slate_id.like(f"{FUN_OR_NOT_SLATE_PREFIX}%"),
                ),
                RankingGrade.surface == TASTE_ARENA_SURFACE,
            ),
        )
        .order_by(RankingGrade.graded_at.asc(), RankingGrade.id.asc())
    )
    try:
        rows = (await _execute_in_savepoint(db, stmt)).all()
    except (OperationalError, DBAPIError) as exc:
        if _is_missing_table_error(exc):
            return set()
        raise

    owner_uid = _resolve_single_owner_uid()
    latest_by_key: dict[str, str] = {}
    latest_seq_by_key: dict[str, int] = {}
    for seq, row in enumerate(rows):
        surface = str(getattr(row, "surface", FUN_FLAG_SURFACE) or FUN_FLAG_SURFACE).strip().lower()
        if surface == TASTE_ARENA_SURFACE:
            if not _is_intended_owner_arena_row(row, owner_uid):
                continue
            mid_a, mid_b, verdict, issue_tags = _extract_arena_duel_signal(row)
            if verdict == "both_dull":
                for mid in (mid_a, mid_b):
                    if mid is not None:
                        key = str(mid)
                        latest_by_key[key] = "dull"
                        latest_seq_by_key[key] = seq
            elif verdict == "both_great" and not issue_tags:
                for mid in (mid_a, mid_b):
                    if mid is not None:
                        key = str(mid)
                        latest_by_key[key] = FUN_FLAG_GRADE
                        latest_seq_by_key[key] = seq
            continue

        ikey = str(getattr(row, "item_key", "") or "").strip()
        grade = str(getattr(row, "grade", "") or "").strip().lower()
        if ikey:
            latest_by_key[ikey] = grade
            latest_seq_by_key[ikey] = seq

    direct_ids: set[int] = set()
    venue_ext_seq: dict[tuple[str, str], int] = {}
    for ikey, grade in latest_by_key.items():
        if grade != FUN_FLAG_GRADE:
            continue
        mid, vkey = _parse_fun_item_key(ikey)
        if mid is not None:
            direct_ids.add(mid)
        elif vkey is not None:
            seq = latest_seq_by_key.get(ikey, -1)
            if seq >= venue_ext_seq.get(vkey, -1):
                venue_ext_seq[vkey] = seq

    if venue_ext_seq:
        unique_vkeys = list(venue_ext_seq.keys())
        vstmt = select(FuturesMarket.id, FuturesMarket.source, FuturesMarket.external_id).where(
            tuple_(FuturesMarket.source, FuturesMarket.external_id).in_(unique_vkeys)
        )
        try:
            matched_rows = (await _execute_in_savepoint(db, vstmt)).all()
            for row in matched_rows:
                mid = row[0] if isinstance(row, (tuple, list)) else getattr(row, "id", None)
                if mid is None:
                    continue
                mid_int = int(mid)
                # Respect a newer numeric revocation (e.g. taste_arena_duel both_dull).
                if latest_by_key.get(str(mid_int)) != FUN_FLAG_GRADE and str(mid_int) in latest_by_key:
                    src = str(row[1] if isinstance(row, (tuple, list)) else getattr(row, "source", "")).strip().lower()
                    ext = str(row[2] if isinstance(row, (tuple, list)) else getattr(row, "external_id", "")).strip()
                    if latest_seq_by_key.get(str(mid_int), -1) > venue_ext_seq.get((src, ext), -1):
                        continue
                direct_ids.add(mid_int)
        except (OperationalError, DBAPIError) as exc:
            if not _is_missing_table_error(exc):
                raise

    return direct_ids
