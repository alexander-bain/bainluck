"""#13903: the one command that loads Wave 1b and Wave 2. It only reads, unless told to write.

    export PYTHONPATH=<a checkout of master at or after beecf28260>/backend
    export DATABASE_URL=<from the place that already holds it; never typed into a file or a comment>

    python3 wave1b_run.py plan                    every step's dry run on the real registry, and where the ties end
    python3 wave1b_run.py load track-a --write    then b1, b2, wave-2 and links: in that order, one at a time
    python3 wave1b_run.py undo --write            everything after Wave 1 taken back, Wave 1's own ties kept

`plan`, and `load` or `undo` without --write, open the database READ-ONLY: the server itself refuses
a write. Every real step is the owner's line. DATABASE_URL is read, never printed.

A `load` step runs its own dry run first and stops (exit 3, nothing written) unless it finds exactly
what was rehearsed: these files by SHA-256, the graded sheet passed, the unique index in place, the
steps before it done, and the same number of rows to make, to skip and why. After it has written, it
reads the result back. A step that was cut off can simply be run again: rows already done count as
done. All the work is the product's own code (entity_registry, entity_link_backfill); this file only
calls it in order and compares.
"""
import argparse
import asyncio
import collections
import gzip
import hashlib
import json
import os
import sys
import time

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.services import entity_link_backfill as lb
from app.services import entity_registry as er
from app.services.database import build_connect_args

HERE = os.path.dirname(os.path.abspath(__file__))
W1, W1B, W2 = "wave1-20261225", "wave1b-20261225", "wave2-20261225"
STEPS = ("track-a", "b1", "b2", "wave-2", "links")
FILES = {
    "track-a": ("wave1b/track_a_promote.jsonl", "29ce493a5d6f51ec1d971537d731ecafb96062bdeb26c0367932e91732bbccda"),
    "b1": ("wave1b/cu13903_catalog_wave1b_b1.jsonl.gz", "78f6ac80eaced1b509c3f88c00288b60fd563f9cacd53845e283b8da874b51da"),
    "b2": ("wave1b/cu13903_catalog_wave1b_b2_no_alias.jsonl.gz", "af5732d9e41a923fc7179d2d06f5058ceba88606102864cf6bbd74998c0571aa"),
    "wave-2": ("wave2/cu13903_catalog_wave2.jsonl.gz", "bf147ee6b6e8237020daa4927556a84d3e69667fc9a3ba71343bc26e1d2a763b"),
    "links": ("wave2/cu13903_links_wave1_plus_wave2.jsonl.gz", "be2856c60810f29278915804fe507171864352669519c8d8f4c9eed95cb65d06"),
    "links-1": ("export/cu13903_links_wave1.jsonl.gz", "756daf41809146680b51de42e7731373db8cabf2769965253354a3d677c59d0c"),
}
# What the rehearsal found (wave1b_run_selftest.py repeats it).
MAKES = {"track-a": 652, "b1": 21, "b2": 171, "wave-2": 168}
NAMES = {"b1": 21, "b2": 0, "wave-2": 171}
SKIPS = {
    "b1": {},
    "b2": {},
    "wave-2": {er.SKIP_OTHER_KIND: 3, er.SKIP_SAME_KIND: 43, er.SKIP_IN_FILE: 38},
}
WAVE_1 = {"entities": 6474, "markets": 18474, "ties": 56240}
# rows done so far (Track A, Wave 1b's catalogs, Wave 2's catalog) -> what the one links file gives then
TIES_AT = {
    (0, 0, 0): {"markets": 18481, "ties": 56287},
    (652, 0, 0): {"markets": 19481, "ties": 62918},
    (652, 21, 0): {"markets": 19580, "ties": 63241},
    (652, 192, 0): {"markets": 20806, "ties": 71648},
    (652, 192, 168): {"markets": 20854, "ties": 72064},
}
BEFORE = {"track-a": (0, 0, 0), "b1": (652, 0, 0), "b2": (652, 21, 0), "wave-2": (652, 192, 0), "links": (652, 192, 168)}


class Stop(Exception):
    """Something is not as rehearsed. Nothing has been written by this step."""


def path_of(step):
    return os.path.join(HERE, FILES[step][0])


def rows(path):
    with (gzip.open(path, "rt") if path.endswith(".gz") else open(path)) as f:
        return [json.loads(line) for line in f if line.strip()]


