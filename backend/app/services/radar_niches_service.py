"""What is stored with the markets behind one person's guesses, and with live ones (#16662).

The rules and the words are in ``app.utils.radar_niches``. This file reads what they
are applied to. It selects markets and names only, by their numbers: whose guesses
they were is known to the caller and to nobody else.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import Entity, FuturesMarket
from app.utils import probability_radar as radar
from app.utils import radar_niches as niches
from app.utils.discover_llm_view import DISCOVER_LLM_METADATA_KEY, get_cu_v2_profile
from app.utils.event_taxonomy import NON_SPORT_CATEGORIES
from app.utils.friends_round import YES_NO, PoolCard
from app.utils.futures_liveness import ENTITY_LINKS_METADATA_KEY


async def load_facts(
    db: AsyncSession, market_ids: Iterable[int]
) -> dict[int, dict[str, Any]]:
    """The niches each of these markets is in, and who it verifiably names."""
    ids = sorted({int(i) for i in market_ids})
    if not ids:
        return {}
    rows = (
        await db.execute(
            select(
                FuturesMarket.id,
                FuturesMarket.market_type,
                FuturesMarket.llm_sport_category,
                FuturesMarket.category,
                FuturesMarket.llm_league,
                FuturesMarket.market_metadata[DISCOVER_LLM_METADATA_KEY],
                FuturesMarket.market_metadata[ENTITY_LINKS_METADATA_KEY],
            ).where(FuturesMarket.id.in_(ids))
        )
    ).all()
    return {
        int(market_id): niches.market_facts(
            get_cu_v2_profile({DISCOVER_LLM_METADATA_KEY: stored}),
            category=llm_category or category,
            league=league,
            shape=shape,
            linked=links.get("title") if isinstance(links, Mapping) else None,
        )
        for market_id, shape, llm_category, category, league, stored, links in rows
    }


async def load_names(db: AsyncSession, entity_ids: Iterable[int]) -> dict[int, str]:
    ids = sorted({int(i) for i in entity_ids})
    if not ids:
        return {}
    rows = (
        await db.execute(
            select(Entity.id, Entity.canonical_name).where(Entity.id.in_(ids))
        )
    ).all()
    return {int(entity): str(name or "") for entity, name in rows}


async def work_out(
    db: AsyncSession,
    answers: Sequence[Mapping[str, Any]],
    behind: Sequence[Sequence[int]],
    picks: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """One person's counts by niche and by name, from rows that were already read."""
    markets = {market for found in behind for market in found}
    markets |= {
        market
        for pick in picks
        for market in (pick["market_a"], pick["market_b"])
        if market is not None
    }
    facts = await load_facts(db, markets)
    names = await load_names(
        db, (entity for about in facts.values() for entity in about["entities"])
    )
    return niches.build_specific(answers, behind, picks, facts, names)


def live_cards(pool: Iterable[PoolCard]) -> list[dict[str, Any]]:
    """The live cards as ``niches.choose_picks`` takes them, in the pool's own order."""
    cards = []
    for entry in pool:
        card = entry.card
        topic = radar.market_topic_key(
            entry.leg.topic,
            card.get("llm_sport_category") or card.get("category"),
            non_sport_categories=NON_SPORT_CATEGORIES,
        )
        if topic is None:
            continue
        yes_no = card["kind"] == YES_NO
        shown = (
            next(option for option in card["options"] if option["id"] == "yes")
            if yes_no
            else max(card["options"], key=lambda option: option["percent"])
        )
        cards.append(
            {
                "market_id": card["market_id"],
                "topic": topic,
                "title": card["title"],
                # A Yes-or-No card is its title and the chance of Yes.
                "answer": None if yes_no else shown["label"],
                "percent": shown["percent"],
                "facts": entry.about.get("facts") or {},
                "move": (entry.about.get("moves") or {}).get(shown["id"]),
                "volume": entry.leg.volume_24h,
                "story": entry.leg.story_key,
            }
        )
    return cards
