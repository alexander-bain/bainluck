"""Offline backfill of graded market-and-entity ties (#13903, step 5). Dry run by default.

The linker's graded ties (which entity a market's title or option names) are
exported as a file of ``{"market_id", "ref", "kind", "name", "role", "how"}``
rows, where ``ref`` is the entity's catalog reference (``wikidata:Q…`` or
``bl:…``). Once the catalog is loaded (``entity_registry.seed_from_catalog``),
this writes each market's ties onto the market, by entity id, with no model
and never inside ``GET /api/feed``.

WHERE THEY GO. One key of ``futures_markets.market_metadata``::

    "cu_entity_links": {"batch": "cu13903:<batch>", "title": [12, 40], "options": [7, 9, 33]}

* It is a key of its own, beside the enrichment's ``discover_llm`` profile. The
  profile is rewritten on every enrichment pass; this key is merged with ``||``
  like every other job's own key, so neither writer loses the other's work.
* The Kalshi and Polymarket parent polls REPLACE a market's metadata with a
  fresh dict and carry back only ``futures_liveness.CARRIED_METADATA_KEYS``.
  This key is on that list (it is defined there), so a refresh keeps the ties
  and the batch tag while every venue field still arrives fresh.
* Ids only, title ties apart from option ties. A market with three hundred
  teams in its list carries three hundred integers, not three hundred objects:
  ``market_metadata`` rides on rows the feed reads.
* ``updated_at`` is NOT touched: this adds a fact about the market, it does not
  change the market, and bumping 21,000 rows would look like 21,000 changes to
  everything that watches that column.

WHAT IS NEVER DONE. A market whose metadata is neither absent nor a JSON object
(the two legacy shapes) is left alone and counted. A tie whose entity is not in
the registry (the loader skipped it: its name is shared) is left out and
counted; a tie to an entity of another kind than the file says is left out. A
market that already carries the key from ANOTHER batch is not overwritten: that
batch is taken back first.

UNDO. ``remove_link_backfill(batch=…)`` drops the key from exactly the markets
whose key carries that batch's tag, and puts back NULL where this run made the
object. Take a link batch back BEFORE the catalog batch its entities came from.

Nothing here is scheduled or exposed by a route, and a real run is the owner's
line: after the grades, the sealed 300, the unique index and the catalog load.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Optional

from sqlalchemy import Integer, bindparam, case, func, literal_column, select, update
from sqlalchemy import column as sa_column
from sqlalchemy import table as sa_table
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import Entity
from app.services.entity_registry import CATALOG_KINDS, catalog_tag
from app.utils.futures_liveness import ENTITY_LINKS_METADATA_KEY

# One name, two readers: the venue polls carry this key back when they rebuild a
# market's metadata (`futures_liveness.CARRIED_METADATA_KEYS`).
LINKS_KEY = ENTITY_LINKS_METADATA_KEY
ROLES = ("title", "option")
MAX_IDS_PER_MARKET = 1000  # the widest list on the roster is a few hundred names
_CHUNK = 500
_SAMPLE = 20

SKIP_INVALID = "invalid_row"
SKIP_NO_ENTITY = "entity_not_in_the_registry"
SKIP_KIND = "entity_is_another_kind"
SKIP_NO_MARKET = "market_not_found"
SKIP_SHAPE = "market_metadata_is_not_an_object"
SKIP_OTHER_BATCH = "written_by_another_batch"
SKIP_SAME = "already_written"
SKIP_TOO_MANY = "more_ties_than_a_market_may_carry"

# A light table clause, not the mapped class: the mapped ``updated_at`` carries
# ``onupdate=now()`` and this write must not bump it (see the module text).
_MARKETS = sa_table(
    "futures_markets", sa_column("id", Integer), sa_column("market_metadata", JSONB)
)


@dataclass(frozen=True)
class MarketState:
    """What a market's metadata looks like now, as far as this job needs to know."""

    shape: Optional[
        str
    ]  # jsonb_typeof(market_metadata): 'object', 'array', 'string', … or None when NULL
    links: Optional[dict[str, Any]] = None  # the value under LINKS_KEY, if any


@dataclass
class BackfillPlan:
    write: dict[int, dict[str, Any]] = field(default_factory=dict)  # market id -> payload
    skipped_links: list[dict[str, Any]] = field(default_factory=list)
    skipped_markets: list[dict[str, Any]] = field(default_factory=list)
    rows_read: int = 0

    def summary(self) -> dict[str, Any]:
        def by_reason(items: list[dict[str, Any]]) -> dict[str, int]:
            out: dict[str, int] = {}
            for item in items:
                out[item["why"]] = out.get(item["why"], 0) + 1
            return dict(sorted(out.items()))

        return {
            "rows_read": self.rows_read,
            "markets_to_write": len(self.write),
            "ties_to_write": sum(len(p["title"]) + len(p["options"]) for p in self.write.values()),
            "links_skipped_by_reason": by_reason(self.skipped_links),
            "markets_skipped_by_reason": by_reason(self.skipped_markets),
        }


