"""Replay Search over a saved snapshot of markets, without and with the entity rows (#14073, #13897).

WHAT IT ANSWERS. Three questions, on the same markets and the same Search code:

* does a search that finds nothing today find its market once the ties are read?
* does any row Search already shows move, or fall off the page? (it must not)
* does the market the owner's gold probes expect still come where it came?

HOW. ``load`` builds a throwaway database on this machine from the snapshot files.
``run`` calls the real ``GET /api/events/search`` in this process against it, keeps
the page as "before", then adds what ``app.utils.cu_entity_search`` finds in the
slots that page has left, and keeps that as "after".

"AFTER" COUNTS CANDIDATES. The added rows have not been through the route's own rules:
it drops a second copy of a board (``_admit_search_future``) and withdraws a card with
no answer to show (``_futures_card_has_no_answer``), so a reader can see fewer rows
than this counts. Every total says so.

THREE SETS OF SEARCHES.

* ``gold``   the probes of ``search_gold_probes.json`` whose market is in the snapshot.
* ``name``   names that only options hold: no open title in the snapshot has them.
             Drawn by hash, the same number per kind, so nobody picks the winners.
* ``topic``  a name with one word of the title of a market that only lists it
             ("<golfer> masters"): one market per name, both drawn by hash.

The right answer for ``name`` and ``topic`` is read from the option text alone, never
from the ties, so a wrong or missing tie counts against the entity rows.

``--cut-off`` repeats the run with Search's two option reads stopped before they
start. That is what production does when they run past their second: in the week to
Dec 25 2026 the split read was cut off more than once for every three searches.

WHAT IT IS NOT. Not the owner's right-first number on /evals/search: that one is
graded by people on live pages and cannot be recomputed here. Prices and volumes are
invented (the snapshot has none), so the order inside one group means nothing. The
snapshot holds ties, markets and names only; ``--leave-out`` names the sealed and
held-out markets, whose rows are dropped before anything looks at them, and the
script refuses to run without it.

    python3 scripts/evals/entity_search_replay.py load --database URL \\
        --markets a.jsonl.gz --markets b.jsonl.gz --links l.jsonl.gz \\
        --holders holders.csv --leave-out sealed.json
    python3 scripts/evals/entity_search_replay.py run --database URL \\
        --catalog c.jsonl.gz --per-kind 60 --topics 200 --out result.json
"""

from __future__ import annotations

import argparse
import asyncio
import collections
import csv
import gzip
import hashlib
import json
import os
import statistics
import sys
from collections.abc import Iterable
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

PROBES = Path(__file__).with_name("search_gold_probes.json")
PAGE = 10
AFTER_IS = "candidates, before the route drops second copies and cards with no answer"
LINKS_KEY = "cu_entity_links"


# --- the parts that need no database -------------------------------------------------


def local_only(url: str) -> str:
    """This script drops every table it finds, so it only ever opens a local database."""
    parts = urlsplit(url)
    if parts.hostname not in ("127.0.0.1", "localhost") or not parts.path.startswith("/bl_"):
        sys.exit("REFUSED: only a database on this machine whose name starts with bl_")
    return url


def read_rows(path: str) -> Iterable[dict[str, Any]]:
    opener = gzip.open if path.endswith(".gz") else open
    with opener(path, "rt") as handle:
        for line in handle:
            if line.strip():
                yield json.loads(line)


def read_leave_out(paths: Iterable[str]) -> set[int]:
    ids = {int(i) for path in paths for i in json.loads(Path(path).read_text())}
    if not ids:
        sys.exit("REFUSED: --leave-out holds no market ids, so sealed markets cannot be kept out")
    return ids


def draw(items: Iterable[Any], count: int, key) -> list[Any]:
    """``count`` of ``items`` in the order of a hash of their key: random, and repeatable."""
    return sorted(items, key=lambda i: hashlib.sha256(f"14073:{key(i)}".encode()).hexdigest())[
        :count
    ]


