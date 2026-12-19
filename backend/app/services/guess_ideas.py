"""Independent practice judgments, delivered in short sets in the existing inbox."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping, Sequence
from functools import lru_cache
from pathlib import Path
from typing import Any

from fastapi import HTTPException, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import FuturesMarket
from app.routes.admin_utils import account_access_level, account_user_id
from app.services import cu_label_inbox as inbox, fun_night, fun_race
from app.utils import daily_label_set, fresh_picks
from app.utils.daily_label_set import (
    is_placeholder_card_text,
    normalize_label_category,
)
from app.utils.fun_choices import _CHANCE
from app.utils.fun_label_batch import IDEAS_PREFIX, fun_item_key, strip_wording_suffix
from app.utils.outside_test_set import KEEP_FIX_DROP_CHOICES, KEEP_FIX_DROP_INSTRUCTIONS
from app.utils.unified_labeling import SURFACE_LABEL_TRIAGE, _triage_card

PATH = Path(__file__).resolve().parents[2] / "data/labeling/guess_ideas_852.json"


# The remaining archive block was offered without a private singles screen.
# Retire it from the owner queue without deleting a slate or renumbering votes.
ARCHIVE_CLOSED = frozenset(f"{IDEAS_PREFIX}{i:02d}" for i in range(11, 16))


@lru_cache(maxsize=1)
def groups() -> dict[str, tuple]:
    return {
        f"{IDEAS_PREFIX}{i:02d}": tuple(map(tuple, rows))
        for i, rows in enumerate(json.loads(PATH.read_text()), 1)
    }


def worded_item_key(identity: tuple[str, str], title: str) -> str:
    """Bind exact stripped displayed wording to the underlying practice item key."""
    base = fun_item_key(identity)
    digest = hashlib.sha256(title.strip().encode("utf-8")).hexdigest()[:16]
    return f"{base}@w:{digest}"


def match_completed_keys(
    spec: Mapping[str, Any], saved_keys: Iterable[str]
) -> set[str]:
    """Map prior saved keys (legacy or earlier wording) onto matching current spec items."""
    raw = {str(k) for k in saved_keys if k}
    if not raw:
        return set()
    saved_bases = {strip_wording_suffix(k) for k in raw}
    matched = set(raw)
    for it in spec.get("real_items") or ():
        cur = str(it.get("item_key") or "")
        if cur and strip_wording_suffix(cur) in saved_bases:
            matched.add(cur)
    return matched


_RAW_GRADE_TO_IDEAS_BUCKET: dict[str, str] = {
    "great": "great",
    "keep": "plain_keep",
    "fix": "fix",
    "dull": "dull",
    "drop": "drop",
}


def summarize_grades(
    batch_id: str,
    spec: Mapping[str, Any],
    decoded_rows: Sequence[Mapping[str, Any]],
    *,
    grader: str | None,
) -> dict[str, Any]:
    """Summarize one grader's practice singles with Great and plain Keep kept apart."""
    spec_bases = {
        strip_wording_suffix(str(it["item_key"]))
        for it in (spec.get("real_items") or ())
        if it.get("item_key")
    }
    clean_grader = str(grader or "").strip()
    latest_by_base: dict[str, str] = {}
    if clean_grader:
        ordered = sorted(
            decoded_rows,
            key=lambda row: str(row.get("graded_at") or ""),
        )
        for row in ordered:
            if str(row.get("grader") or "").strip() != clean_grader:
                continue
            base = strip_wording_suffix(str(row.get("item_key") or ""))
            if base not in spec_bases:
                continue
            raw_grade = str(row.get("grade") or "").strip().lower()
            if raw_grade in _RAW_GRADE_TO_IDEAS_BUCKET:
                latest_by_base[base] = raw_grade

    counts = {
        "great": 0,
        "plain_keep": 0,
        "fix": 0,
        "dull": 0,
        "drop": 0,
    }
    for raw_grade in latest_by_base.values():
        counts[_RAW_GRADE_TO_IDEAS_BUCKET[raw_grade]] += 1

    return {
        "batch_id": batch_id,
        "grader": clean_grader or None,
        "counts": counts,
        "answered_items": len(latest_by_base),
        "total_items": len(spec_bases),
    }


