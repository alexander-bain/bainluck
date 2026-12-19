"""Owner fun sets (832). Round two contains only mixed catalog identities."""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from sqlalchemy import func, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import FuturesMarket, RankingGrade
from app.utils.daily_label_set import is_placeholder_card_text
from app.utils.outside_test_set import KEEP_FIX_DROP_CHOICES, KEEP_FIX_DROP_INSTRUCTIONS
from app.utils.unified_labeling import (
    SURFACE_LABEL_TRIAGE,
    _compare_card,
    _reader_card_side,
    _triage_card,
    encode_label_grade,
)

IDEAS_PREFIX = "label-guess-ideas-v1-"
FUN_SINGLES = "label-fun-or-not-v1"
FUN_PAIRS = "label-fun-pairs-v1"
FUN_ROUND_TWO = "label-fun-or-not-v2"
FUN_SECOND_LOOK = "label-fun-or-not-second-look-v1"
# Outside both live flag prefixes. This deck measures the existing finder.
FUN_BASELINE = "label-exceptional-baseline-v1"
FRESH_PREFIX = "label-exceptional-picks-"
FUN_BATCHES = (FUN_SINGLES, FUN_PAIRS, FUN_ROUND_TWO, FUN_SECOND_LOOK, FUN_BASELINE)
MANIFEST = Path(__file__).resolve().parents[2] / "data/labeling/fun_markets_832.json"
ROUND_TWO_MANIFEST = MANIFEST.with_name("fun_markets_round_2.json")
BASELINE_MANIFEST = MANIFEST.with_name("exceptional_baseline_852.json")
Market = tuple[str, str]


def fun_item_key(*markets: Market) -> str:
    """Stable for both finders, reversed pairs and catalog title corrections."""
    if len(markets) == 1:
        venue, external_id = markets[0]
        # 832 product lookup includes every grade, even on reserved rows.
        return f"fun:{venue}:{external_id}"
    identity = json.dumps(sorted(markets), separators=(",", ":"))
    return "fun-" + hashlib.sha256(identity.encode()).hexdigest()


_WORDING_SUFFIX_RE = re.compile(r"@w:[0-9a-f]{16}$")


def strip_wording_suffix(item_key: str) -> str:
    """Return the underlying market key without an optional ``@w:<16hex>`` wording tag."""
    return _WORDING_SUFFIX_RE.sub("", item_key)


def fun_reserved(batch_id: str, item_key: str) -> bool:
    """Call 362 split. Only practice readers filter. Product flags use all grades."""
    base_key = strip_wording_suffix(item_key)
    return (
        batch_id in FUN_BATCHES or batch_id.startswith((FRESH_PREFIX, IDEAS_PREFIX))
    ) and hashlib.sha256(base_key.encode()).hexdigest()[0] in "0123"


def matching_card_position(position: object, saved_position: object) -> bool:
    """Both positions must be integers within the inbox answer limits."""
    return (
        type(position) is int
        and type(saved_position) is int
        and 1 <= position <= 500
        and saved_position == position
    )


