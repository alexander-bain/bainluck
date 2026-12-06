"""Stage 2 Rodeo bank maintenance and live-serve query logic (#14919, 671: A).

Separates:
1. ``refresh_guess_rodeo_cards_bank`` — background-only task that builds/retires
   rows in ``guess_rodeo_cards`` from open Discover-profiled markets, storing
   only statement words, topic, tags, and market/outcome links (never prices).
2. ``load_served_rodeo_cards`` — read-only route loader that joins active
   ``guess_rodeo_cards`` rows with open ``futures_markets`` / ``futures_outcomes``
   to compute fresh live percentages (`5..95`) at serve time.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import FuturesMarket, FuturesOutcome, GuessRodeoCard
from app.tasks.enrich_markets import _get_discover_llm_view
from app.utils.guess_daily import MAX_OUTCOME_AGE, site_rendered_percent
from app.utils.guess_rodeo_rules import (
    RODEO_MAX_PERCENT,
    RODEO_MIN_LIVE_CARDS,
    RODEO_MIN_PERCENT,
    RODEO_MIN_PER_TOPIC,
    RODEO_TOPICS,
    build_rodeo_statement,
    is_dealable,
    rodeo_topic,
    statement_faults,
)


class RodeoBankUnavailableError(RuntimeError):
    """Raised when no valid live Rodeo cards can be served cleanly."""


def _as_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _fresh_outcome_percent(
    outcome: FuturesOutcome,
    *,
    now: datetime,
) -> Optional[int]:
    """Convert an outcome's live probability to a fresh dealable integer ``5..95``."""
    raw_prob = outcome.current_probability
    if raw_prob is None:
        return None
    try:
        prob = float(raw_prob)
    except (TypeError, ValueError):
        return None
    if not (0.0 < prob < 1.0):
        return None

    updated = _as_utc(getattr(outcome, "last_updated", None))
    if updated is None or (now - updated) > MAX_OUTCOME_AGE:
        return None

    pct = site_rendered_percent(prob)
    if not is_dealable(pct):
        return None
    return int(pct)


def _card_tags_from_profile(profile: dict[str, Any]) -> dict[str, Any]:
    tags: dict[str, Any] = {}
    for key in ("subtopic", "archetype", "audience_scope"):
        val = profile.get(key)
        if isinstance(val, str) and val.strip():
            tags[key] = val.strip()[:60]
    entities = profile.get("entities")
    if isinstance(entities, list) and entities:
        clean_entities = [str(e).strip()[:60] for e in entities if str(e).strip()][:5]
        if clean_entities:
            tags["entities"] = clean_entities
    return tags