def _row_problem(row: Any) -> Optional[str]:
    if not isinstance(row, dict):
        return "not an object"
    market_id = row.get("market_id")
    if isinstance(market_id, bool) or not isinstance(market_id, int) or market_id <= 0:
        return "no market id"
    if not isinstance(row.get("ref"), str) or not row["ref"] or len(row["ref"]) > 200:
        return "no ref"
    if row.get("kind") not in CATALOG_KINDS:
        return f"kind {row.get('kind')!r} is not a catalog kind"
    if row.get("role") not in ROLES:
        return "role is neither title nor option"
    return None


def plan_link_backfill(
    rows: Iterable[Any],
    *,
    entity_ids: dict[tuple[str, str], int],
    kinds_by_ref: dict[str, set[str]],
    markets: dict[int, MarketState],
    tag: str,
) -> BackfillPlan:
    """Decide, without touching a database, which markets get which entity ids.

    ``entity_ids`` maps ``(kind, ref)`` to the registry's entity id;
    ``kinds_by_ref`` says under which kinds a ref exists at all (to tell "not
    loaded" from "loaded as another kind"); ``markets`` holds the current state
    of every market the file names that exists. The same file planned again
    after it was written plans nothing.
    """
    plan = BackfillPlan()
    wanted: dict[int, dict[str, set[int]]] = {}
    for row in rows:
        plan.rows_read += 1
        problem = _row_problem(row)
        if problem:
            plan.skipped_links.append(
                {"why": SKIP_INVALID, "detail": problem, "row": plan.rows_read}
            )
            continue
        market_id, ref, kind = int(row["market_id"]), row["ref"], row["kind"]
        entity_id = entity_ids.get((kind, ref))
        if entity_id is None:
            why = SKIP_KIND if kinds_by_ref.get(ref) else SKIP_NO_ENTITY
            plan.skipped_links.append({"why": why, "market_id": market_id, "ref": ref})
            continue
        if market_id not in markets:
            plan.skipped_links.append({"why": SKIP_NO_MARKET, "market_id": market_id, "ref": ref})
            continue
        slot = "title" if row["role"] == "title" else "options"
        wanted.setdefault(market_id, {"title": set(), "options": set()})[slot].add(int(entity_id))

    for market_id in sorted(wanted):
        state = markets[market_id]
        payload: dict[str, Any] = {
            "batch": tag,
            "title": sorted(wanted[market_id]["title"]),
            "options": sorted(wanted[market_id]["options"]),
        }
        if state.shape is None:
            payload["made_the_object"] = True  # so undo can put NULL back
        ties = len(payload["title"]) + len(payload["options"])
        if state.shape not in (None, "object"):
            why: Optional[str] = SKIP_SHAPE
        elif ties > MAX_IDS_PER_MARKET:
            why = SKIP_TOO_MANY
        elif isinstance(state.links, dict) and state.links.get("batch") != tag:
            why = SKIP_OTHER_BATCH
        elif state.links is not None and not isinstance(state.links, dict):
            why = SKIP_OTHER_BATCH  # something else sits under the key: never overwritten
        elif isinstance(state.links, dict) and (
            state.links.get("title") == payload["title"]
            and state.links.get("options") == payload["options"]
        ):
            why = SKIP_SAME
        else:
            why = None
        if why:
            plan.skipped_markets.append({"why": why, "market_id": market_id, "ties": ties})
            continue
        if isinstance(state.links, dict) and state.links.get("made_the_object"):
            payload["made_the_object"] = (
                True  # a re-run with more ties keeps what the first run knew
            )
        plan.write[market_id] = payload
    return plan


def _chunks(items: list, size: int) -> Iterable[list]:
    for start in range(0, len(items), size):
        yield items[start : start + size]


async def _snapshot(
    session: AsyncSession, refs: set[str], market_ids: set[int]
) -> tuple[dict[tuple[str, str], int], dict[str, set[str]], dict[int, MarketState]]:
    """Entity ids for these refs and the state of these markets. Plain values only."""
    entity_ids: dict[tuple[str, str], int] = {}
    kinds_by_ref: dict[str, set[str]] = {}
    for chunk in _chunks(sorted(refs), _CHUNK):
        result = await session.execute(
            select(Entity.id, Entity.kind, Entity.external_ref).where(
                Entity.external_ref.in_(chunk)
            )
        )
        for entity_id, kind, ref in result:
            entity_ids[(str(kind), str(ref))] = int(entity_id)
            kinds_by_ref.setdefault(str(ref), set()).add(str(kind))
    if refs:
        # A promoted entity is known to the file by the ref it was loaded under.
        result = await session.execute(
            select(Entity.id, Entity.kind, Entity.entity_metadata["former_refs"]).where(
                Entity.entity_metadata.has_key("former_refs")  # noqa: W601 (JSONB ?)
            )
        )
        for entity_id, kind, former in result:
            for ref in former or []:
                if isinstance(ref, str) and ref in refs:
                    entity_ids.setdefault((str(kind), ref), int(entity_id))
                    kinds_by_ref.setdefault(ref, set()).add(str(kind))
    markets: dict[int, MarketState] = {}
    for chunk in _chunks(sorted(market_ids), _CHUNK):
        result = await session.execute(
            select(
                _MARKETS.c.id,
                func.jsonb_typeof(_MARKETS.c.market_metadata),
                _MARKETS.c.market_metadata.op("->")(literal_column(f"'{LINKS_KEY}'")),
            ).where(_MARKETS.c.id.in_(chunk))
        )
        for market_id, shape, links in result:
            markets[int(market_id)] = MarketState(shape=shape, links=links)
    return entity_ids, kinds_by_ref, markets


