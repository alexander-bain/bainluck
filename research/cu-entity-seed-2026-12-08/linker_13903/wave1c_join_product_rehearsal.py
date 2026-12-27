"""#13903: rehearse the product's own join (`entity_registry.join_catalog_copy`) on the 112 Wave 1 doubles.

The earlier rehearsal (`wave1c_join_rehearsal.py`) used a function written here. This one calls the product's:
the dry run, the join, the link file once more, then the undo and the link file again, and checks that the
undo ends where the join began, entity ids included.

Usage: PYTHONPATH=<backend> python3 wave1c_join_product_rehearsal.py postgresql+asyncpg://postgres@127.0.0.1:PORT/EMPTY_DB
Private database only. It builds production after Wave 1 as far as this work can see it, loads Wave 1b and
Wave 2, and joins on top of that.
"""
import asyncio
import collections
import json
import os
import sys
from urllib.parse import urlsplit

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import wave1b_run as run
import wave1b_run_selftest as rehearsal
from app.services import entity_link_backfill as lb
from app.services import entity_registry as er

HERE = os.path.dirname(os.path.abspath(__file__))
PAIRS = os.path.join(HERE, "wave1b", "wave_1_entities_beside_an_older_row.jsonl")
GRADED = os.path.join(HERE, "wave1b", "join_pairs_wave1c.jsonl")
W1C = "wave1c-20261226"


def product_pairs():
    """The 112 pairs in the shape the product reads: what a grader is shown is what is joined."""
    return [{"keep_id": p["older_row"], "copy_id": p["made_by_wave_1"], "ref": p["public_ref"], "kind": p["kind"],
             "keep_name": p["older_name"], "copy_name": p["its_name"]} for p in run.rows(PAIRS)]


async def main(url):
    if urlsplit(url).hostname not in {"127.0.0.1", "localhost", "::1"}:
        sys.exit("REFUSED: a rehearsal runs on this machine's own database only.")
    engine = create_async_engine(url)
    await rehearsal.build(engine)
    pairs, out = product_pairs(), {}
    with open(GRADED, "w") as f:
        f.writelines(json.dumps(p, ensure_ascii=False, sort_keys=True) + "\n" for p in pairs)
    ties_on = {p["made_by_wave_1"]: p["ties"] for p in run.rows(PAIRS)}
    async with async_sessionmaker(engine, expire_on_commit=False)() as s:
        for step in run.STEPS:
            await run.load(s, step, True)

        async def look():
            ents = {i: (k, n, r) for i, k, n, r in (await s.execute(sa.text("select id, kind, canonical_name, external_ref from entities"))).all()}
            names = collections.defaultdict(set)
            for n, i in (await s.execute(sa.text("select alias_norm, entity_id from entity_aliases"))).all():
                names[n].add(i)
            tied = {m: (tuple(v["title"]), tuple(v["options"])) for m, v in (await s.execute(sa.text(
                "select id, market_metadata->'cu_entity_links' from futures_markets where market_metadata ? 'cu_entity_links'"))).all()}
            return ents, {n: frozenset(i) for n, i in names.items()}, tied

        def reach(state, name):
            """Markets a typed name leads to: name -> entities with a public id -> markets tied to one."""
            ents, names, tied = state
            ids = {i for i in names.get(er.normalize_alias(name), ()) if (ents[i][2] or "").startswith("wikidata:")}
            return sum(1 for t, o in tied.values() if ids & (set(t) | set(o)))

        before = await look()
        dry = await er.join_catalog_copies(s, pairs, batch=W1C)
        await s.commit()
        assert await look() == before, "the dry run wrote something"
        out["dry_run"] = {k: dry[k] for k in ("pairs_read", "pairs_by_outcome", "names_that_move")}
        out["not_joined"] = [{k: v for k, v in one.items() if k != "dry_run"} for one in dry["not_joined"]]

        real = await er.join_catalog_copies(s, pairs, batch=W1C, dry_run=False)
        assert real["pairs_by_outcome"].get("joined") == dry["pairs_by_outcome"].get("would_join"), real["pairs_by_outcome"]
        again = await er.join_catalog_copies(s, pairs, batch=W1C, dry_run=False)
        out["joined"], out["a_second_run"] = real["pairs_by_outcome"], again["pairs_by_outcome"]
        waiting = {one["copy_id"] for one in real["not_joined"]}
        joined = [p for p in pairs if p["copy_id"] not in waiting]
        gone, to = {p["copy_id"] for p in joined}, {p["copy_id"]: p["keep_id"] for p in joined}
        middle = await look()
        out["ties_left_on_an_id_that_is_gone_until_the_link_file_runs"] = sum(len(gone & (set(t) | set(o))) for t, o in middle[2].values())

        moved = await lb.backfill_entity_links(s, run.path_of("links"), batch=run.W1, dry_run=False)
        after = await look()
        move = lambda ids: tuple(sorted({to.get(i, i) for i in ids}))
        assert set(before[0]) - set(after[0]) == gone and set(after[0]) <= set(before[0])
        assert after[2] == {m: (move(t), move(o)) for m, (t, o) in before[2].items()}, "a tie was lost, added or moved elsewhere"
        assert {n: frozenset(to.get(i, i) for i in ids) for n, ids in before[1].items()} == after[1], "a name was lost or changed hands"
        assert not any(gone & (set(t) | set(o)) for t, o in after[2].values())
        out["entities_removed"], out["markets_rewritten"] = len(gone), moved["markets_written"]
        out["ties"] = sum(len(t) + len(o) for t, o in after[2].values())
        out["ties_moved"] = sum(len(gone & (set(t) | set(o))) for t, o in before[2].values())
        out["ties_the_pairs_file_counted"] = sum(ties_on[i] for i in gone)
        top = sorted(joined, key=lambda p: -ties_on[p["copy_id"]])[:8]
        out["markets_reached_by_the_older_name"] = {p["keep_name"]: [reach(before, p["keep_name"]), reach(after, p["keep_name"])] for p in top}
        out["older_names_that_reached_nothing_before"] = sum(1 for p in joined if not reach(before, p["keep_name"]))
        out["older_names_that_reach_a_market_after"] = sum(1 for p in joined if reach(after, p["keep_name"]))
        out["copy_names_that_still_reach_their_markets"] = sum(1 for p in joined if reach(after, p["copy_name"]) >= reach(before, p["copy_name"]) > 0)

        asked = await er.undo_catalog_join(s, batch=W1C)
        await s.commit()
        assert await look() == after, "the undo's dry run wrote something"
        undone = await er.undo_catalog_join(s, batch=W1C, dry_run=False)
        back = await lb.backfill_entity_links(s, run.path_of("links"), batch=run.W1, dry_run=False)
        end = await look()
        assert end == before, "the undo did not end where the join began"
        out["undo"] = {"dry_run": {k: asked[k] for k in ("keepers", "copies_to_make_again", "names_the_join_added")},
                       "copies_made_again": undone["copies_made_again"], "copies_left_out": undone["copies_left_out"],
                       "markets_rewritten": back["markets_written"],
                       "ends": "every entity id, ref, name and tie as before the join"}
    await engine.dispose()
    json.dump(out, open(os.path.join(HERE, "wave1b", "join_product_rehearsal.json"), "w"), indent=1, ensure_ascii=False)
    print(json.dumps(out, indent=1, ensure_ascii=False))
    print("PRODUCT JOIN REHEARSAL OK")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    asyncio.run(main(sys.argv[1]))
