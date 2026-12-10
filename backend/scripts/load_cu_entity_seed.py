#!/usr/bin/env python3
"""Plan a CU entity load or apply it to a private local PostgreSQL database.

The dry-run snapshot is an array with id, kind, sport, name and aliases. It may
also include wikidata_id. Use --hashes-only to pin both inputs for the dry run.

For a local write supply --local-socket, --local-port, --local-db, --local-user
and --seed-sha256. --reviewed-cincinnati also writes the ties from #13756.
"""

from __future__ import annotations

import argparse
import asyncio
import gzip
import hashlib
import json
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from time import perf_counter
from typing import Any

from sqlalchemy import URL, case, func, literal, or_, select, update
from sqlalchemy.dialects.postgresql import JSONB, insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.models import Entity, EntityAlias, MarketEntity  # noqa: E402
from app.services.entity_registry import (  # noqa: E402
    ALIAS_CANONICAL,
    ALIAS_SOURCE_NAME,
    ENTITY_KINDS,
    KIND_PERSON,
    KIND_TEAM,
    add_alias,
    normalize_alias,
)
from app.utils.city_entity_ties import (  # noqa: E402
    CITY_TIE_KEY,
    reviewed_cincinnati_ties,
)
from app.utils.sport_keys import (  # noqa: E402
    get_sport_prefix_for_category,
    sport_family_key,
)

Row = dict[str, Any]
AliasIndex = dict[tuple[str, str], set[int]]
StoredAlias = tuple[int, str, str, str | None]


@dataclass(frozen=True)
class Decision:
    result: str
    reason: str
    candidate_ids: tuple[int, ...] = ()
    linked: int = 0
    sport: str | None = None


def _sha256_rows(rows: list[Row]) -> str:
    lines = []
    for row in rows:
        stable = dict(row)
        for key in ("aliases", "surfaces"):
            if key in stable:
                stable[key] = sorted(stable[key])
        lines.append(
            json.dumps(
                stable,
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=False,
                allow_nan=False,
            )
        )
    payload = "".join(f"{line}\n" for line in sorted(lines))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def input_hashes(seed: list[Row], snapshot: list[Row]) -> dict[str, str]:
    return {
        "screened_seed": _sha256_rows(seed),
        "registry_snapshot": _sha256_rows(snapshot),
    }


def _index_snapshot(
    snapshot: list[Row],
) -> tuple[dict[int, Row], AliasIndex, dict[str, int]]:
    by_id = {}
    aliases: AliasIndex = defaultdict(set)
    wikidata_ids: dict[str, int] = {}
    for row in snapshot:
        entity_id = row["id"]
        if type(entity_id) is not int or entity_id <= 0 or entity_id in by_id:
            raise ValueError("Registry snapshot ids must be unique positive integers")
        by_id[entity_id] = row
        if item_id := row.get("wikidata_id"):
            if item_id in wikidata_ids:
                raise ValueError("Registry snapshot Wikidata ids must be unique")
            wikidata_ids[item_id] = entity_id
        for alias in [row["name"], *row["aliases"]]:
            norm = normalize_alias(alias)
            if norm:
                aliases[(row["kind"], norm)].add(entity_id)
    return by_id, aliases, wikidata_ids


def _group_seed(seed: list[Row]) -> dict[str, list[Row]]:
    groups: dict[str, list[Row]] = defaultdict(list)
    seen = set()
    for row in seed:
        market_id, item_id = row["market_id"], row["wikidata_id"]
        pair = market_id, item_id
        if type(market_id) is not int or market_id <= 0 or not item_id:
            raise ValueError("Each screened link needs a market id and Wikidata id")
        if pair in seen or row["status"] not in {"sure", "unsure"}:
            raise ValueError(
                "Screened links need unique pairs with a sure or unsure state"
            )
        seen.add(pair)
        groups[item_id].append(row)
    return groups


