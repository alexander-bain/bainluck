#!/usr/bin/env python3
"""Replay archived city connections through Search in a disposable local database."""

from __future__ import annotations

import argparse
import asyncio
import gzip
import json
import sys
from collections import Counter, defaultdict
from decimal import Decimal
from functools import partial
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

import asyncpg
from httpx import ASGITransport, AsyncClient
from sqlalchemy import URL
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.utils.city_entity_ties import (  # noqa: E402
    CITY_TIE_KEY,
    CitySearchScope,
    city_market_connections,
)

ARCHIVE_DAY = "2026-12-09"
FACT_FIELDS = {
    "birthplace_city": "Born in",
    "headquarters_city": "Headquarters in",
    "in_city": "Located in",
}


def _city_candidates(path: Path, loaded: dict[str, str]) -> dict[str, dict]:
    cities = {}
    countries = {}
    with gzip.open(path, "rt", encoding="utf-8") as stream:
        for line in stream:
            row = json.loads(line)
            item_id = row.get("wikidata_id")
            if row.get("kind") == "place":
                country = row.get("facts", {}).get("country")
                if isinstance(country, dict) and country.get("label"):
                    countries[item_id] = country["label"]
            kind = loaded.get(item_id)
            if kind is None or kind != row.get("kind"):
                continue
            fact_field = {
                "person": "birthplace_city",
                "place": "in_city",
            }.get(kind, "headquarters_city")
            city = row.get("facts", {}).get(fact_field)
            if not city or not city["label"] or not city["id"].startswith("Q"):
                continue
            city_id, name = city["id"], city["label"]
            entry = cities.setdefault(city_id, {"name": name, "entities": {}})
            if entry["name"] != name:
                raise ValueError(f"Conflicting names for the archived city {city_id}")
            entry["entities"][item_id] = {
                "kind": kind,
                CITY_TIE_KEY: {
                    "city_id": city_id,
                    "city": name,
                    "connection": f"{FACT_FIELDS[fact_field]} {name}",
                    "source": f"https://www.wikidata.org/wiki/{item_id}",
                    "as_of": ARCHIVE_DAY,
                },
            }
    labels = Counter(city["name"].strip().casefold() for city in cities.values())
    proposed_labels = {
        city_id: (
            f'{city["name"]}, {countries[city_id]}'
            if city_id in countries and labels[city["name"].strip().casefold()] > 1
            else city["name"]
        )
        for city_id, city in cities.items()
    }
    same_label = Counter(proposed_labels.values())
    for city_id, city in cities.items():
        label = proposed_labels[city_id]
        city["label"] = label if same_label[label] == 1 else f"{label} ({city_id})"
    return cities


async def _loaded_pairs(db: asyncpg.Connection) -> tuple[dict, dict]:
    rows = await db.fetch("""
        SELECT e.wikidata_id, e.kind, l.market_id
        FROM market_entities l
        JOIN entities e ON e.id = l.entity_id
        JOIN futures_markets m ON m.id = l.market_id
        WHERE m.status = 'open' AND l.confidence >= 0.95
          AND m.external_id = 'CU-LOCAL-' || m.id
          AND e.wikidata_id IS NOT NULL
        """)
    kinds = {}
    markets = defaultdict(set)
    for item, kind, mid in rows:
        kinds[item] = kind
        markets[item].add(mid)
    return kinds, markets


async def _write_local_fixtures(db, selected, markets_by_item) -> None:
    items = {
        item_id: record[CITY_TIE_KEY]
        for _city_id, city in selected
        for item_id, record in city["entities"].items()
    }
    markets = sorted({mid for item_id in items for mid in markets_by_item[item_id]})
    async with db.transaction():
        await db.executemany(
            """
            UPDATE entities
            SET entity_metadata = CASE WHEN jsonb_typeof(entity_metadata) = 'object'
                                       THEN entity_metadata ELSE '{}'::jsonb END
                || jsonb_build_object('city_tie', $2::jsonb)
            WHERE wikidata_id = $1 AND entity_metadata->'city_tie' IS DISTINCT FROM $2::jsonb
            """,
            [(item_id, json.dumps(tie)) for item_id, tie in items.items()],
        )
        await db.execute(
            """
            UPDATE futures_markets SET volume = 10000, market_type = 'claim'
            WHERE id = ANY($1::int[])
            """,
            markets,
        )
        await db.executemany(
            """
            INSERT INTO futures_outcomes (market_id, external_id, name, current_probability)
            SELECT $1::int, $2::varchar, $3::varchar, $4::numeric
            WHERE NOT EXISTS (
                SELECT 1 FROM futures_outcomes
                WHERE market_id = $1::int AND external_id = $2::varchar
            )
            """,
            [
                (mid, f"fixture-{leg}", leg, probability)
                for mid in markets
                for leg, probability in (
                    ("Yes", Decimal("0.52")),
                    ("No", Decimal("0.48")),
                )
            ],
        )