def preflight():
    """The code and the files, before the database is opened."""
    if not hasattr(er, "SKIP_NO_ALIAS"):
        raise Stop("this checkout has no no_alias option (#16729): use master at or after beecf28260")
    for name, digest in FILES.values():
        if hashlib.sha256(open(os.path.join(HERE, name), "rb").read()).hexdigest() != digest:
            raise Stop(f"{name} is not the file that was rehearsed")
    score = json.load(open(os.path.join(HERE, "wave1b", "grade_sheet_track_a_promote_score.json")))
    if not (score["passes"] is True and score["rows"] == 300 and score["yes"] >= score["needed"]):
        raise Stop("Track A has not passed its independent grade")


async def position(s):
    """Where the load stands: rows done per part, and the Wave 1 entities it builds on."""
    loaded = dict((await s.execute(sa.text(
        "select entity_metadata->>'loaded_by', count(*) from entities where entity_metadata ? 'loaded_by' group by 1"))).all())
    promoted = dict((await s.execute(sa.text(
        "select entity_metadata->>'promoted_by', count(*) from entities where entity_metadata ? 'promoted_by' group by 1"))).all())
    index = (await s.execute(sa.text(
        "select count(*) from pg_indexes where indexname = 'uq_entities_kind_external_ref' and indexdef ilike 'create unique index%'"))).scalar_one()
    if not index:
        raise Stop("the unique index uq_entities_kind_external_ref is missing")
    if loaded.get(er.catalog_tag(W1), 0) != WAVE_1["entities"]:
        raise Stop(f"Wave 1 has {loaded.get(er.catalog_tag(W1), 0)} entities here, not {WAVE_1['entities']}")
    return promoted.get(er.catalog_tag(W1B), 0), loaded.get(er.catalog_tag(W1B), 0), loaded.get(er.catalog_tag(W2), 0)


async def dry(s, step):
    """One step's dry run, compared with the rehearsal. Returns what it would do and the refs it would add."""
    path = path_of(step)
    if step == "track-a":
        said, odd, refs = collections.Counter(), [], {}
        for r in rows(path):
            answer = await er.promote(s, r["entity_id"], r["public_ref"], batch=W1B)
            said[answer["status"]] += 1
            if answer["status"] in ("would_promote", "already_promoted"):
                refs[(r["kind"], r["public_ref"])] = r["entity_id"]
            else:
                odd.append({k: answer.get(k) for k in ("entity_id", "status", "why", "held_by")})
        report = {"to_do": said["would_promote"], "done": said["already_promoted"], "names": 0, "odd": odd}
    else:
        catalog = er.read_catalog(path)
        good = [r for r in catalog if er._row_problem(r) is None]
        holders, loaded = await er._registry_snapshot(
            s, {er.normalize_alias(n) for r in good for n in er._clean_names(r)}, {r["ref"] for r in good})
        plan = er.plan_catalog_load(catalog, holders=holders, loaded_refs=loaded, unnamed=await er._unnamed_entities(s))
        told = await er.seed_from_catalog(s, path, batch=W2 if step == "wave-2" else W1B)
        if told["entities_to_make"] != len(plan.create):
            raise Stop(f"{step}: the task and its planner disagree")
        skips = dict(told["rows_skipped_by_reason"])
        report = {"to_do": told["entities_to_make"], "done": skips.pop(er.SKIP_LOADED, 0), "names": told["names_to_make"],
                  "skipped": skips, "names_dropped": told["names_dropped"]}
        refs = {(e.kind, e.ref): -1 - i for i, e in enumerate(plan.create)}
        report["odd"] = [x for x in plan.skipped if x["why"] != er.SKIP_LOADED] if skips != SKIPS[step] else []
        if report["done"] == 0 and report["names"] != NAMES[step]:
            report["odd"].append({"names_to_make": report["names"], "rehearsed": NAMES[step]})
    report["as_rehearsed"] = report["to_do"] + report["done"] == MAKES[step] and not report["odd"]
    return report, refs


