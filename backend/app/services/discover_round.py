"""The existing Discover store, scoped to direct reviews in the owner's inbox."""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from time import monotonic
from typing import Any
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.models import FuturesMarket, RankingJudgment, User
from app.utils import request_cache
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
from app.utils.feed_served_markets import market_ids_in_feed_payload
from app.utils.gold_label_store import (
    GOLD_LABELS,
    gold_label_row,
    label_origin,
    structured_label_metadata,
)
from app.utils.graded_card import drift_outcome
from app.utils.labeling_queue import review_key_for_feed_item
from app.utils.reviewer_tier import gold_filter

logger = logging.getLogger(__name__)


@dataclass
class _HideState:
    """Process-local fallback. Writes always use the database."""

    last: frozenset[int] | None = None
    writer: str | None = None
    retry_at: float = 0.0


_hides = _HideState()

# A short-lived copy of IDs only. The existing judgment rows are authoritative.
HIDES_KEY = "discover:reviewed-hides:v1"
_PUBLISH = """
if redis.call('get', KEYS[1]) == ARGV[1] then
    return redis.call('setex', KEYS[1], 900, ARGV[2])
end
return 0
"""


async def _cache(method: str, *args, **kwargs):
    async def call():
        client = await request_cache.get_shared_async_redis()
        return await getattr(client, method)(*args, **kwargs)

    if method == "get":
        return await request_cache.bounded_redis_call(call, deadline_ms=100)
    return await request_cache.bounded_redis_call(call)


async def _stored_hides(db: AsyncSession) -> set[int]:
    j = RankingJudgment
    return set(
        await db.scalars(
            select(j.market_id).where(
                j.label == "kill",
                j.surface == "discover",
                j.item_type == "futures",
                j.market_id.is_not(None),
                j.label_metadata["drift_gate"]["surface"].astext == GATE,
                j.label_metadata["drift_gate"]["bound"].astext == "true",
                gold_filter(),
            )
        )
    )


async def _publish(marker: str, hidden: set[int]) -> None:
    # A slow read must never overwrite a newer Kill or Undo. A failed publish
    # leaves the marker in place, so readers consult the database until expiry.
    await _cache("eval", _PUBLISH, 1, HIDES_KEY, marker, json.dumps(sorted(hidden)))


async def _outage_hides(db: AsyncSession) -> set[int]:
    # Reserve the retry before yielding, including when the database also fails.
    now = monotonic()
    if now < _hides.retry_at:
        return set(_hides.last or ())
    _hides.retry_at = now + 30
    writer = _hides.writer
    hidden = await _stored_hides(db)
    if writer == _hides.writer and _hides.retry_at == now + 30:
        _hides.last = frozenset(hidden)
    return hidden


async def _hidden_ids(db: AsyncSession) -> set[int]:
    result = await _cache("get", HIDES_KEY)
    if result.is_ok:
        try:
            ids = json.loads(result.value)
            if isinstance(ids, list) and all(type(i) is int and i > 0 for i in ids):
                _hides.retry_at = 0.0
                return set(ids)
        except (TypeError, ValueError):
            return await _outage_hides(db)
        # A writer's reservation is not an outage. Use committed rows until publish.
        if isinstance(ids, str):
            return await _stored_hides(db)
        return await _outage_hides(db)
    if not result.is_miss:
        return await _outage_hides(db)
    marker = json.dumps(uuid4().hex)
    reserved = await _cache("set", HIDES_KEY, marker, ex=30, nx=True)
    if not reserved.is_ok and not reserved.is_miss:
        return await _outage_hides(db)
    hidden = await _stored_hides(db)
    if reserved.value:
        await _publish(marker, hidden)
    return hidden


async def _commit(db: AsyncSession, label: str) -> None:
    if label != "kill":
        await db.commit()
        return
    # Remove the previous answer *before* committing. While the marker is
    # present the feed consults committed rows. Never confirm an unsafe hide.
    marker = json.dumps(uuid4().hex)
    reserved = await _cache("set", HIDES_KEY, marker, ex=30)
    if not reserved.value:
        raise HTTPException(503, "Could not refresh Discover. Please try again.")
    _hides.writer = marker
    hidden = await _stored_hides(db)
    await db.commit()
    # Only a later writer can supersede this commit. A concurrent reader
    # could still have seen the list from before this transaction.
    if _hides.writer == marker:
        _hides.last = frozenset(hidden)
    await _publish(marker, hidden)