async def replay(args: argparse.Namespace) -> dict:
    socket = args.socket.resolve(strict=True)
    if not (socket / f".s.PGSQL.{args.port}").is_socket():
        raise ValueError("Expected an active local PostgreSQL Unix socket")
    settings = {
        "user": args.user,
        "database": "cu_city_replay",
        "port": args.port,
    }
    connection = await asyncpg.connect(host=str(socket), **settings)
    try:
        if not await connection.fetchval("SELECT inet_server_addr() IS NULL"):
            raise ValueError("The replay requires a local PostgreSQL Unix socket")
        loaded, markets = await _loaded_pairs(connection)
        catalog = _city_candidates(args.entities, loaded)
        selected = sorted(
            catalog.items(),
            key=lambda row: (-len(row[1]["entities"]), row[1]["name"], row[0]),
        )[:20]
        if len(selected) != 20:
            raise ValueError("There are fewer than twenty archived cities in the load")
        by_name = defaultdict(list)
        for city_id, city in catalog.items():
            by_name[city["name"].strip().casefold()].append((city_id, city))
        base_queries = sorted({city["name"].strip().casefold() for _, city in selected})
        extra_queries = sorted(
            (
                name
                for name, cities in by_name.items()
                if len(cities) > 1 and name not in base_queries
            ),
            key=lambda name: (
                -sum(len(city["entities"]) for _, city in by_name[name]),
                name,
            ),
        )[:5]
        if len(extra_queries) != 5:
            raise ValueError("Expected five additional shared names")
        shared_queries = sorted(
            name
            for name, cities in by_name.items()
            if len(cities) > 1 and sum(len(city["entities"]) for _, city in cities) >= 5
        )
        picked = shared_queries if args.dominance_sweep else extra_queries
        benchmark = {
            name: by_name[name] for name in dict.fromkeys((*base_queries, *picked))
        }
        await _write_local_fixtures(
            connection,
            [pair for cities in benchmark.values() for pair in cities],
            markets,
        )
    finally:
        await connection.close()

    modes = {
        "all": {"dominance_percent": None},
        "largest": {"largest_city_only": True, "dominance_percent": None},
    }
    if args.dominance_sweep:
        modes = {
            str(percent): {"dominance_percent": percent} for percent in (50, 60, 70, 80)
        }

    return {
        "archive_day": ARCHIVE_DAY,
        "archive_sha256": sha256(args.entities.read_bytes()).hexdigest(),
        "eligible_cities": len(catalog),
        "original_city_ids": [city_id for city_id, _ in selected],
        "extra_queries": extra_queries,
        "shared_queries": shared_queries if args.dominance_sweep else [],
        "queries": await _search_selected(socket, settings, benchmark, markets, modes),
    }


async def _search_selected(socket, settings, benchmark, markets, modes) -> dict:
    from app.dependencies.auth import get_optional_user
    from app.main import app
    from app.routes.events import _SEARCH_FUTURES_PAGE
    from app.services.database import get_db, get_db_rw

    scopes = {
        query: tuple(
            CitySearchScope(city_id, city["label"], city["entities"])
            for city_id, city in cities
        )
        for query, cities in benchmark.items()
    }
    url = URL.create(
        "postgresql+asyncpg",
        username=settings["user"],
        database=settings["database"],
        port=settings["port"],
        query={"host": str(socket)},
    )
    engine = create_async_engine(url)

    async def db():
        async with AsyncSession(engine) as session:
            yield session

    overrides = {get_db: db, get_db_rw: db, get_optional_user: lambda: None}
    report = {}
    try:
        with (
            patch.dict(app.dependency_overrides, overrides),
            patch("app.utils.city_entity_ties.city_search_scopes", return_value=scopes),
        ):
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                for query, cities in benchmark.items():
                    report[query] = {}
                    for mode, options in modes.items():
                        draw = partial(city_market_connections, **options)
                        with patch(
                            "app.routes.events.city_market_connections", new=draw
                        ):
                            response = await client.get(
                                "/api/events/search",
                                params={
                                    "q": cities[0][1]["name"],
                                    "debug_timing": "true",
                                },
                            )
                        response.raise_for_status()
                        report[query][mode] = _result_links(
                            response.json(),
                            dict(cities),
                            markets,
                            page_size=_SEARCH_FUTURES_PAGE,
                        )
    finally:
        await engine.dispose()
    return report


def _result_links(payload, cities, markets, *, page_size: int) -> dict:
    if "city_ties" in payload.get("degraded", []):
        raise RuntimeError("City connection lookup was degraded")
    found = defaultdict(set)
    false_rows = 0
    for result in payload["futures"]:
        false_row = False
        for tie in result.get("city_connections", []):
            city_id, item_id = tie["city_id"], tie["wikidata_id"]
            expected = cities.get(city_id, {}).get("entities", {}).get(item_id)
            if (
                expected is not None
                and result["id"] in markets[item_id]
                and all(tie[k] == v for k, v in expected[CITY_TIE_KEY].items())
            ):
                found[city_id].add(item_id)
            else:
                false_row = True
        false_rows += false_row
    groups = {row["city_id"]: row for row in payload.get("city_ties", [])}
    stats = {}
    for city_id, city in cities.items():
        top = sorted(
            city["entities"], key=lambda item_id: (-len(markets[item_id]), item_id)
        )[:page_size]
        group = groups.get(city_id)
        if group and (
            group["label"] != city["label"]
            or group["returned_entities"] != len(found[city_id])
            or group["eligible_entities"] != len(city["entities"])
            or group["remaining_entities"]
            != len(city["entities"]) - len(found[city_id])
            or (group.get("count_only") and group["market_ids"])
        ):
            raise ValueError(f"Wrong city group counts for {city_id}: {group}")
        stats[city_id] = {
            "city": city["name"],
            "label": city["label"],
            "eligible_entities": len(city["entities"]),
            "returned_entities": len(found[city_id]),
            "top_entities": len(top),
            "top_returned": len(found[city_id].intersection(top)),
            "included": group is not None,
        }
    return {
        "cities": stats,
        "false_tied_results": false_rows,
        "groups": list(groups.values()),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--entities", type=Path, required=True)
    parser.add_argument("--socket", type=Path, required=True)
    parser.add_argument("--dominance-sweep", action="store_true")
    parser.add_argument("--port", type=int, default=55463)
    parser.add_argument("--user", default="bainluck_fixture")
    args = parser.parse_args()
    print(json.dumps(asyncio.run(replay(args)), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
