"""Serve previews from the same resolved title board as their detail pages."""

from __future__ import annotations

import asyncio
import json
import logging
import math
import time

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.utils import request_cache
from app.utils.futures_source_mark import (
    describe_field_normalization,
    verified_futures_source_mark,
)
from app.utils.futures_verified_title import (
    Composition,
    Refusal,
    SUPER_BOWL_2027_BOARD_ID,
    SUPER_BOWL_2027_PREVIEW_OUTCOME_LIMIT,
    parse_aware,
)
from app.utils.graded_card import rendered_percent
from app.utils.registered_futures_pairs import (
    REGISTERED_FUTURES_PAIRS,
    get_registered_futures_pair,
)

logger = logging.getLogger(__name__)
_CACHE_OP_MS = 50


def _shared_key(market_id: int) -> str:
    version = 3 if market_id == SUPER_BOWL_2027_BOARD_ID else 2
    return f"sports:verified-title:v{version}:{market_id}"


def _preview_outcome_limit(market_id: int) -> int:
    if market_id == SUPER_BOWL_2027_BOARD_ID:
        return SUPER_BOWL_2027_PREVIEW_OUTCOME_LIMIT
    return 3


def _has_price(row: dict) -> bool:
    probability = row.get("probability")
    return isinstance(probability, (int, float)) and 0 <= probability <= 1


def _title_projection(market_id: int, verdict: Composition) -> dict | None:
    """Build the same preview for a local verdict and its shared copy."""
    display = verdict.display_overlay or {}
    if verdict.registered_outcomes is not None:
        display = {
            row["id"]: {**display.get(row["id"], {}), "name": row["name"]}
            for row in verdict.registered_outcomes
            if not row.get("is_out")
        }
    rows = []
    for outcome_id, fields in display.items():
        overlay = verdict.overlay.get(outcome_id)
        if overlay is None or not fields.get("name") or not _has_price(fields):
            continue
        mark = verified_futures_source_mark(
            overlay.source_inputs, overlay.probability, overlay.aggregation_rule
        )
        describe_field_normalization(
            mark,
            input_probability=overlay.probability,
            displayed_probability=fields["probability"],
        )
        rows.append({"id": outcome_id, **fields, "source_mark": mark, "movement": None})
    if not rows or not verdict.contributing_sources:
        return None
    if market_id == SUPER_BOWL_2027_BOARD_ID:
        rows.sort(key=lambda row: (-row["probability"], row["id"]))
    else:
        rows.sort(key=lambda row: row["probability"], reverse=True)
    top = rows[:_preview_outcome_limit(market_id)]
    distribution_outcomes = [
        {
            "label": row["name"],
            "source_mark": row["source_mark"],
            "probability": row["probability"],
            "movement": row.get("movement"),
            **(
                {"rendered_percent": pct}
                if (
                    pct := (
                        row["rendered_percent"]
                        if row.get("rendered_percent") is not None
                        else rendered_percent(row["probability"])
                    )
                )
                is not None
                else {}
            ),
        }
        for row in rows[:8]
    ]
    clocks = [parse_aware(verdict.overlay[row["id"]].observed_at) for row in top]
    projection = {
        "top_outcomes": top,
        "distribution_outcomes": distribution_outcomes,
        "sources": verdict.contributing_sources,
        "full_field_rendered": all(row.get("rendered_percent") is not None for row in rows),
        "price_observed_at": min(clocks).isoformat() if all(clocks) else None,
    }
    if verdict.registered_outcomes is not None:
        projection.update(
            name=verdict.canonical_market_name,
            status=verdict.canonical_card_fields["status"],
            resolution_date=verdict.canonical_card_fields.get("resolution_date"),
            outcome_count=verdict.canonical_card_fields["outcome_count"],
            outcome_prices_are_independent=False,
            display_scale=None,  # A raw venue frame cannot refresh a combined quote.
        )
    return projection


async def remember_title_projection(
    market_id: int, verdict: Composition, ttl: float, *, redis=None
) -> None:
    if not math.isfinite(ttl) or ttl <= 0:
        return

    async def store():
        projection = _title_projection(market_id, verdict)
        if projection is None:
            return None
        body = json.dumps({"saved_at": time.time(), "projection": projection})
        key = _shared_key(market_id)
        expires = math.ceil(ttl)
        # One agreed reading for the hold window, even when several cold
        # workers finish resolving at once.
        if redis is not None:
            return await asyncio.to_thread(redis.set, key, body, ex=expires, nx=True)
        client = await request_cache.get_shared_async_redis()
        return await client.set(key, body, ex=expires, nx=True)

    await request_cache.bounded_redis_call(store, deadline_ms=_CACHE_OP_MS)