async def _feed_hides(db: AsyncSession) -> frozenset[int]:
    """Use this process's last good hide list if both stores are unavailable.

    Without a saved list, serve the deck as built so Discover stays usable.
    A card the owner hid may reappear until the next successful read.
    """
    previous = _hides.last
    try:
        current = frozenset(await _hidden_ids(db))
    except Exception:
        # Do not log SQL, parameters or the contents of the list.
        if _hides.last is None:
            logger.error("Discover hide list unavailable. Serving the unfiltered deck.")
            return frozenset()
        logger.error("Discover hide list unavailable. Using the last successful read.")
        return _hides.last
    if _hides.last is previous:
        _hides.last = current
    return current


async def apply_owner_hides(db: AsyncSession, payload: dict) -> dict:
    """Apply explicit inbox hides even on cache hits, without rewriting a cached deck.

    A group containing a hidden market cannot be served with its original caption
    or totals. Leave it out as a unit. Undo makes the original eligible again.
    """
    ids = market_ids_in_feed_payload(payload)
    if not ids:
        return payload
    hidden = await _feed_hides(db)
    if hidden.isdisjoint(ids):
        return payload
    items = [
        item
        for item in payload["items"]
        if hidden.isdisjoint(market_ids_in_feed_payload({"items": [item]}))
    ]
    return {**payload, "items": items}


@dataclass(frozen=True)
class Owner:
    uid: int
    reviewer: str
    legacy_reviewers: frozenset[str]


Renderer = Callable[..., dict[str, Any]]


async def answered_between(
    db: AsyncSession, reviewer: str, start: datetime, end: datetime
) -> bool:
    """A skipped, refused or undone review leaves no bound answer."""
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
    grouped = set(
        market_ids_in_feed_payload(
            {
                "items": [
                    item
                    for item in deck["items"]
                    if isinstance(item, dict) and item.get("type") == "bundle"
                ]
            }
        )
    )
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
    for card in items:
        card["in_roundup"] = card["market_id"] in grouped
        if card["in_roundup"]:
            card["card_fingerprint"] = _roundup_digest(card["card_fingerprint"])
    return {"items": items, **prior.counts()}


def _roundup_digest(fingerprint: str) -> str:
    # Bind the warning to the served card. No extra read, client flag or stored field.
    return hashlib.sha256(("roundup:" + fingerprint).encode()).hexdigest()


async def _serialize_writes(db: AsyncSession, uid: int) -> None:
    # Two devices can draw the same story. Serialize only the owner's brief
    # write transactions, never the feed, market, or price rows.
    await db.execute(select(User.id).where(User.id == uid).with_for_update())


async def save(
    db: AsyncSession,
    owner: Owner,
    render: Renderer,
    *,
    market_id: int,
    card_fingerprint: str,
    rank_seen: int,
    label: str,
    reason_tags: list[str],
) -> dict[str, Any]:
    await _serialize_writes(db, owner.uid)
    market = (await _markets(db, [market_id])).get(market_id)
    if market is None:
        raise HTTPException(409, "This card is no longer available.")
    offered = _candidate(market, rank_seen, render)
    card = offered.card
    grouped_digest = _roundup_digest(card["card_fingerprint"])
    in_roundup = card_fingerprint == grouped_digest
    if in_roundup:
        card["card_fingerprint"] = grouped_digest
    gate = drift_outcome(card_fingerprint, card["card_fingerprint"])
    if gate["status"] != "bound" or not readable(card):
        raise HTTPException(409, "This card changed. No answer was stored.")
    prior = await history(db, owner)
    if not prior.seen.isdisjoint(offered.keys):
        raise HTTPException(409, "You already reviewed this story.")
    row = gold_label_row(
        label=label,
        surface="discover",
        reviewer=owner.reviewer,
        market_id=market_id,
        market_name=card["name"],
        rank_seen=rank_seen,
        reason_tags=reason_tags,
        category_at_review=card["category"],
        archetype_at_review=card["archetype"],
        quality_class_at_review=card["quality_class"],
        metadata=structured_label_metadata(
            {"card_snapshot": card},
            None,
            gate=gate,
            live_card=card,
            gate_surface=GATE,
            label=label,
            reason_tags=reason_tags,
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
        "hidden": label == "kill",
        "in_roundup": in_roundup,
        **prior.counts(),
    }
    await _commit(db, label)
    return result


async def undo(db: AsyncSession, owner: Owner, judgment_id: int) -> dict[str, Any]:
    await _serialize_writes(db, owner.uid)
    j = RankingJudgment
    row = await db.scalar(
        select(j)
        .where(
            j.id == judgment_id,
            j.surface == "discover",
            j.reviewer == owner.reviewer,
            j.label_metadata["drift_gate"]["surface"].astext == GATE,
            gold_filter(),
        )
        .with_for_update()
    )
    if row is None:
        raise HTTPException(404, "Review unavailable.")
    label = row.label
    await db.delete(row)
    await db.flush()
    prior = await history(db, owner)
    await _commit(db, label)
    return {"status": "deleted", "id": judgment_id, "label": label, **prior.counts()}