async def assigned(db: AsyncSession, request: Request) -> bool:
    uid = account_user_id(request)
    if not uid:
        return False
    level = account_access_level(request)
    if level == "owner":
        return True
    if level != "labeler":
        return False
    book, _ = await inbox.load(db, uid)
    return book.get("guess_ideas") is True


async def specs(
    db: AsyncSession, allowed: list[str] | None, only: str | None = None
) -> list[dict]:
    # The catalog supplies display text. Never use an id reassigned to a
    # different source, a placeholder, or an unknown category.
    sets = {k: v for k, v in groups().items() if only is None or k == only}
    ids = [mid for rows in sets.values() for _, _, mid in rows]
    if not ids:
        return []
    result = await db.execute(
        select(
            FuturesMarket.id,
            FuturesMarket.source,
            FuturesMarket.external_id,
            FuturesMarket.name,
            FuturesMarket.llm_sport_category,
        ).where(FuturesMarket.id.in_(ids))
    )
    current = {
        (venue, ext, mid): (name.strip(), normalize_label_category(topic))
        for mid, venue, ext, name, topic in result.all()
        if not is_placeholder_card_text(name) and not _CHANCE.search(name)
    }
    out = []
    for batch, identities in sets.items():
        items = []
        for identity in identities:
            if identity not in current:
                continue
            title, category = current[identity]
            if not category or (allowed and category not in allowed):
                continue
            item = _triage_card(
                item_key=worded_item_key(identity[:2], title),
                title=title,
                headline=None,
                category=category,
                date_line="",
                layout="bare",
                preview_rows=[],
                what_to_check=[],
                footer_note="From the archive. Judge the idea as if the outcome were still open.",
            )
            item["prompt"] = "Would you want to guess the chance?"
            items.append(item)
        if not items:
            continue
        label = f"Would you play? · Set {int(batch.removeprefix(IDEAS_PREFIX))}"
        out.append(
            dict(
                batch_id=batch,
                surface=SURFACE_LABEL_TRIAGE,
                question_kind="keep_fix_drop",
                title=label,
                short_label=label,
                used_for="Tests which picks you enjoy. Each set helps us compare two ways to choose them.",
                intro="Think back to before the outcome was known. Would you play?",
                instructions=list(KEEP_FIX_DROP_INSTRUCTIONS),
                choices=list(KEEP_FIX_DROP_CHOICES),
                custom_mixer="sequential",
                allow_market_repeats=True,
                examples=[],
                real_items=items,
                planted_items=[],
                known_clean_items=[],
            )
        )
    return out


async def resolve(
    db: AsyncSession, request: Request | None, batch: str, allowed: list[str] | None
) -> dict:
    if request is not None and await assigned(db, request):
        if batch.startswith(fun_race.PREFIX):
            try:
                spec = await fun_night.blind_spec(
                    db, daily_label_set.today_daily_date_str(), allowed
                )
            except fresh_picks.Incomplete:
                raise HTTPException(409, "This set is unavailable.") from None
            if not spec or batch != spec["batch_id"]:
                raise HTTPException(404, "No current assignment.")
            return spec
        match = await specs(db, allowed, batch)
        if match:
            return match[0]
    raise HTTPException(404, "No current assignment.")


def window(options: list[dict], *, owner: bool = False) -> list[dict]:
    """Keep one next set within reach without filling the screen with the backlog."""
    waiting = 0
    visible = []
    for option in options:
        if option["batch_id"].startswith(IDEAS_PREFIX):
            if (
                owner
                and option["batch_id"] in ARCHIVE_CLOSED
                and option["completed_count"] < option["total_items"]
            ):
                continue
            if not option["total_items"]:
                continue
            if option["completed_count"] < option["total_items"]:
                waiting += 1
                if waiting > 2:
                    continue
        visible.append(option)
    return visible