def saved_title_sha256(row: RankingGrade) -> str | None:
    """Identify the stored single-card wording. Never reconstruct a missing title."""
    saved = row.served_card_json
    if (
        row.surface != SURFACE_LABEL_TRIAGE
        or not isinstance(saved, dict)
        or "snapshot" in saved
        or saved.get("item_key") != row.item_key
        or saved.get("kind") != "keep_fix_drop"
        or not matching_card_position(row.position, saved.get("position"))
    ):
        return None
    card = saved.get("card")
    title = card.get("title") if isinstance(card, dict) else None
    if not isinstance(title, str) or not title.strip():
        return None
    return hashlib.sha256(title.encode("utf-8")).hexdigest()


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
        FUN_BASELINE: "Fun or not · new picks",
        FUN_SINGLES: "Fun or not",
        FUN_ROUND_TWO: "Fun or not · round 2",
        FUN_SECOND_LOOK: "Fun or not · second look",
    }[batch_id]
    return {
        "batch_id": batch_id,
        "surface": SURFACE_LABEL_TRIAGE,
        "question_kind": "keep_fix_drop",
        "title": title,
        "short_label": title,
        "used_for": (
            "Measures how often the shortlist finds a market you love."
            if batch_id == FUN_BASELINE
            else "Helps pick markets for Daily and Rodeo."
        ),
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


async def _round_one_keeps(db: AsyncSession, grader: str) -> set[str]:
    """Filter after choosing the owner's latest answer. Never fold Great into Keep."""
    ranked = (
        select(
            RankingGrade.item_key,
            RankingGrade.grade,
            func.row_number()
            .over(
                partition_by=RankingGrade.item_key,
                order_by=(RankingGrade.graded_at.desc(), RankingGrade.id.desc()),
            )
            .label("recency"),
        )
        .where(
            RankingGrade.grader == grader,
            RankingGrade.expert.is_(True),
            RankingGrade.surface == SURFACE_LABEL_TRIAGE,
            RankingGrade.slate_id == FUN_SINGLES,
        )
        .subquery()
    )
    result = await db.execute(
        select(ranked.c.item_key).where(
            ranked.c.recency == 1,
            ranked.c.grade == encode_label_grade(SURFACE_LABEL_TRIAGE, "keep"),
        )
    )
    return set(result.scalars())


def second_look_receipt(
    spec: dict[str, Any], latest: Iterable[dict[str, Any]]
) -> str | None:
    """Only show totals in the owner's inbox once every offered card is answered."""
    keys = {item["item_key"] for item in spec["real_items"]}
    answers = {
        row["item_key"]: row["grade"]
        for row in latest
        if row["expert"] and row["item_key"] in keys
    }
    if not keys or answers.keys() != keys:
        return None
    counts = Counter(answers.values())
    return (
        f"{counts['keep']} stayed Keep · {counts['great']} moved to Great · "
        f"{counts['dull']} moved to Dull"
    )


def single_items(
    titles: dict[Market, str], markets: Iterable[Market], *, reminder: str | None = None
) -> list[dict[str, Any]]:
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
            footer_note=reminder,
        )
        item["prompt"] = "Would this be fun to play?"
        items.append(item)
    return items


async def load_fun_specs(
    db: AsyncSession, *, owner_grader: str | None = None
) -> dict[str, dict[str, Any]]:
    """One indexed lookup for all sets. Omit missing titles, never half a pair."""
    singles, pairs = fun_manifest()
    round_two = {
        (venue, key) for venue, key in json.loads(ROUND_TWO_MANIFEST.read_text())
    }
    round_two.difference_update(singles)
    previous = round_two.union(singles, *pairs)
    baseline = {
        (venue, key): mid
        for venue, key, mid in json.loads(BASELINE_MANIFEST.read_text())
        if (venue, key) not in previous
    }
    ids = previous.union(baseline)
    result = await db.execute(
        select(
            FuturesMarket.source,
            FuturesMarket.external_id,
            FuturesMarket.name,
            FuturesMarket.id,
            FuturesMarket.status,
        ).where(
            tuple_(FuturesMarket.source, FuturesMarket.external_id).in_(sorted(ids))
        )
    )
    titles = {
        (venue, external_id): name.strip()
        for venue, external_id, name, mid, status in result.all()
        if not is_placeholder_card_text(name)
        if (venue, external_id) not in baseline
        or (
            baseline[(venue, external_id)] == mid
            and status == "open"
            and "%" not in name
        )
    }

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
    # Membership comes from round one only. A new answer must not move a card
    # out of this set or shift the positions of the remaining cards.
    kept = await _round_one_keeps(db, owner_grader) if owner_grader else set()
    second_look = single_items(
        titles,
        (market for market in singles if fun_item_key(market) in kept),
        reminder="You answered Keep in round 1.",
    )
    return {
        FUN_BASELINE: _spec(FUN_BASELINE, single_items(titles, baseline)),
        FUN_SINGLES: _spec(FUN_SINGLES, single_items(titles, singles)),
        FUN_PAIRS: _spec(FUN_PAIRS, pair_items),
        FUN_ROUND_TWO: _spec(FUN_ROUND_TWO, single_items(titles, round_two)),
        FUN_SECOND_LOOK: _spec(FUN_SECOND_LOOK, second_look),
    }
