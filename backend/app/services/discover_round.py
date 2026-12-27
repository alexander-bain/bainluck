"""The existing Discover store, scoped to direct reviews in the owner's inbox."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException
from sqlalchemy import and_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.models import FuturesMarket, RankingJudgment, User
from app.utils.discover_round import (
    GATE,
    SURFACES,
    Candidate,
    History,
    choose,
    identities,
    readable,
)
from app.utils.feed_market_quality import classify_market_quality
from app.utils.gold_label_store import (
    GOLD_LABELS,
    gold_label_row,
    label_origin,
    structured_label_metadata,
)
from app.utils.graded_card import drift_outcome
from app.utils.labeling_queue import review_key_for_feed_item
from app.utils.reviewer_tier import gold_filter

# Preserve the exact choice in the judgment envelope. Existing ranking
# readers use the coarser recommendation. No answer implies removal.
RANKING_LABEL = {"great": "love", "keep": "fine", "fix": "bad", "dull": "bad", "drop": "bad"}


def choices() -> list[dict[str, str]]:
    from app.utils.outside_test_set import KEEP_FIX_DROP_CHOICES

    shared = {choice["value"]: choice for choice in KEEP_FIX_DROP_CHOICES}
    # The judgment store accepts all five independently of the grade table rollout.
    shared.setdefault("great", {"value": "great", "label": "Great", "hint": "One of the best. A card you would show a friend."})
    shared["fix"] = {**shared["fix"], "hint": "Good subject, wrong words."}
    return [dict(shared[key]) for key in RANKING_LABEL]


@dataclass(frozen=True)
class Owner:
    uid: int
    reviewer: str
    legacy_reviewers: frozenset[str]


Renderer = Callable[..., dict[str, Any]]


async def answered_between(
    db: AsyncSession, reviewer: str, start: datetime, end: datetime
) -> bool:
    """A skipped or refused review leaves no bound answer."""
    j = RankingJudgment
    query = select(j.id).where(
        j.reviewer == reviewer,
        j.created_at >= start,
        j.created_at < end,
        j.surface == "discover",
        j.item_type == "futures",
        j.market_id.is_not(None),
        j.label.in_(GOLD_LABELS),
        j.label_metadata["drift_gate"]["surface"].astext == GATE,
        j.label_metadata["drift_gate"]["bound"].astext == "true",
        gold_filter(),
    )
    return await db.scalar(select(query.exists())) is True


async def history(db: AsyncSession, owner: Owner) -> History:
    """Keep old web and native votes together, including untagged legacy rows."""

    j = RankingJudgment
    m = FuturesMarket
    snapshot = j.label_metadata["card_snapshot"]
    rows = await db.execute(
        select(
            j.item_type,
            j.market_id,
            j.event_id,
            j.market_name,
            snapshot["story_key"].astext,
            snapshot["group_id"].astext,
            m.name,
            m.llm_sport_category,
            m.group_id,
            m.canonical_market_key,
            m.event_id,
        )
        .outerjoin(m, and_(j.item_type == "futures", m.id == j.market_id))
        .where(
            j.surface.in_(SURFACES),
            j.label.in_(GOLD_LABELS),
            gold_filter(),
            j.reviewer.in_(owner.legacy_reviewers | {owner.reviewer}),
        )
    )
    prior = History()
    for (
        kind,
        mid,
        eid,
        title,
        story,
        group,
        name,
        category,
        current_group,
        canonical,
        event,
    ) in rows:
        if kind == "event" and (eid or mid):
            # Older web snapshots put the event id in the market column.
            prior.record(f"event:{eid or mid}", set())
        elif kind == "futures" and mid:
            current_story = (
                classify_market_quality(name, category).story_key if name else None
            )
            related = identities(mid, name=title, story=story, group=group)
            related.update(
                identities(
                    mid,
                    name=name,
                    story=current_story,
                    group=current_group,
                    canonical=canonical,
                    event=event,
                )
            )
            prior.record(f"futures:{mid}", related)
    return prior


async def _markets(db: AsyncSession, ids: list[int]) -> dict[int, FuturesMarket]:
    if not ids:
        return {}
    query = (
        select(FuturesMarket)
        .where(FuturesMarket.id.in_(ids), FuturesMarket.status == "open")
        .options(
            selectinload(FuturesMarket.outcomes), selectinload(FuturesMarket.sport)
        )
        .execution_options(populate_existing=True)
    )
    return {row.id: row for row in (await db.scalars(query)).all()}


def _candidate(market: FuturesMarket, rank: int, render: Renderer) -> Candidate:
    card = render(market, rank=rank, stratum=GATE)
    # Only the feed position is known at write time. Do not record the
    # sampler's placeholder score or infer a draw reason from a later rank.
    card.pop("score", None)
    card.pop("selection_reason", None)
    card["candidate_source"] = "served_discover"
    keys = identities(
        market.id,
        name=market.name,
        story=card.get("story_key"),
        group=market.group_id,
        canonical=market.canonical_market_key,
        event=market.event_id,
    )
    # Bind the old rendered-price digest to this item and the additional visible
    # details. A new rank or a different draw does not change the card.
    details = [
        market.id,
        card["card_fingerprint"],
        card["commence_time"],
        card["category"],
        card["hook_description"],
        card["image_url"],
        card["context"],
    ]
    card["card_fingerprint"] = hashlib.sha256(json.dumps(details).encode()).hexdigest()
    return Candidate(card, keys)


async def draw(
    db: AsyncSession, owner: Owner, deck: dict, render: Renderer
) -> dict[str, Any]:
    if (
        not isinstance(deck, dict)
        or deck.get("build_quality", "complete") != "complete"
        or not isinstance(deck.get("items"), list)
        or deck.get("has_more")
    ):
        raise HTTPException(503, "Could not check the full Discover list. Try again.")
    prior = await history(db, owner)
    positions: dict[int, int] = {}
    for rank, item in enumerate(deck["items"], 1):
        if not isinstance(item, dict) or not isinstance(item.get("data"), dict):
            continue
        if item.get("type") != "futures" or type(item["data"].get("id")) is not int:
            continue
        key = review_key_for_feed_item(item)
        if (
            key
            and key[0] == "futures"
            and key[1] > 0
            and not isinstance(item["data"].get("id"), bool)
        ):
            positions.setdefault(key[1], rank)
    markets = await _markets(db, list(positions))
    candidates = [
        _candidate(markets[mid], rank, render)
        for mid, rank in positions.items()
        if mid in markets
    ]
    items = choose(candidates, prior)
    return {"items": items, "choices": choices(), **prior.counts()}


async def _serialize_writes(db: AsyncSession, uid: int) -> None:
    # Two devices can draw the same story. Serialize only the owner's brief
    # write transactions, never the feed, market, or price rows.
    await db.execute(select(User.id).where(User.id == uid).with_for_update())


async def _change_answer(
    db: AsyncSession, owner: Owner, *, market_id: int, card_fingerprint: str, label: str
) -> int | None:
    """Give the answer already stored for this very card a new value, in its own row.

    One judgment stays one row, with its first time, its reviewer and the card as it
    was graded, so nothing here asks whether that card has changed since. The answers
    before this one stay in the row, each with its time. None when this owner has no
    answer to the card as it was drawn. The same answer again writes nothing, so a
    second try after a lost reply is safe.
    """
    j = RankingJudgment
    gate = j.label_metadata["drift_gate"]
    row = (
        await db.execute(
            select(j.id, j.label_metadata, j.created_at)
            .where(
                j.reviewer == owner.reviewer,
                j.surface == "discover",
                j.item_type == "futures",
                j.market_id == market_id,
                gate["surface"].astext == GATE,
                gate["fingerprint"].astext == card_fingerprint,
            )
            .order_by(j.id.desc())
            .limit(1)
        )
    ).first()
    if row is None:
        return None
    judgment_id, metadata, created_at = row
    before = metadata["discover_answer"]
    if before != label:
        given_at = metadata.get("revised_at") or created_at.isoformat()
        # Core, not the ORM: a JSONB value assigned to a loaded row can be missed.
        await db.execute(
            update(j)
            .where(j.id == judgment_id)
            .values(
                label=RANKING_LABEL[label],
                label_metadata={
                    **metadata,
                    "discover_answer": label,
                    "revised_at": datetime.now(timezone.utc).isoformat(),
                    "earlier_answers": [
                        *metadata.get("earlier_answers", []),
                        {"answer": before, "at": given_at},
                    ],
                },
            )
        )
    return judgment_id


async def save(
    db: AsyncSession,
    owner: Owner,
    render: Renderer,
    *,
    market_id: int,
    card_fingerprint: str,
    rank_seen: int,
    label: str,
    revise: bool = False,
) -> dict[str, Any]:
    """Store one answer to one card. A second answer is refused unless ``revise`` is set.

    ``revise`` says what the owner's answer to this card is now. It changes the stored
    one, or stores the first one when an earlier save never arrived.
    """
    await _serialize_writes(db, owner.uid)
    if revise:
        judgment_id = await _change_answer(
            db, owner, market_id=market_id, card_fingerprint=card_fingerprint, label=label
        )
        if judgment_id is not None:
            result = {
                "status": "ok",
                "id": judgment_id,
                "label": label,
                **(await history(db, owner)).counts(),
            }
            await db.commit()
            return result
    market = (await _markets(db, [market_id])).get(market_id)
    if market is None:
        raise HTTPException(409, "This card is no longer available.")
    offered = _candidate(market, rank_seen, render)
    card = offered.card
    gate = drift_outcome(card_fingerprint, card["card_fingerprint"])
    if gate["status"] != "bound" or not readable(card):
        raise HTTPException(409, "This card changed. No answer was stored.")
    prior = await history(db, owner)
    if not prior.seen.isdisjoint(offered.keys):
        raise HTTPException(409, "You already reviewed this story.")
    ranking_label = RANKING_LABEL[label]
    row = gold_label_row(
        label=ranking_label,
        surface="discover",
        reviewer=owner.reviewer,
        market_id=market_id,
        market_name=card["name"],
        rank_seen=rank_seen,
        category_at_review=card["category"],
        archetype_at_review=card["archetype"],
        quality_class_at_review=card["quality_class"],
        metadata=structured_label_metadata(
            {"card_snapshot": card},
            {"discover_answer": label},
            gate=gate,
            live_card=card,
            gate_surface=GATE,
            label=ranking_label,
        ),
        origin=label_origin(surface="discover"),
    )
    db.add(row)
    await db.flush()
    prior.record(f"futures:{market_id}", offered.keys)
    result = {
        "status": "ok",
        "id": row.id,
        "label": label,
        **prior.counts(),
    }
    await db.commit()
    return result
