"""#13903: rehearse wave1b_run.py itself, typed exactly as it will be typed, on a private empty Postgres.

It rebuilds what production held after Wave 1 (wave1b/holders.csv, the Step 0 read, and Wave 1's ties), checks
that this is the production report (6,474 entities, 18,474 markets, 56,240 ties), and then runs the commands:
every dry run, every step out of order, every step, a step cut off half way, every step twice, the undo, and
five ways the registry or the files can differ from the rehearsal, each of which must stop with nothing written.

Usage: PYTHONPATH=<backend> python3 wave1b_run_selftest.py postgresql+asyncpg://postgres@127.0.0.1:PORT/EMPTY_DB
It refuses any database that is not on this machine. It never sees production.
"""
import asyncio
import collections
import csv
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlsplit

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import wave1b_run as run
from app.models.models import Base, Entity, EntityAlias, Sport, Team
from app.services import entity_link_backfill as lb
from app.services import entity_registry as er

HERE = os.path.dirname(os.path.abspath(__file__))
SEEN = "select md5(string_agg(t::text, '|' order by id)) from {} t"


async def build(engine):
    """Production after Wave 1, as far as this work can see it."""
    async with engine.begin() as c:
        if (await c.execute(sa.text("select count(*) from information_schema.tables where table_schema = 'public'"))).scalar_one():
            sys.exit("REFUSED: the database is not empty.")
        await c.run_sync(lambda s: Base.metadata.create_all(s, tables=[m.__table__ for m in (Sport, Team, Entity, EntityAlias)]))
        await c.execute(sa.text("create unique index if not exists uq_entities_kind_external_ref on entities (kind, external_ref) where external_ref is not null"))
        await c.execute(sa.text("create table futures_markets (id integer primary key, market_metadata jsonb)"))
        held, first = list(csv.DictReader(open(os.path.join(HERE, "wave1b", "holders.csv"), newline=""))), {}
        for r in held:
            first.setdefault(int(r["entity_id"]), r)
        await c.execute(sa.insert(Entity.__table__), [
            {"id": i, "kind": r["kind"], "canonical_name": r["canonical_name"], "external_ref": r["external_ref"] or None,
             "sport_key": r["sport_key"] or None, "confidence": 1.0,
             "entity_metadata": {"loaded_by": r["loaded_by"]} if r["loaded_by"] else {}} for i, r in first.items()])
        await c.execute(sa.insert(EntityAlias.__table__), [
            {"entity_id": int(r["entity_id"]), "alias": r["alias_norm"], "alias_norm": r["alias_norm"],
             "alias_type": er.ALIAS_COMMON_NAME, "source": r["loaded_by"] or "before", "confidence": 1.0} for r in held])
        await c.execute(sa.text("select setval(pg_get_serial_sequence('entities', 'id'), (select max(id) + 1000 from entities))"))
        ids = sorted({x["market_id"] for x in run.rows(run.path_of("links"))})
        await c.execute(sa.text("insert into futures_markets select unnest(cast(:ids as int[])), '{\"discover_llm\": {\"topic\": \"kept\"}}'::jsonb"), {"ids": ids})
        await c.execute(sa.text("update futures_markets set market_metadata = null where id % 40 = 0"))  # some markets have no notes at all
    async with async_sessionmaker(engine, expire_on_commit=False)() as s:
        done = await lb.backfill_entity_links(s, run.path_of("links-1"), batch=run.W1, dry_run=False)
    got = {"entities": sum(1 for r in first.values() if r["loaded_by"]), "markets": done["markets_written"], "ties": done["ties_to_write"]}
    assert got == run.WAVE_1, got


def typed(url, *words, folder=HERE):
    """The command as a person types it. Returns its exit code and its output."""
    done = subprocess.run([sys.executable, os.path.join(folder, "wave1b_run.py"), *words], capture_output=True, text=True,
                          env={**os.environ, "DATABASE_URL": url})
    return done.returncode, done.stdout + done.stderr


