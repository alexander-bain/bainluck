"""Owner 'Fun pairings' (839: A) lookup helper — mirrors `fun_flag.py` without new DB columns."""

from __future__ import annotations

import logging
import re
from typing import Any, Optional

from sqlalchemy import and_, or_, select, tuple_
from sqlalchemy.exc import OperationalError, ProgrammingError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import FuturesMarket, RankingGrade
from app.utils.fun_flag import (
    TASTE_ARENA_SURFACE,
    _extract_arena_duel_signal,
    _is_intended_owner_arena_row,
    _resolve_single_owner_uid,
)
from app.utils.fun_label_batch import FUN_PAIRS, fun_item_key, fun_manifest
from app.utils.guess_sheet_v3_pairings import canonical_pair_key

logger = logging.getLogger(__name__)
_DIRECT_NUMERIC_PAIR_RE = re.compile(r"^(?:fun|pair):(\d+):(\d+)$")


async def load_owner_great_pairings(db: AsyncSession) -> Optional[frozenset[tuple[int, int]]]:
    """Return canonical `(min_id, max_id)` market pairs graded `great` in `label-fun-pairs%` or explicit `taste_arena_duel` pair judgments.

    Fails closed (`frozenset()` with warning) on DB read errors/timeouts so `839: A` gates stay
    enabled. Returns `None` only for in-memory mock DBs or SQLite test schemas lacking
    `ranking_grades`.
    """
    if not callable(getattr(db, "execute", None)):
        return None
    stmt = (
        select(
            RankingGrade.item_key,
            RankingGrade.grade,
            RankingGrade.surface,
            RankingGrade.served_card_json,
            RankingGrade.grader,
        )
        .where(
            RankingGrade.expert.is_(True),
            or_(
                and_(
                    RankingGrade.surface == "label_triage",
                    RankingGrade.slate_id.like(f"{FUN_PAIRS.removesuffix('-v1')}%"),
                ),
                RankingGrade.surface == TASTE_ARENA_SURFACE,
            ),
        )
        .order_by(RankingGrade.graded_at.desc(), RankingGrade.id.desc())
    )
    try:
        res = await db.execute(stmt)
    except (OperationalError, ProgrammingError, SQLAlchemyError, TimeoutError) as exc:
        msg = str(exc).lower()
        if isinstance(exc, OperationalError) and "no such table" in msg and "ranking_grades" in msg:
            return None
        logger.warning(
            "load_owner_great_pairings failed (%s); failing closed with empty approved set",
            type(exc).__name__,
        )
        return frozenset()
    if res is None:
        return None
    rows = res.all()
    if not rows:
        return frozenset()

    owner_uid = _resolve_single_owner_uid()
    _, manifest_pairs = fun_manifest()
    key_to_ext_pair: dict[str, tuple[tuple[str, str], tuple[str, str]]] = {
        fun_item_key(left, right): (left, right) for left, right in manifest_pairs
    }

    # Pass 1: parse ALL rows (preserving descending order) and collect ALL Classic
    # ext_identities (positive AND negative) for canonical (min_id, max_id) reconciliation.
    parsed_events: list[tuple[str, Any]] = []
    ext_identities: set[tuple[str, str]] = set()
    for row in rows:
        # Preserve compatibility with 2-tuple mock rows (item_key, grade)
        if isinstance(row, (tuple, list)) and len(row) == 2 and not hasattr(row, "surface"):
            item_key, grade = row[0], row[1]
            surface = "label_triage"
            served_card_json: Any = None
            grader: Any = None
        else:
            item_key = getattr(row, "item_key", row[0])
            grade = getattr(row, "grade", row[1])
            surface = getattr(row, "surface", row[2] if len(row) >= 3 else "label_triage")
            served_card_json = getattr(
                row, "served_card_json", row[3] if len(row) >= 4 else None
            )
            grader = getattr(row, "grader", row[4] if len(row) >= 5 else None)

        surface_norm = str(surface or "label_triage").strip().casefold()
        if surface_norm == TASTE_ARENA_SURFACE:
            class _RowProxy:
                pass

            proxy = _RowProxy()
            proxy.item_key = item_key  # type: ignore[attr-defined]
            proxy.grade = grade  # type: ignore[attr-defined]
            proxy.served_card_json = served_card_json  # type: ignore[attr-defined]
            proxy.grader = grader  # type: ignore[attr-defined]
            if not _is_intended_owner_arena_row(proxy, owner_uid):
                continue
            # Ruling 839: two favorable singles do NOT prove an explicit pair judgment.
            if not isinstance(served_card_json, dict) or served_card_json.get("pair_judgment") is not True:
                continue
            mid_a, mid_b, verdict, issue_tags = _extract_arena_duel_signal(proxy)
            if mid_a is None or mid_b is None or mid_a == mid_b:
                continue
            if verdict not in ("both_great", "both_dull"):
                continue
            pair_key = canonical_pair_key(mid_a, mid_b)
            is_approved = verdict == "both_great" and not issue_tags
            parsed_events.append(("canonical", (pair_key, is_approved)))
            continue

        key = str(item_key or "").strip()
        if not key:
            continue
        is_great = str(grade or "").strip().casefold() == "great"
        direct_match = _DIRECT_NUMERIC_PAIR_RE.match(key)
        if direct_match:
            a, b = int(direct_match.group(1)), int(direct_match.group(2))
            if a != b and a > 0 and b > 0:
                parsed_events.append(("canonical", (canonical_pair_key(a, b), is_great)))
            continue
        ext_pair = key_to_ext_pair.get(key)
        if ext_pair is not None:
            left, right = ext_pair
            ext_identities.add(left)
            ext_identities.add(right)
            parsed_events.append(("ext", (left, right, is_great)))

    id_by_ext: dict[tuple[str, str], int] = {}
    if ext_identities:
        mkt_rows = (
            await db.execute(
                select(FuturesMarket.id, FuturesMarket.source, FuturesMarket.external_id).where(
                    tuple_(FuturesMarket.source, FuturesMarket.external_id).in_(
                        sorted(ext_identities)
                    )
                )
            )
        ).all()
        id_by_ext = {
            (str(src), str(ext)): int(mid) for mid, src, ext in mkt_rows
        }

    # Pass 2: newest-verdict-wins across Classic + eligible non-practice Arena pairs
    # keyed by canonical (min_id, max_id) so conflicting judgments never union.
    latest_by_pair: dict[tuple[int, int], bool] = {}
    for kind, payload in parsed_events:
        if kind == "canonical":
            pair_key, is_approved = payload
        else:
            left, right, is_approved = payload
            mid_a = id_by_ext.get(left)
            mid_b = id_by_ext.get(right)
            if mid_a is None or mid_b is None or mid_a == mid_b:
                continue
            pair_key = canonical_pair_key(mid_a, mid_b)
        if pair_key not in latest_by_pair:
            latest_by_pair[pair_key] = is_approved

    return frozenset(pk for pk, ok in latest_by_pair.items() if ok)
