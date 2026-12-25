"""#13903: rehearse Wave 1b and Wave 2 with the PRODUCT'S OWN CODE on a private, empty Postgres.

It rebuilds the slice of the production registry that wave1b/holders.csv describes (same entity
ids, kinds, names, refs, sport keys), writes Wave 1's ties, and checks that this reproduces the
production load report exactly. Then it runs each step in order and checks every invariant:

  Track A   promote() on each row of wave1b/track_a_promote.jsonl
  B1        seed_from_catalog() on the B1 slice
  B2        seed_from_catalog() on the B2 slice. A backend without the no_alias option must refuse
            every row (the safe failure); one with it must make the entities and add no name
  links     backfill_entity_links() on the ONE links file (Wave 1's and Wave 2's ties), under the Wave 1 batch,
            after each step. Once that file has run, always run that file: a run with Wave 1's file
            alone would write the smaller set back
  Wave 2    seed_from_catalog() on wave2/'s catalog, then the links file again
  undo      every batch taken back, and the registry compared with how it started

It refuses any database that is not on this machine. It never sees production.

Usage: PYTHONPATH=<backend> python3 wave1b_rehearsal.py postgresql+asyncpg://postgres@127.0.0.1:PORT/EMPTY_DB
"""
import asyncio, collections, csv, gzip, json, os, sys, time
from urllib.parse import urlsplit

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.models.models import Base, Entity, EntityAlias, Sport, Team
from app.services import entity_link_backfill as lb
from app.services import entity_registry as er

HERE = os.path.dirname(os.path.abspath(__file__))
P = lambda *a: os.path.join(HERE, *a)
W1, W1B, W2 = "wave1-20261225", "wave1b-20261225", "wave2-20261225"
LINKS_1, LINKS_ALL = P("export", "cu13903_links_wave1.jsonl.gz"), P("wave2", "cu13903_links_wave1_plus_wave2.jsonl.gz")
B1, B2 = P("wave1b", "cu13903_catalog_wave1b_b1.jsonl.gz"), P("wave1b", "cu13903_catalog_wave1b_b2_no_alias.jsonl.gz")
PRODUCTION = {"entities": 6474, "markets": 18474, "ties": 56240}      # the load report on the issue


def rows(path):
    with (gzip.open(path, "rt") if path.endswith(".gz") else open(path)) as f:
        return [json.loads(l) for l in f if l.strip()]