def topic_word(title_words: list[str], seen_in: dict[str, int], not_these: set[str]) -> str | None:
    """The title's rarest real word: what a person would add to say which market they mean."""
    words = [w for w in title_words if len(w) >= 4 and w.isalpha() and w not in not_these]
    return min(words, key=lambda w: (seen_in[w], w)) if words else None


def score(page: list[int], right: set[int]) -> dict[str, Any]:
    ranks = [i for i, market in enumerate(page) if market in right]
    return {
        "found": bool(ranks),
        "first": bool(page) and page[0] in right,
        "right_rows": len(ranks),
        "of": min(len(right), PAGE),
        "empty": not page,
    }


def kept_in_place(before: list[int], after: list[int]) -> bool:
    """Every row of the old page is still there, in its old place."""
    return after[: len(before)] == before


def tally(results: list[dict[str, Any]]) -> dict[str, Any]:
    """Counts only: no search text and no market name leaves the run in a total."""
    out: dict[str, Any] = {"searches": len(results), "after_is": AFTER_IS}
    for side in ("before", "after"):
        rows = [r[side] for r in results]
        out[side] = {
            "found_a_right_market": sum(r["found"] for r in rows),
            "right_market_first": sum(r["first"] for r in rows),
            "empty_page": sum(r["empty"] for r in rows),
            "right_rows_shown": sum(r["right_rows"] for r in rows),
            "right_rows_possible": sum(r["of"] for r in rows),
        }
    out["pages_where_an_old_row_moved"] = sum(not r["kept"] for r in results)
    out["right_first_lost"] = sum(r["before"]["first"] and not r["after"]["first"] for r in results)
    out["entity_read"] = dict(sorted(collections.Counter(r["state"] for r in results).items()))
    spent = sorted(r["ms"] for r in results if r["ms"])
    if spent:
        out["entity_read_ms"] = {
            "median": round(statistics.median(spent), 1),
            "p95": spent[min(len(spent) - 1, int(len(spent) * 0.95))],
            "max": spent[-1],
        }
    return out


# --- the snapshot --------------------------------------------------------------------


def load_snapshot(args: argparse.Namespace) -> dict[str, Any]:
    """The files as rows: markets (sealed and held-out ones dropped by id), names, ties."""
    leave_out = read_leave_out(args.leave_out)
    markets: dict[int, dict[str, Any]] = {}
    for path in args.markets:
        for row in read_rows(path):
            market_id = int(row["market_id"])
            if market_id not in leave_out:
                markets.setdefault(market_id, row)
    with open(args.holders, newline="") as handle:
        held = list(csv.DictReader(handle))
    entities = {int(r["entity_id"]): r for r in held}
    by_ref = {(r["kind"], r["external_ref"]): i for i, r in entities.items() if r["external_ref"]}
    refs = {i: r["external_ref"] or None for i, r in entities.items()}
    for row in (r for path in args.promote for r in read_rows(path)):
        refs[int(row["entity_id"])] = row["public_ref"]
        by_ref[(row["kind"], row["public_ref"])] = int(row["entity_id"])
    added = []
    for path in args.more_catalog:
        for row in read_rows(path):
            entity_id = max(entities) + 100_000 + len(added)
            by_ref[(row["kind"], row["ref"])] = entity_id
            added.append((entity_id, row))
    ties: dict[int, dict[str, set[int]]] = {}
    for row in read_rows(args.links):
        market_id, entity_id = int(row["market_id"]), by_ref.get((row["kind"], row["ref"]))
        if entity_id and market_id in markets:
            slot = ties.setdefault(market_id, {"title": set(), "options": set()})
            slot["title" if row["role"] == "title" else "options"].add(entity_id)
    return {
        "markets": markets,
        "held": held,
        "entities": entities,
        "refs": refs,
        "added": added,
        "ties": ties,
    }


