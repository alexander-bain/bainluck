"""#13903: rehearse joining the 112 Wave 1 entities that sit beside an older registry row for the same thing.

"Manchester City F.C." (made by Wave 1, holds the public id and the ties) beside "Manchester City" (older, holds
the name people type). The older row keeps its id, takes the public id and the copy's names; the copy goes; the
one links file, run once more, moves the ties. `fold` below is what the product function would be: a check, one
delete and the product's own promote(), in one transaction. It is not in the product yet.

Usage: PYTHONPATH=<backend> python3 wave1c_join_rehearsal.py postgresql+asyncpg://postgres@127.0.0.1:PORT/EMPTY_DB
Private database only. It builds production after Wave 1, loads Wave 1b and Wave 2, and joins on top of that.
"""
import asyncio
import collections
import json
import os
import sys
from urllib.parse import urlsplit

import sqlalchemy as sa
import sqlalchemy.orm
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import wave1b_run as run
import wave1b_run_selftest as rehearsal
from app.models.models import Entity, EntityAlias
from app.services import entity_link_backfill as lb
from app.services import entity_registry as er

HERE = os.path.dirname(os.path.abspath(__file__))
PAIRS = os.path.join(HERE, "wave1b", "wave_1_entities_beside_an_older_row.jsonl")
W1C = "wave1c-20261226"


async def fold(s, keep_id, copy_id, *, batch, dry_run=True):
    """The copy a catalog load made goes; the older row of the same thing takes its public id and names."""
    found = {i: (kind, ref, (notes or {}).get("loaded_by")) for i, kind, ref, notes in (await s.execute(
        sa.select(Entity.id, Entity.kind, Entity.external_ref, Entity.entity_metadata).where(Entity.id.in_([keep_id, copy_id])))).all()}
    if set(found) != {keep_id, copy_id}:
        return {"status": "not_found"}
    (kind, _, made), (copy_kind, ref, copy_made) = found[keep_id], found[copy_id]
    if kind != copy_kind or made or not (copy_made or "").startswith("cu13903:") or not (ref or "").startswith("wikidata:"):
        return {"status": "refused", "why": "only a copy made by a catalog load goes, into an older row of its kind"}
    names = [n for n, in (await s.execute(sa.select(EntityAlias.alias).where(EntityAlias.entity_id == copy_id).order_by(EntityAlias.id))).all()]
    asked = await er.promote(s, keep_id, ref, batch=batch, names=names)
    if asked["status"] != "conflict" or asked["held_by"] != copy_id:
        return {"status": "refused", "why": f"promote says {asked['status']}: {asked.get('why')}"}
    # promote() looks for a holder first and for same-name copies second, so its dry run cannot see these yet.
    keep, twin = sa.orm.aliased(Entity), sa.orm.aliased(Entity)
    family = lambda e: sa.func.split_part(sa.func.lower(sa.func.coalesce(e.sport_key, "")), "_", 1)
    twins = [i for i, in (await s.execute(sa.select(twin.id).join(keep, sa.and_(
        keep.kind == twin.kind, keep.canonical_name == twin.canonical_name, family(keep) == family(twin))).where(
        keep.id == keep_id, twin.id.notin_([keep_id, copy_id])))).all()]
    if twins:
        return {"status": "waits", "why": "the older row still has same-name copies in its sport", "copies": sorted(twins)}
    if dry_run:
        return {"status": "would_fold", "names": len(names)}
    await s.execute(sa.delete(Entity).where(Entity.id == copy_id))
    done = await er.promote(s, keep_id, ref, batch=batch, names=names, dry_run=False)
    if done["status"] != "promoted":
        await s.rollback()
        return {"status": "refused", "why": f"promote says {done['status']}: {done.get('why')}"}
    return {"status": "folded", "names": len(names)}