async def ties(s, extra=None, step="links"):
    """The ties in place now, and what the links file would leave with these refs in the registry."""
    links = rows(path_of(step))
    have, kinds, states = await lb._snapshot(s, {x["ref"] for x in links}, {x["market_id"] for x in links})
    tag = er.catalog_tag(W1)
    held = [v.links for v in states.values() if isinstance(v.links, dict)]
    now = {"markets": len(held), "ties": sum(len(v["title"]) + len(v["options"]) for v in held)}
    if any(v["batch"] != tag for v in held):
        raise Stop("a market carries ties of another batch")
    have = {**(extra or {}), **have}
    for kind, ref in have:
        kinds.setdefault(ref, set()).add(kind)
    fresh = {i: lb.MarketState(shape=v.shape) for i, v in states.items()}
    whole = lb.plan_link_backfill(links, entity_ids=have, kinds_by_ref=kinds, markets=fresh, tag=tag).summary()
    todo = lb.plan_link_backfill(links, entity_ids=have, kinds_by_ref=kinds, markets=states, tag=tag).summary()
    left = {k: v for k, v in whole["links_skipped_by_reason"].items() if k != lb.SKIP_NO_ENTITY}
    return now, {"markets": whole["markets_to_write"], "ties": whole["ties_to_write"]}, todo["markets_to_write"], {**left, **whole["markets_skipped_by_reason"]}


async def plan(s):
    at, extra, out, fine = await position(s), {}, {}, True
    print(f"done so far: Track A {at[0]} of 652, Wave 1b catalogs {at[1]} of 192, Wave 2 catalog {at[2]} of 168")
    for step in STEPS[:-1]:
        report, refs = await dry(s, step)
        extra.update(refs)
        out[step] = report
        fine &= report["as_rehearsed"]
        print(f"{step:8s} to do {report['to_do']:4d} | done {report['done']:4d} | names to add {report['names']:4d} | "
              f"{'as rehearsed' if report['as_rehearsed'] else 'NOT AS REHEARSED: ' + json.dumps(report['odd'][:20])}")
    now, end, todo, odd = await ties(s, extra)
    good = end == TIES_AT[(652, 192, 168)] and not odd
    fine &= good
    out["links"] = {"now": now, "after_every_step": end, "markets_to_write": todo, "odd": odd, "as_rehearsed": good}
    print(f"links    now {now['ties']:,} ties on {now['markets']:,} markets | after every step {end['ties']:,} on {end['markets']:,} | "
          f"{todo:,} markets to write | {'as rehearsed' if good else 'NOT AS REHEARSED ' + json.dumps(odd)}")
    print(json.dumps(out))
    if not fine:
        raise Stop("the registry has moved since the rehearsal: post this output and load nothing")


async def load(s, step, write):
    at = await position(s)
    if step == "links":
        if at not in TIES_AT:
            raise Stop(f"rows done {at} is the middle of a step: finish that step first")
        now, end, todo, odd = await ties(s)
        print(f"now {now['ties']:,} ties on {now['markets']:,} markets; this would leave {end['ties']:,} on {end['markets']:,}, writing {todo:,} markets")
        if end != TIES_AT[at] or odd:
            raise Stop(f"rehearsed {TIES_AT[at]} at this point {odd or ''}")
        if not write:
            return
        done = await lb.backfill_entity_links(s, path_of(step), batch=W1, dry_run=False)
        print(json.dumps({k: done[k] for k in ("markets_to_write", "markets_written", "markets_changed_since_the_plan")}))
        now, end, todo, _ = await ties(s)
        print(f"read back: {now['ties']:,} ties on {now['markets']:,} markets, {todo} left to write")
        if now != TIES_AT[at] or todo:
            raise Stop("written, but the read-back differs: run this step again, then post both outputs")
        return
    order = {"track-a": at[0], "b1": at[1], "b2": at[1], "wave-2": at[2]}
    want = BEFORE[step]
    reached = {"track-a": at[1:] == (0, 0), "b1": at[0] == 652 and at[2] == 0 and at[1] <= 21,
               "b2": at[0] == 652 and at[2] == 0 and 21 <= at[1] <= 192, "wave-2": at[0] == 652 and at[1] == 192}[step]
    if not reached:
        raise Stop(f"rows done {at}; {step} comes after {want}")
    report, _ = await dry(s, step)
    print(f"{step}: to do {report['to_do']}, done {report['done']}, names to add {report['names']}")
    if not report["as_rehearsed"]:
        raise Stop("not as rehearsed: " + json.dumps(report["odd"][:20]))
    if not write or not report["to_do"]:
        return
    if step == "track-a":
        said = collections.Counter()
        for r in rows(path_of(step)):
            said[(await er.promote(s, r["entity_id"], r["public_ref"], batch=W1B, dry_run=False))["status"]] += 1
        print(json.dumps(said))
    else:
        done = await er.seed_from_catalog(s, path_of(step), batch=W2 if step == "wave-2" else W1B, dry_run=False)
        print(json.dumps({k: done[k] for k in ("entities_made", "names_made", "rows_skipped_by_reason")}))
    report, _ = await dry(s, step)
    print(f"read back: {report['done']} of {MAKES[step]} done, rows by part {await position(s)} (before: {order[step]})")
    if report["to_do"] or not report["as_rehearsed"]:
        raise Stop("written, but the read-back differs: post this output before going on")


