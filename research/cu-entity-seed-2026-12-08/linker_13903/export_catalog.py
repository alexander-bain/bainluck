"""#13903: write the files a production load would read. It loads nothing and stores nothing.

Reads the dry run's outputs (mint_dry_run/full_*.jsonl.gz, made with every look-up and list
answer folded in; no sealed market is in them, and that is checked again here) and writes, to
a folder of its own:

  cu13903_catalog_wave1.jsonl.gz   one row per entity, in the shape seed_from_catalog reads
  cu13903_links_wave1.jsonl.gz     one row per market-and-entity tie, for the offline backfill
  cu13903_catalog_wave2_model_typed.jsonl.gz, cu13903_links_wave2_model_typed.jsonl.gz
                                   what is held back (see below); written apart, never mixed in
  cu13903_export_manifest.json     counts, hashes, the commit and the gates this export waits on

WAVE 1 is the slices an independent lane has graded at the 98% bar:
  * every public item the linker tied to a market (plain rule 295 of 300; narrow fit 96 of 96),
    with the 24 ties made by dropping a ticker or an alias in brackets counted apart: that
    small class is ungraded and is left out unless --include-bracket-ties is given;
  * our own entities whose look-up has run AND that sit in a list typed by code (201 of 204).
Ties in lists THE MODEL typed are wave 2 until the second sheet clears the bar; then
--include-model-typed moves them into wave 1. An entity typed both ways goes in wave 1 with
its code-typed ties only. A name whose look-up is pending is in neither wave.

Usage: python3 -I export_catalog.py OUT_DIR [--include-model-typed] [--include-bracket-ties]
                                            [--plan-with PATH_TO_backend]
--plan-with runs the product's own planner (plan_catalog_load) over the catalog against an
EMPTY registry and reports what it would take: an upper bound, since production already holds
names.
"""
import collections, gzip, hashlib, importlib.util, json, os, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "mint_dry_run")
LOOKUPS = ("practice_519_wd", "roster_5plus_1265_wd", "roster_3to4_1400_wd", "roster_2_2582_wd")
MODEL_TYPED = "the model's one answer for the list"
CATALOG_KINDS = {"team", "person", "event_concept", "competition", "organisation", "place", "creative_work"}
GRADED_PUBLIC = ("linked by rule", "linked by narrow fit")
BRACKETS = "linked by rule, brackets dropped"
OWN_LOOKED_UP = "our own entity, looked up"
OWN_PENDING = "our own entity, look-up pending"