def _write_statement(market_id: int, payload: dict[str, Any]):
    """One market: set the key, keep every other key, leave ``updated_at`` alone.

    The WHERE repeats the plan's own conditions, so a market whose metadata
    changed shape, or gained the key from another writer, since the snapshot is
    simply not written (0 rows) instead of being overwritten.
    """
    metadata = _MARKETS.c.market_metadata
    # A typed bind of the dict itself (never `cast(json.dumps(...), JSONB)`, which
    # double-encodes: tests/test_jsonb_containment_bind.py).
    patch = bindparam("links_patch", {LINKS_KEY: payload}, type_=JSONB)
    held = metadata.op("->")(literal_column(f"'{LINKS_KEY}'"))
    return (
        update(_MARKETS)
        .where(
            _MARKETS.c.id == market_id,
            (metadata.is_(None)) | (func.jsonb_typeof(metadata) == "object"),
            (held.is_(None)) | (held.op("->>")(literal_column("'batch'")) == payload["batch"]),
        )
        .values(
            market_metadata=func.coalesce(metadata, literal_column("'{}'::jsonb")).op("||")(patch)
        )
    )


async def _apply(session: AsyncSession, plan: BackfillPlan) -> dict[str, int]:
    written = lost_the_race = 0
    for chunk in _chunks(sorted(plan.write), 200):
        for market_id in chunk:
            result = await session.execute(_write_statement(market_id, plan.write[market_id]))
            if int(result.rowcount or 0) == 1:
                written += 1
            else:
                lost_the_race += 1
        await session.commit()
    return {"markets_written": written, "markets_changed_since_the_plan": lost_the_race}


async def backfill_entity_links(
    session: AsyncSession, path: str, *, batch: str, dry_run: bool = True
) -> dict[str, Any]:
    """Write a link file's ties onto their markets. Dry run unless told otherwise.

    Returns the plan's counts, a sample of what was skipped, and (on a real
    run) what was written. A second run of the same file writes nothing.
    """
    from app.services.entity_registry import read_catalog

    tag = catalog_tag(batch)
    rows = read_catalog(path)
    refs = {r["ref"] for r in rows if isinstance(r, dict) and isinstance(r.get("ref"), str)}
    market_ids = {
        int(r["market_id"])
        for r in rows
        if isinstance(r, dict)
        and isinstance(r.get("market_id"), int)
        and not isinstance(r.get("market_id"), bool)
    }
    entity_ids, kinds_by_ref, markets = await _snapshot(session, refs, market_ids)
    plan = plan_link_backfill(
        rows, entity_ids=entity_ids, kinds_by_ref=kinds_by_ref, markets=markets, tag=tag
    )
    result: dict[str, Any] = {"batch": tag, "dry_run": dry_run, **plan.summary()}
    result["skipped_links_sample"] = plan.skipped_links[:_SAMPLE]
    result["skipped_markets_sample"] = plan.skipped_markets[:_SAMPLE]
    result.update({"markets_written": 0, "markets_changed_since_the_plan": 0})
    if not dry_run and plan.write:
        result.update(await _apply(session, plan))
    return result


async def remove_link_backfill(
    session: AsyncSession, *, batch: str, dry_run: bool = True
) -> dict[str, Any]:
    """Take one link batch back: drop the key from the markets that carry its tag.

    Every other key of the market's metadata stays. Where this batch made the
    object out of NULL and nothing else has been added since, NULL is put back.
    Counts only, unless ``dry_run=False``.
    """
    tag = catalog_tag(batch)
    metadata = _MARKETS.c.market_metadata
    held = metadata.op("->")(literal_column(f"'{LINKS_KEY}'"))
    mine = held.op("->>")(literal_column("'batch'")) == tag
    count = int(
        (await session.execute(select(func.count()).select_from(_MARKETS).where(mine))).scalar_one()
    )
    result: dict[str, Any] = {"batch": tag, "dry_run": dry_run, "markets_carrying_the_batch": count}
    if dry_run or not count:
        return result
    without = metadata.op("-")(literal_column(f"'{LINKS_KEY}'"))
    made_it = held.op("->>")(literal_column("'made_the_object'")) == "true"
    done = await session.execute(
        update(_MARKETS)
        .where(mine)
        .values(
            market_metadata=case(
                (made_it & (without == literal_column("'{}'::jsonb")), None),
                else_=without,
            )
        )
    )
    await session.commit()
    result["markets_restored"] = int(done.rowcount or 0)
    return result