def _decision(
    rows: list[Row],
    registry: dict[int, Row],
    aliases: AliasIndex,
    registered_id: int | None,
    reviewed_kind: str | None,
) -> Decision:
    sure = [row for row in rows if row["status"] == "sure"]
    if not sure:
        return Decision("ambiguous", "no_sure_link")
    kinds = {row["kind"] for row in sure}
    if len(kinds) != 1:
        return Decision("ambiguous", "conflicting_seed_kinds")
    (kind,) = kinds
    if reviewed_kind is not None and kind != reviewed_kind:
        return Decision("ambiguous", "reviewed_kind_conflict")
    if kind not in ENTITY_KINDS and not (
        kind == "organisation" and reviewed_kind == kind
    ):
        return Decision("ambiguous", "kind_requires_review")
    if registered_id is not None:
        if registry[registered_id]["kind"] != kind:
            return Decision("ambiguous", "wikidata_kind_conflict", (registered_id,))
        return Decision("matched", "wikidata_id", (registered_id,), len(sure))

    norms = {
        normalize_alias(name)
        for row in sure
        for name in [row["label"], *row["surfaces"]]
    } - {""}
    if not norms:
        return Decision("ambiguous", "no_usable_alias")
    matches: set[int] = set()
    for norm in norms:
        matches.update(aliases.get((kind, norm), ()))

    sport = None
    if kind in {KIND_TEAM, KIND_PERSON}:
        hints = {get_sport_prefix_for_category(row["category"]) for row in sure} - {
            None
        }
        if len(hints) > 1:
            return Decision("ambiguous", "conflicting_sports", tuple(sorted(matches)))
        sport = next(iter(hints), None)
        by_sport = {
            entity_id: sport_family_key(registry[entity_id]["sport"])
            for entity_id in matches
        }
        if sport is None and (kind == KIND_TEAM or any(by_sport.values())):
            return Decision("ambiguous", "missing_seed_sport", tuple(sorted(matches)))
        in_sport = {
            entity_id for entity_id, family in by_sport.items() if family == sport
        }
        if sport and not in_sport and None in by_sport.values():
            return Decision(
                "ambiguous", "missing_registry_sport", tuple(sorted(matches))
            )
        matches = in_sport

    if len(matches) > 1:
        return Decision(
            "ambiguous", "multiple_registry_matches", tuple(sorted(matches))
        )
    if matches:
        (entity_id,) = matches
        if registry[entity_id].get("wikidata_id"):
            return Decision("ambiguous", "registry_wikidata_id_conflict", (entity_id,))
        return Decision("matched", "unique_registry_match", (entity_id,), len(sure))
    return Decision("new", "no_registry_match", linked=len(sure), sport=sport)


def _decide_groups(
    groups: dict[str, list[Row]], snapshot: list[Row], reviewed_kinds: dict[str, str]
) -> dict[str, Decision]:
    registry, aliases, wikidata_ids = _index_snapshot(snapshot)
    decisions = {
        item_id: _decision(
            groups[item_id],
            registry,
            aliases,
            wikidata_ids.get(item_id),
            reviewed_kinds.get(item_id),
        )
        for item_id in sorted(groups)
    }
    claims: dict[int, list[str]] = defaultdict(list)
    for item_id, decision in decisions.items():
        if decision.result == "matched":
            claims[decision.candidate_ids[0]].append(item_id)
    for entity_id, item_ids in claims.items():
        if len(item_ids) > 1:
            for item_id in item_ids:
                decisions[item_id] = Decision(
                    "ambiguous", "registry_id_claimed_by_multiple_items", (entity_id,)
                )

    return decisions


def _report(decisions: dict[str, Decision], hashes: dict[str, str]) -> Row:
    counts = Counter(decision.result for decision in decisions.values())
    return {
        "schema_version": 1,
        "mode": "dry_run",
        "input_sha256": hashes,
        "counts": {
            "matched": counts["matched"],
            "new": counts["new"],
            "ambiguous": counts["ambiguous"],
            "linked": sum(decision.linked for decision in decisions.values()),
        },
        "ambiguous": [
            {
                "wikidata_id": item_id,
                "reason": decision.reason,
                "candidate_ids": list(decision.candidate_ids),
            }
            for item_id, decision in decisions.items()
            if decision.result == "ambiguous"
        ],
    }


