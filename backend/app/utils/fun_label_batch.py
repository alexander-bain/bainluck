"""Owner fun sets (832). Round two contains only mixed catalog identities."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from sqlalchemy import select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import FuturesMarket
from app.utils.daily_label_set import is_placeholder_card_text
from app.utils.outside_test_set import KEEP_FIX_DROP_CHOICES, KEEP_FIX_DROP_INSTRUCTIONS
from app.utils.unified_labeling import (
    SURFACE_LABEL_TRIAGE,
    _compare_card,
    _reader_card_side,
    _triage_card,
)

FUN_SINGLES = "label-fun-or-not-v1"
FUN_PAIRS = "label-fun-pairs-v1"
FUN_ROUND_TWO = "label-fun-or-not-v2"
FUN_BATCHES = (FUN_SINGLES, FUN_PAIRS, FUN_ROUND_TWO)
MANIFEST = Path(__file__).resolve().parents[2] / "data/labeling/fun_markets_832.json"
ROUND_TWO_MANIFEST = MANIFEST.with_name("fun_markets_round_2.json")
Market = tuple[str, str]


def fun_item_key(*markets: Market) -> str:
    """Stable for both finders, reversed pairs and catalog title corrections."""
    if len(markets) == 1:
        venue, external_id = markets[0]
        # 832 product lookup includes every grade, even on reserved rows.
        return f"fun:{venue}:{external_id}"
    identity = json.dumps(sorted(markets), separators=(",", ":"))
    return "fun-" + hashlib.sha256(identity.encode()).hexdigest()


def fun_reserved(batch_id: str, item_key: str) -> bool:
    """Call 362 split. Only practice readers filter. Product flags use all grades."""
    return (
        batch_id in FUN_BATCHES
        and hashlib.sha256(item_key.encode()).hexdigest()[0] in "0123"
    )


def fun_manifest() -> tuple[dict[Market, set[str]], dict[tuple[Market, Market], str]]:
    data = json.loads(MANIFEST.read_text())
    singles: dict[Market, set[str]] = {}
    pairs: dict[tuple[Market, Market], str] = {}
    for finder in ("S", "D"):
        for venue, external_id in data[finder]:
            singles.setdefault((venue, external_id), set()).add(finder)
    for relation, left, right in data["pairs"]:
        a, b = sorted((tuple(left), tuple(right)))
        if a == b or not relation.strip():
            raise ValueError("Expected two distinct markets and a class")
        pairs.setdefault((a, b), relation)
    return singles, pairs


def _spec(batch_id: str, items: list[dict[str, Any]]) -> dict[str, Any]:
    pair = batch_id == FUN_PAIRS
    title = {
        FUN_PAIRS: "Fun pairings",
        FUN_SINGLES: "Fun or not",
        FUN_ROUND_TWO: "Fun or not · round 2",
    }[batch_id]
    return {
        "batch_id": batch_id,
        "surface": SURFACE_LABEL_TRIAGE,
        "question_kind": "keep_fix_drop",
        "title": title,
        "short_label": title,
        "used_for": "Helps pick markets for Daily and Rodeo.",
        "intro": (
            "Grade the two markets together. Would the connection make you want to play?"
            if pair
            else "Would you want to guess the chance of this happening?"
        ),
        "instructions": list(KEEP_FIX_DROP_INSTRUCTIONS),
        "choices": list(KEEP_FIX_DROP_CHOICES),
        "custom_mixer": "sequential",
        "skip_category_filter": True,
        "examples": [],
        "real_items": sorted(
            items,
            key=lambda item: hashlib.sha256(
                ("order:" + item["item_key"]).encode()
            ).digest(),
        ),
        "planted_items": [],
        "known_clean_items": [],
    }


async def load_fun_specs(db: AsyncSession) -> dict[str, dict[str, Any]]:
    """One indexed lookup for all sets. Omit missing titles, never half a pair."""
    singles, pairs = fun_manifest()
    round_two = {
        (venue, key) for venue, key in json.loads(ROUND_TWO_MANIFEST.read_text())
    }
    round_two.difference_update(singles)
    ids = round_two.union(singles, *pairs)
    result = await db.execute(
        select(
            FuturesMarket.source, FuturesMarket.external_id, FuturesMarket.name
        ).where(
            tuple_(FuturesMarket.source, FuturesMarket.external_id).in_(sorted(ids))
        )
    )
    titles = {
        (venue, external_id): name.strip()
        for venue, external_id, name in result.all()
        if not is_placeholder_card_text(name)
    }

    def single_items(markets: Iterable[Market]) -> list[dict[str, Any]]:
        items = []
        for market in markets:
            if market not in titles:
                continue
            item = _triage_card(
                item_key=fun_item_key(market),
                title=titles[market],
                headline=None,
                category="",
                date_line="",
                layout="bare",
                preview_rows=[],
                what_to_check=[],
            )
            item["prompt"] = "Would this be fun to play?"
            items.append(item)
        return items

    def side(label: str, market: Market) -> dict[str, Any]:
        return _reader_card_side(
            label=label,
            category="",
            eyebrow_date="",
            title=titles[market],
            layout="bare",
            preview_rows=[],
        )

    pair_items = []
    for (left, right), relation in pairs.items():
        if left not in titles or right not in titles:
            continue
        item = _compare_card(
            item_key=fun_item_key(left, right),
            prompt="Would these be fun together?",
            context_line=relation.replace("-", " ").capitalize(),
            card_a=side("A", left),
            card_b=side("B", right),
            what_to_check=[],
        )
        item["card"]["layout"] = "fun_pair"
        pair_items.append(item)
    return {
        FUN_SINGLES: _spec(FUN_SINGLES, single_items(singles)),
        FUN_PAIRS: _spec(FUN_PAIRS, pair_items),
        FUN_ROUND_TWO: _spec(FUN_ROUND_TWO, single_items(round_two)),
    }