async def build(args: argparse.Namespace) -> None:
    import sqlalchemy as sa
    from sqlalchemy.ext.asyncio import create_async_engine

    # Importing the module also registers every other table on Base.
    from app.models.models import Entity, EntityAlias, FuturesMarket, FuturesOutcome
    from app.services.database import Base
    from app.services.entity_registry import normalize_alias
    from app.utils.cu_entity_search import ENTITY_LINKS_INDEX_SQL

    snap = load_snapshot(args)
    engine = create_async_engine(local_only(args.database))
    async with engine.begin() as conn:
        await conn.execute(sa.text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)

    entity_rows = [
        {
            "id": i,
            "kind": r["kind"],
            "canonical_name": r["canonical_name"],
            "external_ref": snap["refs"][i],
            "sport_key": r["sport_key"] or None,
            "entity_metadata": {"loaded_by": r["loaded_by"]} if r["loaded_by"] else {},
        }
        for i, r in snap["entities"].items()
    ]
    alias_rows = [
        {
            "entity_id": int(r["entity_id"]),
            "alias": r["alias_norm"],
            "alias_norm": r["alias_norm"],
            "alias_type": (
                "canonical"
                if normalize_alias(r["canonical_name"]) == r["alias_norm"]
                else "common_name" if r["loaded_by"] else "source_name"
            ),
            "source": r["loaded_by"] or "seed",
        }
        for r in snap["held"]
    ]
    for entity_id, r in snap["added"]:
        silent = bool(r.get("no_alias"))
        entity_rows.append(
            {
                "id": entity_id,
                "kind": r["kind"],
                "canonical_name": r["name"],
                "external_ref": r["ref"],
                "sport_key": None,
                "entity_metadata": {
                    "loaded_by": "cu13903:more",
                    **({"no_alias": True} if silent else {}),
                },
            }
        )
        if not silent:
            alias_rows += [
                {
                    "entity_id": entity_id,
                    "alias": name,
                    "alias_norm": normalize_alias(name),
                    "alias_type": "canonical" if name == r["name"] else "common_name",
                    "source": "cu13903:more",
                }
                for name in dict.fromkeys(r["names"])
            ]

    market_rows, outcome_rows = [], []
    for market_id, r in snap["markets"].items():
        ties = snap["ties"].get(market_id)
        links = (
            {
                "batch": "cu13903:replay",
                "title": sorted(ties["title"]),
                "options": sorted(ties["options"]),
            }
            if ties
            else None
        )
        spread = int(hashlib.sha256(str(market_id).encode()).hexdigest()[:8], 16)
        market_rows.append(
            {
                "id": market_id,
                "source": r.get("source") or "kalshi",
                "external_id": f"SNAPSHOT-{market_id}",
                "name": (r.get("name") or "")[:300],
                "category": (r.get("category") or "other")[:50],
                "llm_sport_category": (r.get("category") or "other")[:50],
                "market_tier": 1 + spread % 5,
                "volume": 1 + spread % 1_000_000,
                "status": "closed" if r.get("status") == "resolved" else "open",
                "mutually_exclusive": True,
                "market_metadata": {LINKS_KEY: links} if links else {},
            }
        )
        names = [n for n in dict.fromkeys(r.get("options") or []) if n]
        outcome_rows += [
            {
                "market_id": market_id,
                "external_id": f"{market_id}-{i}",
                "name": name[:300],
                "current_probability": round(1 / len(names), 4),
            }
            for i, name in enumerate(names)
        ]
    async with engine.begin() as conn:
        for table, rows in (
            (Entity, entity_rows),
            (EntityAlias, alias_rows),
            (FuturesMarket, market_rows),
            (FuturesOutcome, outcome_rows),
        ):
            for start in range(0, len(rows), 1000):
                await conn.execute(sa.insert(table.__table__), rows[start : start + 1000])
    async with engine.connect() as conn:
        plain = await conn.execution_options(isolation_level="AUTOCOMMIT")
        await plain.execute(sa.text(ENTITY_LINKS_INDEX_SQL))
        # The option read is bounded at a second, so it needs the index production has.
        await plain.execute(
            sa.text("CREATE INDEX ON futures_outcomes USING gin (name gin_trgm_ops)")
        )
        await plain.execute(sa.text("ANALYZE"))
    await engine.dispose()
    print(
        f"loaded {len(market_rows)} markets ({sum(1 for m in market_rows if m['status'] == 'open')} open, "
        f"{len(snap['ties'])} with ties), {len(outcome_rows)} options, {len(entity_rows)} entities"
    )