def plan_load(
    seed: list[Row], snapshot: list[Row], expected_hashes: dict[str, str]
) -> Row:
    hashes = input_hashes(seed, snapshot)
    for key, digest in hashes.items():
        if digest != expected_hashes.get(key):
            raise ValueError(f"{key} SHA-256 differs from the expected hash")
    return _report(_decide_groups(_group_seed(seed), snapshot, {}), hashes)


async def store_entity_identity(
    db: AsyncSession,
    *,
    item_id: str,
    city_tie: Row | None,
    existing: Row | None,
    kind: str,
    name: str,
    sport: str | None,
) -> tuple[int, int]:
    """Store the approved identity and merge only its city_tie metadata key."""
    values: Row = {"wikidata_id": item_id}
    if existing is None:
        stmt = pg_insert(Entity).values(
            **values,
            kind=kind,
            canonical_name=name[:300],
            sport_key=sport,
            entity_metadata={CITY_TIE_KEY: city_tie} if city_tie else None,
        )
    else:
        entity_id = existing["id"]
        if existing["wikidata_id"] == item_id and (
            city_tie is None or existing[CITY_TIE_KEY] == city_tie
        ):
            return entity_id, 0
        stmt = update(Entity).where(
            Entity.id == entity_id,
            or_(Entity.wikidata_id.is_(None), Entity.wikidata_id == item_id),
        )
        if city_tie is not None:
            metadata = Entity.entity_metadata
            metadata_kind = func.jsonb_typeof(metadata)
            stmt = stmt.where(
                or_(metadata.is_(None), metadata_kind.in_(("object", "null")))
            )
            base = case(
                (metadata_kind == "object", metadata), else_=literal({}, type_=JSONB)
            )
            values["entity_metadata"] = base.op("||")(
                literal({CITY_TIE_KEY: city_tie}, type_=JSONB)
            )
        stmt = stmt.values(**values)
    entity_id = (await db.execute(stmt.returning(Entity.id))).scalar_one_or_none()
    if entity_id is None:
        raise ValueError(f"Cannot store {item_id}: registry row changed or is invalid")
    return entity_id, 1


async def _registry_snapshot(db: AsyncSession) -> tuple[list[Row], set[StoredAlias]]:
    entities = await db.execute(
        select(
            Entity.id,
            Entity.kind,
            Entity.sport_key.label("sport"),
            Entity.canonical_name.label("name"),
            Entity.wikidata_id,
            Entity.entity_metadata[CITY_TIE_KEY].label(CITY_TIE_KEY),
        )
    )
    by_id = {row["id"]: {**row, "aliases": []} for row in entities.mappings()}
    stored = set()
    for entity_id, alias, norm, kind, source in await db.execute(
        select(
            EntityAlias.entity_id,
            EntityAlias.alias,
            EntityAlias.alias_norm,
            EntityAlias.alias_type,
            EntityAlias.source,
        )
    ):
        by_id[entity_id]["aliases"].append(alias)
        stored.add((entity_id, norm, kind, source))
    return list(by_id.values()), stored


async def _write_aliases(
    db: AsyncSession,
    entity_id: int,
    name: str,
    surfaces: set[str],
    stored: set[StoredAlias],
) -> int:
    pending = [(name, ALIAS_CANONICAL, "wikidata")]
    pending.extend(
        (alias, ALIAS_SOURCE_NAME, "cu_seed_20261208") for alias in sorted(surfaces)
    )
    written = 0
    for alias, kind, source in pending:
        norm = normalize_alias(alias)[:300]
        key = entity_id, norm, kind, source
        if norm and key not in stored:
            written += await add_alias(
                db, entity_id, alias, kind, source=source, confidence=0.95
            )
            stored.add(key)
    return written