async def refresh_guess_rodeo_cards_bank(
    db: AsyncSession,
    *,
    now_utc: Optional[datetime] = None,
    max_cards: int = 200,
    market_scan_limit: int = 1200,
) -> dict[str, Any]:
    """Background task helper to populate ``guess_rodeo_cards`` and deactivate retired cards."""
    now = _as_utc(now_utc) or datetime.now(timezone.utc)

    markets = (
        await db.scalars(
            select(FuturesMarket)
            .where(
                FuturesMarket.status == "open",
                or_(
                    FuturesMarket.llm_sport_category.is_(None),
                    FuturesMarket.llm_sport_category != "crypto",
                ),
            )
            .order_by(
                FuturesMarket.volume_24h.desc().nullslast(),
                FuturesMarket.market_tier.asc().nullslast(),
                FuturesMarket.id.asc(),
            )
            .limit(market_scan_limit)
        )
    ).all()

    market_ids = [int(m.id) for m in markets]
    outcomes_by_market: dict[int, list[FuturesOutcome]] = {}
    if market_ids:
        all_outcomes = (
            await db.scalars(
                select(FuturesOutcome)
                .where(FuturesOutcome.market_id.in_(market_ids))
                .order_by(
                    FuturesOutcome.market_id.asc(),
                    FuturesOutcome.current_probability.desc().nullslast(),
                    FuturesOutcome.id.asc(),
                )
            )
        ).all()
        for out in all_outcomes:
            outcomes_by_market.setdefault(int(out.market_id), []).append(out)

    candidates: list[dict[str, Any]] = []
    seen_groups: set[str] = set()
    by_topic: dict[str, int] = {topic: 0 for topic in RODEO_TOPICS}

    for market in markets:
        if len(candidates) >= max_cards:
            break
        outcomes = outcomes_by_market.get(int(market.id), [])
        if not outcomes:
            continue
        outcome_names = [out.name for out in outcomes]
        profile = _get_discover_llm_view(
            market.market_metadata, outcome_names=outcome_names
        )
        topic = rodeo_topic(profile)
        if topic is None or profile is None:
            continue

        group_key = (market.group_id or "").strip()
        if group_key:
            if group_key in seen_groups:
                continue

        chosen: Optional[tuple[FuturesOutcome, str, str]] = None
        for outcome in outcomes:
            if _fresh_outcome_percent(outcome, now=now) is None:
                continue
            prompt, sub = build_rodeo_statement(market.name, outcome.name)
            if statement_faults(prompt, sub):
                continue
            chosen = (outcome, prompt, sub)
            break

        if chosen is None:
            continue
        outcome, prompt, sub = chosen
        if group_key:
            seen_groups.add(group_key)

        by_topic[topic] += 1
        candidates.append(
            {
                "market_id": int(market.id),
                "outcome_id": int(outcome.id),
                "prompt": prompt,
                "sub": sub,
                "topic": topic,
                "tags": _card_tags_from_profile(profile),
                "active": True,
                "version": 1,
                "updated_at": now,
            }
        )

    keep_pairs = {(c["market_id"], c["outcome_id"]) for c in candidates}
    existing_rows = (
        await db.scalars(select(GuessRodeoCard))
    ).all()
    existing_by_pair: dict[tuple[int, int], GuessRodeoCard] = {
        (int(row.market_id), int(row.outcome_id)): row for row in existing_rows
    }

    upserted = 0
    for cand in candidates:
        pair = (cand["market_id"], cand["outcome_id"])
        existing = existing_by_pair.get(pair)
        if existing is None:
            db.add(GuessRodeoCard(**cand, created_at=now))
            upserted += 1
        else:
            changed = (
                not existing.active
                or existing.topic != cand["topic"]
                or existing.tags != cand["tags"]
            )
            if changed:
                # Wordings stay write-once so vetted cards do not drift under active play.
                existing.topic = cand["topic"]
                existing.tags = cand["tags"]
                existing.active = True
                existing.updated_at = now
                upserted += 1

    deactivated = 0
    for pair, row in existing_by_pair.items():
        if row.active and pair not in keep_pairs:
            row.active = False
            row.updated_at = now
            deactivated += 1

    await db.commit()

    return {
        "terminal": "complete",
        "markets_scanned": len(markets),
        "cards_active": len(candidates),
        "cards_upserted": upserted,
        "cards_deactivated": deactivated,
        "by_topic": by_topic,
    }


async def load_served_rodeo_cards(
    db: AsyncSession,
    *,
    now_utc: Optional[datetime] = None,
    limit: int = 120,
) -> dict[str, Any]:
    """Load active Rodeo cards paired with live market status and fresh percentages."""
    now = _as_utc(now_utc) or datetime.now(timezone.utc)

    stmt = (
        select(GuessRodeoCard, FuturesMarket, FuturesOutcome)
        .join(FuturesMarket, FuturesMarket.id == GuessRodeoCard.market_id)
        .join(FuturesOutcome, FuturesOutcome.id == GuessRodeoCard.outcome_id)
        .where(
            GuessRodeoCard.active.is_(True),
            FuturesMarket.status == "open",
            FuturesOutcome.market_id == FuturesMarket.id,
        )
        .order_by(
            FuturesMarket.volume_24h.desc().nullslast(),
            GuessRodeoCard.id.asc(),
        )
        .limit(max(limit * 2, limit))
    )
    rows = (await db.execute(stmt)).all()

    cards: list[dict[str, Any]] = []
    by_topic: dict[str, int] = {topic: 0 for topic in RODEO_TOPICS}

    for card, market, outcome in rows:
        if len(cards) >= limit:
            break
        if card.topic not in RODEO_TOPICS:
            continue
        if statement_faults(card.prompt, card.sub):
            continue
        pct = _fresh_outcome_percent(outcome, now=now)
        if pct is None:
            continue

        by_topic[card.topic] += 1
        cards.append(
            {
                "id": f"srv-{int(card.id)}",
                "card_id": int(card.id),
                "market_id": int(market.id),
                "outcome_id": int(outcome.id),
                "topic": card.topic,
                "prompt": card.prompt,
                "sub": card.sub,
                "answer": pct,
                "tags": dict(card.tags or {}),
                "version": int(card.version or 1),
            }
        )

    if not cards:
        raise RodeoBankUnavailableError("no_live_rodeo_cards")

    ready_for_switch = len(cards) >= RODEO_MIN_LIVE_CARDS and all(
        by_topic[t] >= RODEO_MIN_PER_TOPIC for t in RODEO_TOPICS
    )
    return {
        "cards": cards,
        "read_at": now.isoformat(),
        "count": len(cards),
        "by_topic": by_topic,
        "min_percent": RODEO_MIN_PERCENT,
        "max_percent": RODEO_MAX_PERCENT,
        "ready_for_switch": ready_for_switch,
    }