async def main(url):
    if urlsplit(url).hostname not in {"127.0.0.1", "localhost", "::1"}:
        sys.exit("REFUSED: a rehearsal runs on this machine's own database only.")
    engine = create_async_engine(url)
    out, started = {}, time.time()
    async with engine.begin() as c:
        if (await c.execute(sa.text("select count(*) from information_schema.tables where table_schema='public'"))).scalar_one():
            sys.exit("REFUSED: the database is not empty.")
        await c.run_sync(lambda s: Base.metadata.create_all(s, tables=[Sport.__table__, Team.__table__, Entity.__table__, EntityAlias.__table__]))
        await c.execute(sa.text("create unique index if not exists uq_entities_kind_external_ref on entities (kind, external_ref) where external_ref is not null"))
        await c.execute(sa.text("create table futures_markets (id integer primary key, market_metadata jsonb)"))
        held = list(csv.DictReader(open(P("wave1b", "holders.csv"), newline="")))
        seen = {}
        for r in held:
            seen.setdefault(int(r["entity_id"]), r)
        await c.execute(sa.insert(Entity.__table__), [
            {"id": i, "kind": r["kind"], "canonical_name": r["canonical_name"], "external_ref": r["external_ref"] or None, "sport_key": r["sport_key"] or None,
             "confidence": 1.0, "entity_metadata": {"loaded_by": r["loaded_by"]} if r["loaded_by"] else {}} for i, r in seen.items()])
        await c.execute(sa.insert(EntityAlias.__table__), [
            {"entity_id": int(r["entity_id"]), "alias": r["alias_norm"], "alias_norm": r["alias_norm"], "alias_type": er.ALIAS_COMMON_NAME,
             "source": r["loaded_by"] or "before", "confidence": 1.0} for r in held])
        await c.execute(sa.text("select setval(pg_get_serial_sequence('entities','id'), (select max(id) + 1000 from entities))"))
        markets = sorted({int(l["market_id"]) for l in rows(LINKS_ALL)})
        await c.execute(sa.text("insert into futures_markets (id, market_metadata) select unnest(cast(:ids as int[])), '{\"discover_llm\": {\"topic\": \"kept\"}}'::jsonb"), {"ids": markets})
    async with async_sessionmaker(engine, expire_on_commit=False)() as s:
        async def look():
            """Who holds each name, how many entities, and which ties each market carries."""
            names = collections.defaultdict(set)
            for n, i in (await s.execute(sa.text("select alias_norm, entity_id from entity_aliases"))).all():
                names[n].add(i)
            ents = {i: (k, n, r, (sk or "").lower().split("_", 1)[0]) for i, k, n, r, sk in
                    (await s.execute(sa.text("select id, kind, canonical_name, external_ref, sport_key from entities"))).all()}
            ties = {m: v for m, v in (await s.execute(sa.text(f"select id, market_metadata->'{lb.LINKS_KEY}' from futures_markets"))).all()}
            return dict(names), ents, {m: (set(v["title"]) | {-x for x in v["options"]} if v else set()) for m, v in ties.items()}

        def twins(ents):
            c = collections.Counter((k, n, f) for k, n, _, f in ents.values() if k in ("person", "team"))
            return {x for x, n in c.items() if n > 1}

        def check(label, before, after, entities_added, held_unchanged=True):
            (n0, e0, t0), (n1, e1, t1) = before, after
            made = len(e1) - len(e0)
            assert made == entities_added, (label, "entities made", made, "expected", entities_added)
            changed = [n for n in n0 if n1.get(n, set()) != n0[n]]
            assert not (held_unchanged and changed), (label, "a held name changed hands", changed[:5])
            lost = [m for m in t0 if not t0[m] <= t1[m]]
            assert not lost, (label, "a market lost a tie", lost[:5])
            assert not (twins(e1) - twins(e0)), (label, "a new same-name pair in one sport", sorted(twins(e1) - twins(e0))[:5])
            r = {"entities_made": made, "names_added": sum(map(len, n1.values())) - sum(map(len, n0.values())), "held_names_that_changed_hands": len(changed),
                 "new_same_name_pairs_in_one_sport": 0, "ties_added": sum(map(len, t1.values())) - sum(map(len, t0.values())),
                 "markets_that_gained": sum(1 for m in t1 if t1[m] != t0[m]), "markets_that_lost_a_tie": 0}
            out[label] = r
            print(f"{label:28s} {json.dumps(r)}")
            return after

        # 0. the starting point is the production load report
        blank = await look()
        real = await lb.backfill_entity_links(s, LINKS_1, batch=W1, dry_run=False)
        base = await look()
        got = {"entities": sum(1 for r in seen.values() if r["loaded_by"]), "markets": real["markets_written"], "ties": sum(map(len, base[2].values()))}
        assert got == PRODUCTION, ("this does not reproduce the production report", got, PRODUCTION)
        print("Wave 1 reproduced exactly:", got)
        again = await er.seed_from_catalog(s, P("export", "cu13903_catalog_wave1.jsonl.gz"), batch=W1)
        assert again["entities_to_make"] == 0
        out["wave_1_reproduced"] = {**got, "the_wave_1_file_again_would_make": 0, "rows_skipped_by_reason": again["rows_skipped_by_reason"]}

        # the one links file, before any new entity: the Wave 2 ties whose entity Wave 1 already made
        await lb.backfill_entity_links(s, LINKS_ALL, batch=W1, dry_run=False)
        start = check("the one links file, as is", base, await look(), 0)

        # 1. Track A
        a = rows(P("wave1b", "track_a_promote.jsonl"))
        said = collections.Counter([(await er.promote(s, r["entity_id"], r["public_ref"], batch=W1B))["status"] for r in a])
        assert said == {"would_promote": len(a)}, said
        assert (await look()) == start, "a dry run wrote something"
        said = collections.Counter([(await er.promote(s, r["entity_id"], r["public_ref"], batch=W1B, dry_run=False))["status"] for r in a])
        assert said == {"promoted": len(a)}, said
        now = check("Track A: promote", start, await look(), 0)
        assert now[0] == base[0], "Track A added a name"
        for r in a:
            assert now[1][r["entity_id"]][1] == base[1][r["entity_id"]][1] and now[1][r["entity_id"]][2] == r["public_ref"]
        await lb.backfill_entity_links(s, LINKS_ALL, batch=W1, dry_run=False)
        now = check("Track A: its ties", now, await look(), 0)

        # 2. B1, with the loader as it is
        b1 = await er.seed_from_catalog(s, B1, batch=W1B, dry_run=False)
        assert b1["rows_skipped"] == 0 and b1["names_dropped"] == 0, b1
        now = check("B1: catalog", now, await look(), len(rows(B1)))
        await lb.backfill_entity_links(s, LINKS_ALL, batch=W1, dry_run=False)
        now = check("B1: its ties", now, await look(), 0)

        # 3. B2
        knows = "no_alias" in open(er.__file__).read()
        b2 = await er.seed_from_catalog(s, B2, batch=W1B, dry_run=False)
        if knows:
            assert b2["rows_skipped"] == 0 and b2.get("names_made") == 0, b2
            was = now
            now = check("B2: catalog, no_alias", now, await look(), len(rows(B2)))
            assert now[0] == was[0], "B2 added a name"
            twice = await er.seed_from_catalog(s, B2, batch=W1B, dry_run=False)
            assert twice["entities_made"] == 0 and twice["rows_skipped_by_reason"] == {er.SKIP_LOADED: len(rows(B2))}, twice
            await lb.backfill_entity_links(s, LINKS_ALL, batch=W1, dry_run=False)
            now = check("B2: its ties", now, await look(), 0)
        else:
            out["B2: a loader without no_alias"] = {"rows_read": b2["rows_read"], "refused": b2["rows_skipped"], "made": b2["entities_made"], "why": b2["rows_skipped_by_reason"]}
            print("B2: this loader has no no_alias option:", json.dumps(out["B2: a loader without no_alias"]))
            await lb.backfill_entity_links(s, LINKS_ALL, batch=W1, dry_run=False)
            now = await look()

        # 4. Wave 2, one links file under the Wave 1 batch (the owner's option A)
        w2 = await er.seed_from_catalog(s, P("wave2", "cu13903_catalog_wave2.jsonl.gz"), batch=W2, dry_run=False)
        out["wave_2_catalog"] = {k: w2[k] for k in ("rows_read", "entities_made", "names_made", "rows_skipped_by_reason")}
        print("Wave 2 catalog:", json.dumps(out["wave_2_catalog"]))
        now = check("Wave 2: catalog", now, await look(), w2["entities_made"])
        await lb.backfill_entity_links(s, LINKS_ALL, batch=W1, dry_run=False)
        now = check("Wave 2: its ties", now, await look(), 0)
        idle = await lb.backfill_entity_links(s, LINKS_ALL, batch=W1, dry_run=False)
        assert idle["markets_written"] == 0, "the same links file run again wrote something"
        out["totals"] = {"entities_with_a_public_or_own_ref_from_this_work": sum(1 for _, _, r, _ in now[1].values() if r and not r.startswith("person:")),
                         "markets_with_ties": sum(1 for v in now[2].values() if v), "ties": sum(map(len, now[2].values()))}
        print("after everything:", json.dumps(out["totals"]))
        kept = (await s.execute(sa.text("select count(*) from futures_markets where market_metadata->'discover_llm'->>'topic' = 'kept'"))).scalar_one()
        assert kept == len(markets), "a market's other metadata changed"

        # 5. undo: catalogs first, then the ties
        for b in (W2, W1B):
            await er.remove_catalog_batch(s, batch=b, dry_run=False)
        end = await look()
        assert end[0] == base[0] and end[1] == base[1], "undo did not put the registry back"
        await lb.remove_link_backfill(s, batch=W1, dry_run=False)
        assert (await look())[2] == blank[2], "undo did not clear the ties"
        out["undo"] = "Wave 2 and Wave 1b taken back: every entity, ref and name as before; the links batch taken back: no ties left"
        print("undo:", out["undo"])
    await engine.dispose()
    out["backend_has_no_alias"] = knows
    json.dump(out, open(P("wave1b", "rehearsal.json"), "w"), indent=1)
    print(f"REHEARSAL OK in {time.time() - started:.0f} s")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    asyncio.run(main(sys.argv[1]))