async def apply_seed(
    db: AsyncSession, seed: list[Row], seed_hash: str, reviewed: dict[str, Row]
) -> Row:
    """Apply the screened sure links in the caller's local transaction."""
    if _sha256_rows(seed) != seed_hash:
        raise ValueError("screened_seed SHA-256 differs from the expected hash")
    groups = _group_seed(seed)
    snapshot, aliases = await _registry_snapshot(db)
    snapshot_by_id = {row["id"]: row for row in snapshot}
    decisions = _decide_groups(
        groups, snapshot, {item_id: row["kind"] for item_id, row in reviewed.items()}
    )
    counts = {"entities": 0, "entity_aliases": 0, "market_entities": 0}
    links = []
    for item_id, decision in decisions.items():
        if decision.result == "ambiguous":
            continue
        sure = [row for row in groups[item_id] if row["status"] == "sure"]
        first = min(sure, key=lambda row: row["market_id"])
        name = first["label"]
        existing = (
            snapshot_by_id[decision.candidate_ids[0]]
            if decision.result == "matched"
            else None
        )
        entity_id, wrote = await store_entity_identity(
            db,
            item_id=item_id,
            city_tie=reviewed.get(item_id, {}).get(CITY_TIE_KEY),
            existing=existing,
            kind=first["kind"],
            name=name,
            sport=decision.sport,
        )
        counts["entities"] += wrote
        counts["entity_aliases"] += await _write_aliases(
            db,
            entity_id,
            name,
            {alias for row in sure for alias in row["surfaces"]},
            aliases,
        )
        links.extend(
            {
                "market_id": row["market_id"],
                "entity_id": entity_id,
                "rule": ", ".join(sorted(row.get("rules") or ("reviewed_seed",))),
                "confidence": 0.95,
            }
            for row in sure
        )

    for offset in range(0, len(links), 500):
        batch = links[offset : offset + 500]
        stmt = (
            pg_insert(MarketEntity)
            .values(batch)
            .on_conflict_do_nothing(index_elements=["market_id", "entity_id"])
            .returning(MarketEntity.market_id)
        )
        counts["market_entities"] += len((await db.execute(stmt)).scalars().all())

    report = _report(decisions, input_hashes(seed, snapshot))
    return {**report, "mode": "local_load", "rows_written": counts}


async def _apply_to_local_database(args: argparse.Namespace, seed: list[Row]) -> Row:
    socket = args.local_socket.resolve(strict=True)
    if not (socket / f".s.PGSQL.{args.local_port}").is_socket():
        raise ValueError("The local PostgreSQL Unix socket does not exist")
    url = URL.create(
        "postgresql+asyncpg",
        username=args.local_user,
        database=args.local_db,
        port=args.local_port,
        query={"host": str(socket)},
    )
    engine = create_async_engine(url)
    started = perf_counter()
    try:
        async with AsyncSession(engine) as db, db.begin():
            reviewed = reviewed_cincinnati_ties() if args.reviewed_cincinnati else {}
            report = await apply_seed(db, seed, args.seed_sha256, reviewed)
        return {**report, "elapsed_seconds": round(perf_counter() - started, 3)}
    finally:
        await engine.dispose()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=Path, required=True)
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--snapshot", type=Path)
    target.add_argument("--local-socket", type=Path)
    parser.add_argument("--seed-sha256")
    parser.add_argument("--snapshot-sha256")
    parser.add_argument("--hashes-only", action="store_true")
    parser.add_argument("--local-db")
    parser.add_argument("--local-user")
    parser.add_argument("--local-port", type=int, default=5432)
    parser.add_argument("--reviewed-cincinnati", action="store_true")
    args = parser.parse_args(argv)

    if args.local_socket:
        if args.hashes_only or not (
            args.local_db and args.local_user and args.seed_sha256
        ):
            parser.error(
                "a local load requires --local-db, --local-user and --seed-sha256"
            )
    elif not args.hashes_only and not (args.seed_sha256 and args.snapshot_sha256):
        parser.error("a dry run requires both expected SHA-256 values")

    try:
        open_seed = gzip.open if args.seed.suffix == ".gz" else open
        with open_seed(args.seed, "rt", encoding="utf-8") as f:
            seed = [json.loads(line) for line in f if line.strip()]
        if args.local_socket:
            result = asyncio.run(_apply_to_local_database(args, seed))
        else:
            snapshot = json.loads(args.snapshot.read_bytes())
            if not isinstance(snapshot, list):
                parser.error("the registry snapshot must be a JSON array")
            result = (
                input_hashes(seed, snapshot)
                if args.hashes_only
                else plan_load(
                    seed,
                    snapshot,
                    {
                        "screened_seed": args.seed_sha256,
                        "registry_snapshot": args.snapshot_sha256,
                    },
                )
            )
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
