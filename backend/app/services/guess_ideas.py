"""Independent practice judgments, delivered in short sets in the existing inbox."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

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
from app.utils.fun_label_batch import IDEAS_PREFIX, fun_item_key
from app.utils.outside_test_set import KEEP_FIX_DROP_CHOICES, KEEP_FIX_DROP_INSTRUCTIONS
from app.utils.unified_labeling import SURFACE_LABEL_TRIAGE, _triage_card

EXTRA = IDEAS_PREFIX + "extra-01"
PATH = Path(__file__).resolve().parents[2] / "data/labeling/guess_ideas_852.json"


# The remaining archive block was offered without a private singles screen.
# Retire it from the owner queue without deleting a slate or renumbering votes.
ARCHIVE_CLOSED = frozenset(f"{IDEAS_PREFIX}{i:02d}" for i in range(11, 16))


@lru_cache(maxsize=1)
def groups() -> dict[str, tuple]:
    # Keep the original sets and all existing answer keys stable. The
    # independent sample follows the first five-set checkpoint.
    result = {}
    for i, rows in enumerate(json.loads(PATH.read_text()), 1):
        result[f"{IDEAS_PREFIX}{i:02d}"] = tuple(map(tuple, rows))
        if i == 5:
            sample = json.loads(
                PATH.with_name("guess_ideas_extra_852.json").read_text()
            )
            result[EXTRA] = tuple(map(tuple, sample))
    return result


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
                item_key=fun_item_key(identity[:2]),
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
        # A shortened sample could favor either method. Never fill a gap
        # with a different identity or count a partial sample as complete.
        if not items or (batch == EXTRA and len(items) != len(identities)):
            continue
        label = (
            "Would you play? · Extra set"
            if batch == EXTRA
            else f"Would you play? · Set {int(batch.removeprefix(IDEAS_PREFIX))}"
        )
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
