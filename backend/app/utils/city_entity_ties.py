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
CITY_DOMINANCE_PERCENT = 70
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
    label: str
    identities: dict[str, dict]


@lru_cache(maxsize=1)
def city_search_scopes() -> dict[str, tuple[CitySearchScope, ...]]:
    return {
        "cincinnati": (
            CitySearchScope(
                CINCINNATI_CITY_ID, "Cincinnati", reviewed_cincinnati_ties()
            ),
        )
    }


def city_search_scope(query: str) -> tuple[CitySearchScope, ...]:
    return city_search_scopes().get(query.strip().casefold(), ())


@dataclass
class CityMarketConnections:
    ranks: dict[int, int]
    connections: dict[int, list[dict]]
    groups: list[dict]

    def page_groups(self, market_ids: list[int]) -> list[dict]:
        markets = defaultdict(list)
        shown = defaultdict(set)
        for market_id in market_ids:
            city_ids = set()
            for tie in self.connections.get(market_id, ()):
                city_id = tie["city_id"]
                shown[city_id].add(tie["wikidata_id"])
                city_ids.add(city_id)
            for city_id in city_ids:
                markets[city_id].append(market_id)
        return [
            {
                **group,
                "market_ids": markets[group["city_id"]],
                "returned_entities": len(shown[group["city_id"]]),
                "remaining_entities": (
                    group["eligible_entities"] - len(shown[group["city_id"]])
                ),
            }
            for group in self.groups
        ]


async def city_market_connections(
    db: AsyncSession,
    scopes: tuple[CitySearchScope, ...],
    open_now: tuple[ColumnElement[bool], ...],
    *,
    per_identity: int,
    largest_city_only: bool = False,
    dominance_percent: int | None = CITY_DOMINANCE_PERCENT,
) -> CityMarketConnections:
    """Rank reviewed city ties by distinct open markets, within the search budget."""
    reviewed = [
        (item_id, record["kind"], record[CITY_TIE_KEY])
        for scope in scopes
        for item_id, record in scope.identities.items()
        if record[CITY_TIE_KEY]["city_id"] == scope.city_id
    ]
    if not reviewed:
        return CityMarketConnections({}, {}, [])
    tie = Entity.entity_metadata[CITY_TIE_KEY]
    candidates = (
        select(
            MarketEntity.market_id,
            Entity.wikidata_id,
            Entity.canonical_name,
            tie.label("city_tie"),
            func.count().over(partition_by=Entity.id).label("market_count"),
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
            tuple_(Entity.wikidata_id, Entity.kind, tie).in_(reviewed),
            MarketEntity.confidence >= 0.95,
            *open_now,
        )
        .subquery()
    )
    rows = (
        await db.execute(select(candidates).where(candidates.c.seat <= per_identity))
    ).all()
    activity = defaultdict(dict)
    for row in rows:
        activity[row.city_tie["city_id"]][row.wikidata_id] = row.market_count

    ordered_scopes = sorted(
        scopes, key=lambda scope: (-len(activity[scope.city_id]), scope.city_id)
    )
    winner = ordered_scopes[0].city_id
    counts = {scope.city_id: len(activity[scope.city_id]) for scope in ordered_scopes}
    has_dominant_city = (
        dominance_percent is not None
        and len(ordered_scopes) > 1
        and counts[winner] > counts[ordered_scopes[1].city_id]
        and 100 * counts[winner] >= dominance_percent * sum(counts.values())
    )
    if largest_city_only:
        ordered_scopes = ordered_scopes[:1]
    groups = [
        {
            "city_id": scope.city_id,
            "label": scope.label,
            "eligible_entities": counts[scope.city_id],
            **(
                {"count_only": True}
                if has_dominant_city and scope.city_id != winner
                else {}
            ),
        }
        for scope in ordered_scopes
    ]
    city_ids = {group["city_id"] for group in groups if not group.get("count_only")}
    # A shared name gets the busiest entity from each city first, when the
    # page has room. Remaining seats go to the busiest eligible entities.
    representatives = {
        min(counts, key=lambda item: (-counts[item], item))
        for city_id, counts in activity.items()
        if len(city_ids) > 1 and city_id in city_ids and counts
    }
    ordered_rows = sorted(
        rows,
        key=lambda row: (
            row.seat,
            row.wikidata_id not in representatives,
            -row.market_count,
            row.wikidata_id,
            row.market_id,
        ),
    )
    ranks: dict[int, int] = {}
    connections: dict[int, list[dict]] = defaultdict(list)
    for row in ordered_rows:
        if row.city_tie["city_id"] not in city_ids:
            continue
        ranks.setdefault(row.market_id, len(ranks))
        connections[row.market_id].append(
            {
                **row.city_tie,
                "wikidata_id": row.wikidata_id,
                "entity": row.canonical_name,
            }
        )
    return CityMarketConnections(ranks, dict(connections), groups)