async def draw_searches(engine, args: argparse.Namespace) -> dict[str, list[tuple[str, set[int]]]]:
    """The three sets, each as (what is typed, the markets that would be right)."""
    import sqlalchemy as sa

    from app.services.entity_registry import normalize_alias
    from app.utils.search_instant_page import _SEARCH_SCAFFOLDING

    async with engine.connect() as conn:
        titles = {
            row.id: normalize_alias(row.name)
            for row in await conn.execute(
                sa.text("SELECT id, name FROM futures_markets WHERE status = 'open'")
            )
        }
        listed_in: dict[str, set[int]] = collections.defaultdict(set)
        for row in await conn.execute(sa.text("SELECT market_id, name FROM futures_outcomes")):
            if row.market_id in titles:
                listed_in[normalize_alias(row.name)].add(row.market_id)
    every_title = " | ".join(f" {t} " for t in titles.values())
    seen_in = collections.Counter(w for t in titles.values() for w in set(t.split()))

    gold = []
    for probe in json.loads(PROBES.read_text())["probes"]:
        right = {
            int(ref.split(":", 1)[1])
            for ref in probe["identity"]["entity_ids"]
            if ref.startswith("market:")
        } & set(titles)
        if right:
            gold.append((probe["presentation"]["query"], right))

    names: dict[str, list[tuple[str, set[int]]]] = collections.defaultdict(list)
    pairs = []
    for row in read_rows(args.catalog):
        forms = {normalize_alias(n) for n in (row["name"], *row["names"])} - {""}
        name = normalize_alias(row["name"])
        lists = {m for form in forms for m in listed_in.get(form, ())}
        unnamed = {m for m in lists if not any(f" {f} " in f" {titles[m]} " for f in forms)}
        if not unnamed or len(name) < 3:
            continue
        if not any(f" {form} " in every_title for form in forms):
            names[row["kind"]].append((row["name"], lists))
        pairs += [
            (row["name"], forms, m) for m in draw(unnamed, 1, key=lambda i: f"{row['name']}|{i}")
        ]

    by_name = [
        item
        for kind in sorted(names)
        for item in draw(names[kind], args.per_kind, key=lambda i: i[0])
    ]
    topic = []
    for name, forms, market_id in draw(pairs, len(pairs), key=lambda i: i[0]):
        if len(topic) >= args.topics:
            break
        own = set(normalize_alias(name).split())
        word = topic_word(titles[market_id].split(), seen_in, own | _SEARCH_SCAFFOLDING)
        if word is None:
            continue
        right = {
            m
            for form in forms
            for m in listed_in.get(form, ())
            if any(w.startswith(word) for w in titles[m].split())
        }
        topic.append((f"{name} {word}", right))
    return {"gold": gold, "name": by_name, "topic": topic}