async def _shared_title_projection(market_id: int, ttl: float, *, redis=None) -> dict | None:
    if not math.isfinite(ttl) or ttl <= 0:
        return None

    async def read():
        key = _shared_key(market_id)
        if redis is not None:
            return await asyncio.to_thread(redis.get, key)
        client = await request_cache.get_shared_async_redis()
        return await client.get(key)

    result = await request_cache.bounded_redis_call(read, deadline_ms=_CACHE_OP_MS)
    if not result.is_ok or not isinstance(result.value, (str, bytes)):
        return None
    try:
        saved = json.loads(result.value)
        age = time.time() - saved["saved_at"]
        projection = saved["projection"]
        rows = projection["top_outcomes"]
        dist = projection["distribution_outcomes"]
        sources = projection["sources"]
        if (
            0 <= age < ttl
            and isinstance(rows, list)
            and 0 < len(rows) <= _preview_outcome_limit(market_id)
            and isinstance(dist, list)
            and len(dist) > 0
            and isinstance(sources, list) and sources
            and all(isinstance(source, str) for source in sources)
            and all(isinstance(row, dict) and row.get("id") is not None
                    and row.get("name") and _has_price(row) for row in rows)
        ):
            return projection
    except (KeyError, TypeError, ValueError):
        logger.debug("Malformed shared title projection", exc_info=True)
    return None


def _with_title_projection(item: dict, projection: dict, *, keep_revisions: bool = True) -> dict:
    data = item["data"]
    revision_by_id = data.get("outcome_revision_at") or {}
    projection_fields = dict(projection)
    dist_rows = projection_fields.pop("distribution_outcomes", None)
    top_outcomes = [dict(row) for row in projection_fields["top_outcomes"]]
    for rank, row in enumerate(top_outcomes, 1):
        row["rank"] = rank
        if keep_revisions and (stamp := revision_by_id.get(str(row["id"]))):
            row["price_revision_at"] = row["price_observed_at"] = stamp
    projected = {
        **data,
        **projection_fields,
        "top_outcomes": top_outcomes,
        "source_count": len(projection_fields["sources"]),
        "representation": "verified_title",
        "card_sum_reason": None,
        "hook_description": None,
    }
    if isinstance(data.get("discover_card"), dict) and isinstance(dist_rows, list) and dist_rows:
        discover_card = dict(data["discover_card"])
        # #13776: the title's rows replace the card's own, and the picture is on the
        # card's own. Same options, so it moves across by the name both print.
        pictures = {
            row["label"]: row["art"]
            for row in discover_card.get("distribution_outcomes") or []
            if isinstance(row, dict) and row.get("label") and isinstance(row.get("art"), dict)
        }
        discover_card["distribution_outcomes"] = [
            {**row, "art": pictures[row["label"]]} if row.get("label") in pictures else dict(row)
            for row in dist_rows
        ]
        discover_card["distribution_order"] = "probability"
        outcome_total = projected.get("outcome_count")
        if isinstance(outcome_total, int):
            discover_card["remaining_outcome_count"] = max(0, outcome_total - len(dist_rows))
        projected["discover_card"] = discover_card
    if not keep_revisions:
        # A resolved board's quotes never acquire the requesting row's newer clocks.
        for key in (
            "outcome_revision_at", "outcome_observed_at", "outcome_clock_kind",
            "resolved", "winner", "winner_opening_probability",
        ):
            projected.pop(key, None)
    return {
        **item,
        "data": projected,
        "headline": None,
        "reason": None,
        "context_summary": None,
    }


async def project_registered_futures_cards(
    items: list[dict], *, deduplicate: bool = True,
) -> list[dict]:
    """Use the held board without resolving titles inside a feed request."""
    from app.routes.futures import _held_verified_title, _verified_title_cache_seconds

    seen: set[int] = set()
    updated = []
    for item in items:
        if item.get("type") != "futures":
            updated.append(item)
            continue
        data = item.get("data") or {}
        market_id = data.get("id")
        pair = get_registered_futures_pair(market_id)
        if pair is None or data.get("source") != pair.identity_for(market_id).source:
            updated.append(item)
            continue

        canonical_id = pair.canonical.market_id
        if deduplicate and canonical_id in seen:
            continue
        seen.add(canonical_id)
        verdict = _held_verified_title(canonical_id)
        projection = (
            _title_projection(canonical_id, verdict)
            if isinstance(verdict, Composition)
            else None
        )
        if verdict is None:
            projection = await _shared_title_projection(canonical_id, _verified_title_cache_seconds())
        if projection is not None:
            updated.append(_with_title_projection(item, projection, keep_revisions=False))
        else:
            # A venue's card quote could disagree with the title detail.
            logger.info("registered futures projection withheld market_id=%s", canonical_id)
    return updated if seen else items


