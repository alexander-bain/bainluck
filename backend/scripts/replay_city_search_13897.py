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

from app.utils.city_entity_ties import CITY_TIE_KEY, CitySearchScope  # noqa: E402

ARCHIVE_DAY = "2026-12-09"
FACT_FIELDS = {
    "birthplace_city": "Born in",
    "headquarters_city": "Headquarters in",
    "in_city": "Located in",
}


def _city_candidates(path: Path, loaded: dict[str, str]) -> dict[str, dict]:
    cities = {}
    with gzip.open(path, "rt", encoding="utf-8") as stream:
        for line in stream:
            row = json.loads(line)
            item_id = row.get("wikidata_id")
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
        await _write_local_fixtures(connection, selected, markets)
    finally:
        await connection.close()

    return {
        "archive_day": ARCHIVE_DAY,
        "archive_sha256": sha256(args.entities.read_bytes()).hexdigest(),
        "eligible_cities": len(catalog),
        "rows": await _search_selected(socket, settings, catalog, selected, markets),
    }


async def _search_selected(socket, settings, catalog, selected, markets) -> list[dict]:
    from app.dependencies.auth import get_optional_user
    from app.main import app
    from app.routes.events import _SEARCH_FUTURES_PAGE
    from app.services.database import get_db, get_db_rw

    name_counts = Counter(city["name"].strip().casefold() for city in catalog.values())
    scopes = {
        city["name"].strip().casefold(): CitySearchScope(city_id, city["entities"])
        for city_id, city in selected
        if name_counts[city["name"].strip().casefold()] == 1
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
    rows = []
    try:
        with (
            patch.dict(app.dependency_overrides, overrides),
            patch("app.utils.city_entity_ties.city_search_scopes", return_value=scopes),
        ):
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                for city_id, city in selected:
                    response = await client.get(
                        "/api/events/search",
                        params={"q": city["name"], "debug_timing": "true"},
                    )
                    response.raise_for_status()
                    seen, false_rows, tied_rows = _result_links(
                        response.json(), city_id, city["entities"], markets
                    )
                    n = len(city["entities"])
                    rows.append(
                        {
                            "city": city["name"],
                            "city_id": city_id,
                            "eligible_entities": n,
                            "returned_entities": len(seen),
                            "false_tied_results": false_rows,
                            "tied_result_rows": tied_rows,
                            "flat_page_limit": _SEARCH_FUTURES_PAGE,
                            "ambiguous_city_name": name_counts[
                                city["name"].strip().casefold()
                            ]
                            > 1,
                        }
                    )
    finally:
        await engine.dispose()

    return sorted(
        rows,
        key=lambda row: (
            row["returned_entities"] / row["eligible_entities"],
            row["city"],
        ),
    )


def _result_links(payload, city_id, expected, markets) -> tuple[set[str], int, int]:
    if "city_ties" in payload.get("degraded", []):
        raise RuntimeError(f"City connection lookup was degraded for {city_id}")
    found = set()
    false_rows = tied_rows = 0
    for result in payload["futures"]:
        ties = result.get("city_connections", [])
        if not ties:
            continue
        tied_rows += 1
        false_row = False
        for tie in ties:
            item_id = tie["wikidata_id"]
            if (
                tie["city_id"] == city_id
                and item_id in expected
                and result["id"] in markets[item_id]
            ):
                found.add(item_id)
            else:
                false_row = True
        false_rows += false_row
    return found, false_rows, tied_rows


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--entities", type=Path, required=True)
    parser.add_argument("--socket", type=Path, required=True)
    parser.add_argument("--port", type=int, default=55463)
    parser.add_argument("--user", default="bainluck_fixture")
    args = parser.parse_args()
    print(json.dumps(asyncio.run(replay(args)), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
