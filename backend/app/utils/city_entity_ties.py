"""Sourced city ties for Search, starting with the nine reviewed in #13756.

Entity.entity_metadata["city_tie"] holds the city's Wikidata ID and name, the
connection, the source URL, and the date the connection was checked.
"""

import json
from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from sqlalchemy import func, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from app.models import Entity, FuturesMarket, MarketEntity

CITY_TIE_KEY = "city_tie"
CINCINNATI_CITY_ID = "Q43196"
CINCINNATI_TIES_PATH = (
    Path(__file__).resolve().parents[2] / "data" / "cu_cincinnati_city_ties.json"
)


@lru_cache(maxsize=1)
def reviewed_cincinnati_ties() -> dict[str, dict]:
    """Read the reviewed ties used by the local loader and the search slice."""
    document = json.loads(CINCINNATI_TIES_PATH.read_bytes())
    return {
        item_id: {
            "kind": entry["kind"],
            CITY_TIE_KEY: {
                "city_id": CINCINNATI_CITY_ID,
                "city": "Cincinnati",
                "connection": entry["connection"],
                "source": f"https://www.wikidata.org/wiki/{item_id}",
                "as_of": document["as_of"],
            },
        }
        for item_id, entry in document["entities"].items()
    }


@dataclass(frozen=True)
class CitySearchScope:
    city_id: str
    identities: dict[str, dict]


@lru_cache(maxsize=1)
def city_search_scopes() -> dict[str, CitySearchScope]:
    return {
        "cincinnati": CitySearchScope(CINCINNATI_CITY_ID, reviewed_cincinnati_ties())
    }


def city_search_scope(query: str) -> CitySearchScope | None:
    return city_search_scopes().get(query.strip().casefold())


async def city_market_connections(
    db: AsyncSession,
    scope: CitySearchScope,
    open_now: tuple[ColumnElement[bool], ...],
    *,
    per_identity: int,
) -> tuple[dict[int, int], dict[int, list[dict]]]:
    """Read a bounded pool of sourced open markets, ranked within each identity."""
    reviewed = scope.identities
    tie = Entity.entity_metadata[CITY_TIE_KEY]
    candidates = (
        select(
            MarketEntity.market_id,
            Entity.wikidata_id,
            Entity.canonical_name,
            tie.label("city_tie"),
            func.row_number()
            .over(
                partition_by=Entity.id,
                order_by=(FuturesMarket.volume.desc().nulls_last(), FuturesMarket.id),
            )
            .label("seat"),
        )
        .select_from(MarketEntity)
        .join(Entity, Entity.id == MarketEntity.entity_id)
        .join(FuturesMarket, FuturesMarket.id == MarketEntity.market_id)
        .where(
            tuple_(Entity.wikidata_id, Entity.kind).in_(
                [(item_id, record["kind"]) for item_id, record in reviewed.items()]
            ),
            tie["city_id"].as_string() == scope.city_id,
            MarketEntity.confidence >= 0.95,
            *open_now,
        )
        .subquery()
    )
    rows = await db.execute(
        select(candidates)
        .where(candidates.c.seat <= per_identity)
        .order_by(candidates.c.market_id, candidates.c.wikidata_id)
    )
    ranks: dict[int, int] = {}
    connections: dict[int, list[dict]] = defaultdict(list)
    for market_id, item_id, name, stored, seat in rows:
        if stored != reviewed[item_id][CITY_TIE_KEY]:
            continue
        ranks[market_id] = min(seat, ranks.get(market_id, seat))
        connections[market_id].append(
            {**stored, "wikidata_id": item_id, "entity": name}
        )
    return ranks, dict(connections)