async def warm_registered_futures_projections(redis, deadline_s: float) -> None:
    """Keep registered boards available even when a race is past page one."""
    from app.routes.events import _verified_title_row
    from app.routes.futures import _compose_verified_title, _verified_title_cache_seconds
    from app.tasks.base import get_task_session

    ttl = _verified_title_cache_seconds()
    if not math.isfinite(ttl) or ttl <= 0:
        return
    try:
        async with asyncio.timeout(deadline_s):
            for pair in REGISTERED_FUTURES_PAIRS:
                market_id = pair.canonical.market_id
                if await _shared_title_projection(market_id, ttl, redis=redis) is not None:
                    continue
                async with get_task_session(statement_timeout_ms=int(deadline_s * 1000)) as db:
                    market = await _verified_title_row(db, market_id)
                    if market is None:
                        continue
                    verdict = await _compose_verified_title(db, market)
                    if isinstance(verdict, Composition):
                        await remember_title_projection(market_id, verdict, ttl, redis=redis)
    except Exception:
        logger.warning("Registered futures projection warm failed", exc_info=True)


async def project_super_bowl_card(
    items: list[dict],
    db: AsyncSession,
    *,
    wait_seconds: float = 0.0,
    allow_shared: bool = True,
) -> list[dict]:
    """Render the held title verdict without a venue scan on the feed session.

    The request can start the existing singleflight resolver on a spare
    connection. A worker warming the page can wait for that same resolver.
    A cold worker can read the shared verified projection in the same hold
    window. An unpriced preview stays off the page while the resolver runs.
    """
    index = next(
        (
            index
            for index, item in enumerate(items)
            if item.get("type") == "futures"
            and (item.get("data") or {}).get("id") == SUPER_BOWL_2027_BOARD_ID
            and item["data"].get("status") == "open"
        ),
        None,
    )
    if index is None:
        return items

    from app.routes.events import (
        _verified_title_in_background,
        _verified_title_pool_available,
    )
    from app.routes.futures import _held_verified_title, _verified_title_cache_seconds

    item = items[index]
    data = item["data"]
    prewarmed = data.get("representation") == "verified_title"
    verdict = _held_verified_title(SUPER_BOWL_2027_BOARD_ID)
    projection = (
        _title_projection(SUPER_BOWL_2027_BOARD_ID, verdict)
        if isinstance(verdict, Composition)
        else None
    )
    if verdict is None and allow_shared:
        projection = await _shared_title_projection(
            SUPER_BOWL_2027_BOARD_ID, _verified_title_cache_seconds()
        )
    engine = getattr(db, "bind", None)
    if (
        verdict is None
        and isinstance(engine, AsyncEngine)
        and _verified_title_pool_available(engine)
    ):
        task = _verified_title_in_background(engine, SUPER_BOWL_2027_BOARD_ID)
        if wait_seconds > 0 and projection is None:
            try:
                verdict = await asyncio.wait_for(
                    asyncio.shield(task), timeout=wait_seconds
                )
                if isinstance(verdict, Composition):
                    projection = _title_projection(SUPER_BOWL_2027_BOARD_ID, verdict)
            except TimeoutError:
                pass

    if projection is None:
        # A completed membership refusal uses the same source board as detail.
        use_source = (
            isinstance(verdict, Refusal)
            and verdict.reason != "resolver_error"
            and not prewarmed
        )
        if use_source or (verdict is None and prewarmed):
            original = data.get("top_outcomes") or []
            priced = [row for row in original if _has_price(row)]
            if priced:
                if len(priced) == len(original):
                    return items
                updated = {**item, "data": {**data, "top_outcomes": priced}}
                return [*items[:index], updated, *items[index + 1 :]]
        logger.info("sports title projection withheld market_id=%s", SUPER_BOWL_2027_BOARD_ID)
        return items[:index] + items[index + 1 :]

    updated = _with_title_projection(
        item, {**projection, "preview_outcome_limit": SUPER_BOWL_2027_PREVIEW_OUTCOME_LIMIT}
    )
    return [*items[:index], updated, *items[index + 1 :]]
