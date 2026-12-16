"""Owner 'Fun pairings' (839: A) lookup helper — mirrors `fun_flag.py` without new DB columns."""

from __future__ import annotations

import re
from typing import Optional

from sqlalchemy import select, tuple_
from sqlalchemy.exc import OperationalError, ProgrammingError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import FuturesMarket, RankingGrade
from app.utils.fun_label_batch import FUN_PAIRS, fun_item_key, fun_manifest
from app.utils.guess_sheet_v3_pairings import canonical_pair_key

_DIRECT_NUMERIC_PAIR_RE = re.compile(r"^(?:fun|pair):(\d+):(\d+)$")


async def load_owner_great_pairings(db: AsyncSession) -> Optional[frozenset[tuple[int, int]]]:
    """Return canonical `(min_id, max_id)` market pairs graded `great` in `label-fun-pairs%`.

    Returns `None` only when `ranking_grades` is absent in minimal test schemas.
    """
    if not callable(getattr(db, "execute", None)):
        return None
    stmt = (
        select(RankingGrade.item_key, RankingGrade.grade)
        .where(
            RankingGrade.surface == "label_triage",
            RankingGrade.expert.is_(True),
            RankingGrade.slate_id.like(f"{FUN_PAIRS.removesuffix('-v1')}%"),
        )
        .order_by(RankingGrade.graded_at.desc(), RankingGrade.id.desc())
    )
    try:
        res = await db.execute(stmt)
    except (OperationalError, ProgrammingError):
        return None
    if res is None:
        return None
    rows = res.all()
    if not rows:
        return frozenset()

    latest_by_key: dict[str, str] = {}
    for item_key, grade in rows:
        key = str(item_key or "").strip()
        if not key or key in latest_by_key:
            continue
        latest_by_key[key] = str(grade or "").strip().casefold()

    great_keys = {k for k, g in latest_by_key.items() if g == "great"}
    if not great_keys:
        return frozenset()

    approved: set[tuple[int, int]] = set()
    _, manifest_pairs = fun_manifest()
    key_to_ext_pair: dict[str, tuple[tuple[str, str], tuple[str, str]]] = {
        fun_item_key(left, right): (left, right) for left, right in manifest_pairs
    }

    ext_pairs_needed: list[tuple[tuple[str, str], tuple[str, str]]] = []
    ext_identities: set[tuple[str, str]] = set()
    for key in great_keys:
        direct_match = _DIRECT_NUMERIC_PAIR_RE.match(key)
        if direct_match:
            a, b = int(direct_match.group(1)), int(direct_match.group(2))
            if a != b and a > 0 and b > 0:
                approved.add(canonical_pair_key(a, b))
            continue
        ext_pair = key_to_ext_pair.get(key)
        if ext_pair is not None:
            left, right = ext_pair
            ext_pairs_needed.append((left, right))
            ext_identities.add(left)
            ext_identities.add(right)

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
        id_by_ext: dict[tuple[str, str], int] = {
            (str(src), str(ext)): int(mid) for mid, src, ext in mkt_rows
        }
        for left, right in ext_pairs_needed:
            mid_a = id_by_ext.get(left)
            mid_b = id_by_ext.get(right)
            if mid_a is not None and mid_b is not None and mid_a != mid_b:
                approved.add(canonical_pair_key(mid_a, mid_b))

    return frozenset(approved)