async def untie(s, write):
    """Drop this batch's ties, 200 markets at a time by id, and put NULL back where the ties made the notes.

    The same change as entity_link_backfill.remove_link_backfill, which is one update over the whole markets
    table: on a table this size that would hold its row locks for minutes.
    """
    notes, key = lb._MARKETS.c.market_metadata, sa.literal_column(f"'{lb.LINKS_KEY}'")
    mine = notes.op("->")(key).op("->>")(sa.literal_column("'batch'")) == er.catalog_tag(W1)
    made = notes.op("->")(key).op("->>")(sa.literal_column("'made_the_object'")) == "true"
    rest, n = notes.op("-")(key), 0
    for chunk in lb._chunks(sorted({x["market_id"] for x in rows(path_of("links"))}), 200):
        here = (lb._MARKETS.c.id.in_(chunk), mine)
        if write:
            n += (await s.execute(sa.update(lb._MARKETS).where(*here).values(
                market_metadata=sa.case((made & (rest == sa.literal_column("'{}'::jsonb")), None), else_=rest)))).rowcount
            await s.commit()
        else:
            n += (await s.execute(sa.select(sa.func.count()).select_from(lb._MARKETS).where(*here))).scalar_one()
    return {"batch": er.catalog_tag(W1), "dry_run": not write, "markets_that_lose_their_ties": n}


async def undo(s, write):
    """Back to where Wave 1 left things: the ties first, then both catalogs, then Wave 1's own ties again.

    Wave 1's file on its own is not enough. A market that only this load tied is not in it, so nothing would
    take its ties away. Between the first line and the last no market has ties: nothing reads them on master.
    """
    told = [await untie(s, write)]
    for batch in (W2, W1B):
        told.append(await er.remove_catalog_batch(s, batch=batch, dry_run=not write))
    for each in told:
        print(json.dumps(each))
    if not write:
        return
    done = await lb.backfill_entity_links(s, path_of("links-1"), batch=W1, dry_run=False)
    now, _, _, _ = await ties(s)
    print(f"{done['markets_written']:,} markets written; read back: {now['ties']:,} ties on {now['markets']:,} markets, rows by part {await position(s)}")
    if now != {k: WAVE_1[k] for k in now}:
        raise Stop(f"expected Wave 1's own {WAVE_1['ties']:,} ties")


async def run(args):
    url = os.environ.get("DATABASE_URL") or sys.exit("DATABASE_URL is not set")
    for plain in ("postgres://", "postgresql://"):
        if url.startswith(plain):
            url = url.replace(plain, "postgresql+asyncpg://", 1)
    write = getattr(args, "write", False)
    connect = build_connect_args(url, statement_timeout_ms=60_000, lock_timeout_ms=5_000)
    if not write:
        connect["server_settings"] = {**connect.get("server_settings", {}), "default_transaction_read_only": "on"}
    engine, started = create_async_engine(url, connect_args=connect), time.time()
    try:
        async with async_sessionmaker(engine, expire_on_commit=False)() as s:
            state = (await s.execute(sa.text("show transaction_read_only"))).scalar_one()
            if (state == "on") == write:
                raise Stop(f"the session's read-only setting is {state}")
            print(f"{args.command} {getattr(args, 'step', '') or ''} | {'WRITING' if write else 'read-only'}")
            await (plan(s) if args.command == "plan" else load(s, args.step, write) if args.command == "load" else undo(s, write))
    finally:
        await engine.dispose()
    print(f"OK in {time.time() - started:.0f} s")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("plan")
    one = sub.add_parser("load")
    one.add_argument("step", choices=STEPS)
    back = sub.add_parser("undo")
    for p in (one, back):
        p.add_argument("--write", action="store_true")
    args = parser.parse_args(argv)
    try:
        preflight()
        asyncio.run(run(args))
    except Stop as why:
        print(f"STOP: {why}")
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