async def main(url):
    if urlsplit(url).hostname not in {"127.0.0.1", "localhost", "::1"}:
        sys.exit("REFUSED: a rehearsal runs on this machine's own database only.")
    engine, started, ledger = create_async_engine(url), time.time(), []
    await build(engine)

    async def sql(text, **values):
        async with engine.begin() as c:
            got = await c.execute(sa.text(text), values)
            return got.all() if got.returns_rows else None

    async def everything():
        return [(await sql(SEEN.format(t)))[0][0] for t in ("entities", "entity_aliases", "futures_markets")]

    async def step(label, *words, code=0, writes=False, says=(), folder=HERE):
        before = await everything()
        got, out = typed(url, *words, folder=folder)
        changed = await everything() != before
        ok = got == code and changed == writes and all(re.search(s, out) for s in says)
        ledger.append({"command": "wave1b_run.py " + " ".join(words), "case": label, "exit": got, "wrote": changed})
        print(f"{'ok  ' if ok else 'FAIL'} exit {got} {'wrote ' if changed else 'nothing written'} | {label}: {' '.join(words)}")
        if not ok:
            print(out[-3000:])
            raise SystemExit(1)
        return out

    ids = [i for i, in await sql("select id from futures_markets")]
    no_notes_and_no_ties = (await sql("select count(*) from futures_markets where market_metadata is null"))[0][0]
    wave_1_ties = await sql("select id, market_metadata->'cu_entity_links' from futures_markets where market_metadata ? 'cu_entity_links' order by id")
    first = await step("the first command", "plan", says=("72,064 on 20,854", "OK in"))
    print("".join("      " + line + "\n" for line in first.splitlines() if not line.startswith("{")), end="")

    # out of order, and without --write
    for s in ("b1", "b2", "wave-2"):
        await step("too early", "load", s, "--write", code=3, says=("comes after",))
    for s in ("track-a", "links"):
        await step("no --write", "load", s, says=("read-only",))

    # a step cut off half way, then finished
    async with async_sessionmaker(engine, expire_on_commit=False)() as s:
        for r in run.rows(run.path_of("track-a"))[:100]:
            await er.promote(s, r["entity_id"], r["public_ref"], batch=run.W1B, dry_run=False)
    await step("links in the middle of a step", "load", "links", "--write", code=3, says=("middle of a step",))
    await step("the next step in the middle of a step", "load", "b1", "--write", code=3, says=("comes after",))
    await step("the rest of a step that was cut off", "load", "track-a", "--write", writes=True, says=("to do 552, done 100", "652 of 652 done"))
    await step("the same step again", "load", "track-a", "--write", says=("to do 0, done 652",))
    for s, n in (("b1", 21), ("b2", 171), ("wave-2", 168)):
        await step("what the ties would be here", "load", "links", says=("this would leave",))
        await step("the step", "load", s, "--write", writes=True, says=(f"read back: {n} of {n} done",))
        await step("the same step again", "load", s, "--write", says=(f"to do 0, done {n}",))
    await step("the ties", "load", "links", "--write", writes=True, says=("read back: 72,064 ties on 20,854 markets, 0 left",))
    await step("the ties again", "load", "links", "--write", says=("writing 0 markets",))
    await step("the plan when all is done", "plan", says=("Track A 652 of 652", "0 markets to write"))
    others = "select count(*) from futures_markets where (id % 40 = 0) = (coalesce(market_metadata, '{}'::jsonb) - 'cu_entity_links' = '{}'::jsonb) and (id % 40 = 0 or market_metadata->'discover_llm'->>'topic' = 'kept')"
    assert (await sql(others))[0][0] == len(ids), "a market's other notes changed"

    # back to where Wave 1 left things
    await step("the undo, dry", "undo")
    await step("the undo", "undo", "--write", writes=True, says=("read back: 56,240 ties on 18,474 markets",))
    left = "select id, market_metadata->'cu_entity_links' from futures_markets where market_metadata ? 'cu_entity_links' order by id"
    assert (await sql(left)) == wave_1_ties, "the ties are not exactly Wave 1's"
    bare = "select count(*) from futures_markets where id % 40 = 0 and market_metadata is null"
    assert (await sql(bare))[0][0] == no_notes_and_no_ties, "NULL was not put back"
    names = "select a.alias_norm, a.entity_id from entity_aliases a order by 1, 2"
    refs = "select id, kind, canonical_name, external_ref from entities order by id"
    after = (await sql(names), await sql(refs))
    held = [(r["alias_norm"], int(r["entity_id"])) for r in csv.DictReader(open(os.path.join(HERE, "wave1b", "holders.csv"), newline=""))]
    was = {int(r["entity_id"]): (r["kind"], r["canonical_name"], r["external_ref"] or None) for r in csv.DictReader(open(os.path.join(HERE, "wave1b", "holders.csv"), newline=""))}
    assert sorted(map(tuple, after[0])) == sorted(set(held)) and {i: (k, n, r) for i, k, n, r in after[1]} == was, "undo left something behind"

    # the registry is not what it was
    a = run.rows(run.path_of("track-a"))
    one, two = a[0]["entity_id"], a[1]
    await sql("update entities set external_ref = 'wikidata:Q999999999' where id = :i", i=one)
    await step("a Track A row took another public id", "plan", code=3, says=("NOT AS REHEARSED", str(one)))
    await step("a Track A row took another public id", "load", "track-a", "--write", code=3, says=("not as rehearsed", str(one)))
    await sql("update entities set external_ref = null where id = :i", i=one)
    await sql("insert into entities (id, kind, canonical_name, external_ref, confidence, entity_metadata, created_at, updated_at) "
              "values (900001, 'team', 'Someone Else', :r, 1, '{}', now(), now())", r=two["public_ref"])
    await step("another row holds a Track A id", "load", "track-a", "--write", code=3, says=("conflict", "900001"))
    await sql("delete from entities where id = 900001")
    b1 = run.rows(run.path_of("b1"))[0]
    await sql("insert into entities (id, kind, canonical_name, confidence, entity_metadata, created_at, updated_at) values (900002, 'team', :n, 1, '{}', now(), now())", n=b1["name"])
    await sql("insert into entity_aliases (entity_id, alias, alias_norm, alias_type, source, confidence, created_at) values (900002, :n, :m, 'canonical', 'x', 1, now())", n=b1["name"], m=er.normalize_alias(b1["name"]))
    await step("another kind took a B1 name", "plan", code=3, says=("NOT AS REHEARSED", "name_held_by_another_kind"))
    await sql("delete from entities where id = 900002")
    await sql("drop index uq_entities_kind_external_ref")
    await step("the unique index is missing", "plan", code=3, says=("unique index",))
    await sql("create unique index uq_entities_kind_external_ref on entities (kind, external_ref) where external_ref is not null")
    with tempfile.TemporaryDirectory() as t:
        folder = shutil.copytree(HERE, os.path.join(t, "copy"), ignore=lambda d, names: [n for n in names if n.endswith("_wd") or n in ("holdout_300", "__pycache__")])
        with open(os.path.join(folder, "wave1b", "track_a_promote.jsonl"), "a") as f:
            f.write("\n")
        await step("a file that is not the rehearsed one", "plan", code=3, says=("not the file that was rehearsed",), folder=folder)

    # a read-only run cannot write, whatever the code does
    async def writes_anyway(s):
        await s.execute(sa.text("update entities set confidence = 0.5"))
    os.environ["DATABASE_URL"], real = url, run.plan
    run.plan, before = writes_anyway, await everything()
    try:
        await run.run(type("Args", (), {"command": "plan"}))
        raise SystemExit("FAIL: a read-only run wrote")
    except sa.exc.DBAPIError as why:
        assert "read-only transaction" in str(why)
        print("ok   the database itself refuses a write in a read-only run")
    finally:
        run.plan = real
    assert await everything() == before
    await step("and everything still stands", "plan", says=("72,064 on 20,854",))
    await engine.dispose()
    json.dump({"commands": ledger, "ties_at": {str(k): v for k, v in run.TIES_AT.items()}, "first_plan": json.loads([x for x in first.splitlines() if x.startswith("{")][0])},
              open(os.path.join(HERE, "wave1b", "run_selftest.json"), "w"), indent=1)
    print(f"SELFTEST OK: {len(ledger)} commands in {time.time() - started:.0f} s", dict(collections.Counter(x["exit"] for x in ledger)))


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    asyncio.run(main(sys.argv[1]))