def load(name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    argv, sys.argv = sys.argv, ["x"]
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.argv = argv
    return mod


def rows(p):
    with (gzip.open(p, "rt") if p.endswith(".gz") else open(p)) as f:
        return [json.loads(l) for l in f if l.strip()]


def wave_of(link, include_model_typed, include_bracket_ties):
    """-> 1, 2 or None (not exported) for one market-and-entity tie."""
    how = link["how"]
    if how in GRADED_PUBLIC:
        return 1
    if how == BRACKETS:
        return 1 if include_bracket_ties else None
    if how == OWN_LOOKED_UP:
        if link.get("typed_by") == MODEL_TYPED:
            return 1 if include_model_typed else 2
        return 1
    return None             # a look-up pending: not graded as loadable, in neither wave


def build(links, entities, info, include_model_typed=False, include_bracket_ties=False):
    """-> {1: (catalog rows, link rows), 2: (...)}, counts. Pure: no file is read or written."""
    own = {e["key"]: e for e in entities}
    waves = {1: ({}, []), 2: ({}, [])}
    counts = collections.Counter()
    for l in sorted(links, key=lambda r: (str(r["market_id"]), r["entity"])):
        w = wave_of(l, include_model_typed, include_bracket_ties)
        if w is None:
            counts[f"not exported: {l['how']}"] += 1
            continue
        ref = l["entity"]
        if ref.startswith("wikidata:"):
            item = info.get(ref.split(":", 1)[1]) or {}
            kind, name = item.get("kind") or l["kind"], item.get("label") or l["name"]
            base = {"kind": kind, "name": name, "ref": ref, "names": [name], "catalog_source": "a public item the linker tied"}
        else:
            e = own[ref]
            kind, name = e["kind"], e["name"]
            base = {"kind": kind, "name": name, "ref": ref, "provisional": True, "names": [name], "scope": e["scope"],
                    "catalog_source": "our own entity, its look-up run"}
        if kind not in CATALOG_KINDS or len(ref) > 200:
            counts[f"not exported: kind {kind} or a ref too long"] += 1
            continue
        catalog, out_links = waves[w]
        row = catalog.setdefault(ref, dict(base, first_markets=[], typed_by=set()))
        if l["name"] not in row["names"]:
            row["names"].append(l["name"])
        if len(row["first_markets"]) < 10:
            row["first_markets"].append(int(l["market_id"]))
        if l.get("typed_by"):
            row["typed_by"].add(l["typed_by"])
        out_links.append({"market_id": int(l["market_id"]), "ref": ref, "kind": kind, "name": l["name"],
                          "role": l["role"], "how": l["how"]})
        counts[f"wave {w}: {l['how']}"] += 1
    out = {}
    for w, (catalog, out_links) in waves.items():
        cat_rows = []
        for ref in sorted(catalog):
            row = catalog[ref]
            typed = sorted(row.pop("typed_by"))
            if typed:
                row["typed_by"] = "; ".join(typed)
            cat_rows.append(row)
        out[w] = (cat_rows, out_links)
    return out, counts


def write_gz(path, rows_):
    # no time and no file name in the header, sorted input: the same export twice is the same
    # bytes whatever the file is called, so its hash can be pinned
    with open(path, "wb") as raw, gzip.GzipFile(filename="", fileobj=raw, mode="wb", mtime=0) as f:
        for r in rows_:
            f.write((json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n").encode())
    return hashlib.sha256(open(path, "rb").read()).hexdigest()


def plan_with(backend, catalog_rows, link_rows):
    """The product's own planner over the catalog, against an empty registry."""
    sys.path.insert(0, os.path.abspath(backend))
    from app.services import entity_registry as er
    plan = er.plan_catalog_load(catalog_rows, holders={}, loaded_refs=set())
    made = {e.ref for e in plan.create}
    lost = [l for l in link_rows if l["ref"] not in made]
    s = plan.summary()
    return {"against": "an empty registry (an upper bound: production already holds names)",
            "rows_read": s["rows_read"], "entities_to_make": s["entities_to_make"], "names_to_make": s["names_to_make"],
            "rows_skipped_by_reason": s["rows_skipped_by_reason"], "names_dropped_by_reason": s["names_dropped_by_reason"],
            "links_whose_entity_would_be_made": len(link_rows) - len(lost),
            "links_whose_entity_would_not_be_made": len(lost),
            "markets_with_a_link_whose_entity_would_be_made": len({l["market_id"] for l in link_rows if l["ref"] in made})}


def main(argv):
    if len(argv) < 2 or argv[1].startswith("--"):
        sys.exit(__doc__)
    out_dir = os.path.abspath(argv[1])
    include_model_typed = "--include-model-typed" in argv
    include_bracket_ties = "--include-bracket-ties" in argv
    lk = load("link"); reader = load("read_all_options")
    sealed = reader.ids_to_leave_out()
    links = rows(os.path.join(OUT, "full_market_entities.jsonl.gz"))
    if any(int(r["market_id"]) in sealed for r in links):
        sys.exit("REFUSED: a tie sits on a sealed market.")
    del sealed
    entities = rows(os.path.join(OUT, "full_entities.jsonl.gz"))
    lk.ADDED[:] = [os.path.join(HERE, d, "entities_seed.jsonl.gz") for d in LOOKUPS]
    _, info, _, _, _ = lk.load_catalog()
    waves, counts = build(links, entities, info, include_model_typed, include_bracket_ties)
    os.makedirs(out_dir, exist_ok=True)
    manifest = {
        "made_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "made_from_commit": subprocess.run(["git", "-C", HERE, "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip() or None,
        "flags": {"include_model_typed": include_model_typed, "include_bracket_ties": include_bracket_ties},
        "waits_on": ["the second model-typed sheet (only for --include-model-typed)", "the sealed 300, measured by a lane that is not the author",
                     "the unique index migration", "the owner's line for every production step"],
        "counts": dict(sorted(counts.items())), "files": {},
    }
    names = {1: ("cu13903_catalog_wave1.jsonl.gz", "cu13903_links_wave1.jsonl.gz"),
             2: ("cu13903_catalog_wave2_model_typed.jsonl.gz", "cu13903_links_wave2_model_typed.jsonl.gz")}
    for w, (cat_name, link_name) in names.items():
        cat_rows, link_rows = waves[w]
        manifest["files"][cat_name] = {
            "sha256": write_gz(os.path.join(out_dir, cat_name), cat_rows), "entities": len(cat_rows),
            "by_kind": dict(collections.Counter(r["kind"] for r in cat_rows).most_common()),
            "public_items": sum(1 for r in cat_rows if not r.get("provisional")),
            "our_own": sum(1 for r in cat_rows if r.get("provisional")),
            "names": sum(len(r["names"]) for r in cat_rows)}
        manifest["files"][link_name] = {
            "sha256": write_gz(os.path.join(out_dir, link_name), link_rows), "links": len(link_rows),
            "markets": len({l["market_id"] for l in link_rows}), "entities": len({l["ref"] for l in link_rows}),
            "by_how": dict(collections.Counter(l["how"] for l in link_rows).most_common())}
    if "--plan-with" in argv:
        manifest["what_the_loader_would_take_of_wave_1"] = plan_with(argv[argv.index("--plan-with") + 1], *waves[1])
    json.dump(manifest, open(os.path.join(out_dir, "cu13903_export_manifest.json"), "w"), indent=1, ensure_ascii=False)
    print(json.dumps({k: v for k, v in manifest.items() if k != "made_at_utc"}, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main(sys.argv)