async def replay(args: argparse.Namespace) -> dict[str, Any]:
    from unittest.mock import patch

    from httpx import ASGITransport, AsyncClient
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from app.dependencies.auth import get_optional_user
    from app.main import app
    from app.routes import events as route
    from app.services.database import build_connect_args, get_db, get_db_rw
    from app.utils.agent_origin import ORIGIN_HEADER
    from app.utils.cu_entity_search import append_entity_rows, find_entity_markets

    engine = create_async_engine(
        local_only(args.database), connect_args=build_connect_args(args.database)
    )
    async with engine.connect() as conn:
        major = (await conn.exec_driver_sql("SHOW server_version_num")).scalar()
    if int(major) < 170000:
        # Before 17 an option read with four or more words can run for minutes past its
        # own bound (each word's id list is an index key, tried in every combination).
        sys.exit("REFUSED: production runs Postgres 17, and an older one answers differently")
    maker = async_sessionmaker(engine, expire_on_commit=False)

    async def _session():
        async with maker() as session:
            yield session

    app.dependency_overrides[get_db] = _session
    app.dependency_overrides[get_db_rw] = _session
    app.dependency_overrides[get_optional_user] = lambda: None
    searches = await draw_searches(engine, args)
    totals: dict[str, Any] = {}
    detail: dict[str, Any] = {}
    asked = 0

    async def one(http, query: str, right: set[int]) -> dict[str, Any]:
        # A caller of its own for each search, or the app's per-address limit answers 429.
        nonlocal asked
        asked += 1
        response = await http.get(
            "/api/events/search",
            params={"q": query},
            headers={
                ORIGIN_HEADER: "harness",  # never counted as something a reader searched
                "x-forwarded-for": f"10.0.{asked // 250}.{asked % 250 + 1}",
            },
        )
        response.raise_for_status()
        before = [int(row["id"]) for row in response.json()["futures"]][:PAGE]
        async with maker() as session:
            found = await find_entity_markets(session, query, held=before, room=PAGE - len(before))
        after = append_entity_rows(
            before, found.market_ids, found.hits, page=PAGE, row_id=lambda market: market
        )
        return {
            "before": score(before, right),
            "after": score(after, right),
            "kept": kept_in_place(before, after),
            "state": found.state,
            "ms": found.elapsed_ms,
        }

    with patch("app.tasks.redis_state.get_redis_client", side_effect=RuntimeError("no redis")):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://replay") as http:
            for label, bound in (
                ("as it is", None),
                ("option reads cut off", lambda *a, **k: None),
            ):
                if bound is not None and not args.cut_off:
                    continue
                with patch.object(
                    route,
                    "_search_outcome_arm_bound_ms",
                    bound or route._search_outcome_arm_bound_ms,
                ):
                    for name, items in searches.items():
                        rows = [await one(http, q, right) for q, right in items]
                        totals[f"{name}, {label}"] = tally(rows)
                        detail[f"{name}, {label}"] = rows
                        print(
                            json.dumps({f"{name}, {label}": totals[f"{name}, {label}"]}), flush=True
                        )
    app.dependency_overrides.clear()
    await engine.dispose()
    return {"totals": totals, "rows": detail}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    load = sub.add_parser("load", help="build the throwaway database from the snapshot files")
    load.add_argument("--markets", action="append", required=True)
    load.add_argument("--links", required=True)
    load.add_argument("--holders", required=True)
    load.add_argument("--leave-out", action="append", required=True)
    load.add_argument("--promote", action="append", default=[])
    load.add_argument("--more-catalog", action="append", default=[])
    run = sub.add_parser("run", help="replay the three sets of searches")
    run.add_argument("--catalog", required=True)
    run.add_argument("--per-kind", type=int, default=60)
    run.add_argument("--topics", type=int, default=200)
    run.add_argument("--cut-off", action="store_true")
    run.add_argument("--out")
    for command in (load, run):
        command.add_argument("--database", required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    # Set, not defaulted: the app opens its own connections from this variable, and one
    # left over from another shell would send half the replay to another database.
    os.environ["DATABASE_URL"] = local_only(args.database)
    if args.command == "load":
        asyncio.run(build(args))
        return 0
    result = asyncio.run(replay(args))
    if args.out:
        Path(args.out).write_text(json.dumps(result["totals"], indent=1, sort_keys=True) + "\n")
    moved = sum(t["pages_where_an_old_row_moved"] for t in result["totals"].values())
    return 1 if moved else 0


if __name__ == "__main__":
    raise SystemExit(main())