async def main(url):
    if urlsplit(url).hostname not in {"127.0.0.1", "localhost", "::1"}:
        sys.exit("REFUSED: a rehearsal runs on this machine's own database only.")
    engine = create_async_engine(url)
    await rehearsal.build(engine)
    pairs, out = run.rows(PAIRS), {}
    async with async_sessionmaker(engine, expire_on_commit=False)() as s:
        for step in run.STEPS:
            await run.load(s, step, True)

        async def look():
            ents = {i: (k, n, r) for i, k, n, r in (await s.execute(sa.text("select id, kind, canonical_name, external_ref from entities"))).all()}
            names = collections.defaultdict(set)
            for n, i in (await s.execute(sa.text("select alias_norm, entity_id from entity_aliases"))).all():
                names[n].add(i)
            tied = {m: (frozenset(v["title"]), frozenset(v["options"])) for m, v in (await s.execute(sa.text(
                "select id, market_metadata->'cu_entity_links' from futures_markets where market_metadata ? 'cu_entity_links'"))).all()}
            return ents, dict(names), tied

        def reach(state, name):
            """Ties a typed name leads to: name -> entities with a public id -> markets."""
            ents, names, tied = state
            ids = {i for i in names.get(er.normalize_alias(name), ()) if ents[i][2]}
            return sum(1 for t, o in tied.values() if ids & (t | o))

        before = await look()
        asked = [(p, await fold(s, p["older_row"], p["made_by_wave_1"], batch=W1C)) for p in pairs]
        said = collections.Counter(a["status"] for _, a in asked)
        assert set(said) <= {"would_fold", "waits"} and await look() == before, said
        out["dry_run"] = dict(said)
        out["waits"] = [{**{k: p[k] for k in ("its_name", "older_name", "older_sport", "older_row", "made_by_wave_1", "ties")}, "copies": a["copies"]} for p, a in asked if a["status"] == "waits"]
        pairs = [p for p, a in asked if a["status"] == "would_fold"]
        for p in pairs:
            assert (await fold(s, p["older_row"], p["made_by_wave_1"], batch=W1C, dry_run=False))["status"] == "folded", p
        again = collections.Counter([(await fold(s, p["older_row"], p["made_by_wave_1"], batch=W1C, dry_run=False))["status"] for p in pairs])
        assert again == {"not_found": len(pairs)}, again
        done = await lb.backfill_entity_links(s, run.path_of("links"), batch=run.W1, dry_run=False)
        after = await look()
        gone = {p["made_by_wave_1"] for p in pairs}
        to = {p["made_by_wave_1"]: p["older_row"] for p in pairs}
        move = lambda ids: frozenset(to.get(i, i) for i in ids)
        assert set(before[0]) - set(after[0]) == gone and set(after[0]) <= set(before[0])
        assert after[2] == {m: (move(t), move(o)) for m, (t, o) in before[2].items()}, "a tie was lost, added or moved elsewhere"
        assert {n: move(i) for n, i in before[1].items()} == {n: frozenset(i) for n, i in after[1].items()}, "a name was lost or changed hands"
        out["entities_removed"], out["markets_rewritten"] = len(gone), done["markets_written"]
        out["ties"] = sum(len(t) + len(o) for t, o in after[2].values())
        out["ties_moved"] = sum(len(gone & (t | o)) for t, o in before[2].values())
        out["markets_reached_by_the_older_name"] = {p["older_name"]: [reach(before, p["older_name"]), reach(after, p["older_name"])] for p in sorted(pairs, key=lambda p: -p["ties"])[:8]}
        out["older_names_that_reached_nothing_before"] = sum(1 for p in pairs if not reach(before, p["older_name"]))
        out["older_names_that_reach_a_market_after"] = sum(1 for p in pairs if reach(after, p["older_name"]))

        # undo: the older rows give the id and the names back, Wave 1's file makes the copies again, the ties follow
        await er.remove_catalog_batch(s, batch=W1C, dry_run=False)
        back = await er.seed_from_catalog(s, os.path.join(HERE, "export", "cu13903_catalog_wave1.jsonl.gz"), batch=run.W1, dry_run=False)
        await lb.backfill_entity_links(s, run.path_of("links"), batch=run.W1, dry_run=False)
        end = await look()
        by_ref = lambda state: {m: ({state[0][i][2] or i for i in t}, {state[0][i][2] or i for i in o}) for m, (t, o) in state[2].items()}
        assert back["entities_made"] == len(pairs) and by_ref(end) == by_ref(before)
        assert {(k, n, r) for k, n, r in end[0].values()} == {(k, n, r) for k, n, r in before[0].values()}
        out["undo"] = f"{len(pairs)} copies made again (new ids), every ref, name and tie as before the join"
    await engine.dispose()
    json.dump(out, open(os.path.join(HERE, "wave1b", "join_rehearsal.json"), "w"), indent=1, ensure_ascii=False)
    print(json.dumps(out, indent=1, ensure_ascii=False))
    print("JOIN REHEARSAL OK")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    asyncio.run(main(sys.argv[1]))
