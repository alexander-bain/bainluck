"""#13903, after Wave 1: plan Wave 1b (the ties the collision guard held back) and dry-run Wave 2.

Research only. It writes nothing to any database. It uses the product's own planners
(plan_catalog_load, plan_link_backfill), imported from a checkout of the backend, so every
count here is what the product code itself would decide.

  query OUT.sql --backend PATH
      Write ONE read-only SELECT. Run against production by a lane that has a read-only
      connection, on the owner's line, it returns every registry row that holds a name found in
      the Wave 1 or Wave 2 catalog files (about 9,400 names). Nothing else is read.
          psql "$READ_ONLY_URL" --csv -q -f OUT.sql -o wave1b/holders.csv
  offline --backend PATH
      Everything that can be counted without that read: the 163 rows the Wave 1 file blocks
      on its own, and Wave 2 planned against a registry that holds what Wave 1's file loads.
  wave2 --backend PATH
      Write the Wave 2 package under wave2/: the catalog file (rows the Wave 1 catalog already
      carries are left out), the links file, the one-file form with Wave 1's links, and a
      manifest with hashes and the offline dry run.
  plan HOLDERS.csv --backend PATH
      With the read in hand: sort every Wave 1 row the guard skipped into what can be done
      with it, count its ties, and write the candidate files under wave1b/.

Usage: python3 wave1b_plan.py query OUT.sql --backend PATH | wave2 --backend PATH | offline --backend PATH | plan HOLDERS.csv --backend PATH
"""
import collections, csv, gzip, importlib.util, json, os, random, re, sys

HERE = os.path.dirname(os.path.abspath(__file__))
EXPORT = os.path.join(HERE, "export")
OUT = os.path.join(HERE, "wave1b")
W1_CATALOG, W1_LINKS = "cu13903_catalog_wave1.jsonl.gz", "cu13903_links_wave1.jsonl.gz"
W2_CATALOG, W2_LINKS = "cu13903_catalog_wave2_model_typed.jsonl.gz", "cu13903_links_wave2_model_typed.jsonl.gz"
W1_BATCH, W2_BATCH = "wave1-20261225", "wave2-20261225"
LOOKUPS = ("practice_519_wd", "roster_5plus_1265_wd", "roster_3to4_1400_wd", "roster_2_2582_wd")
COLUMNS = ("alias_norm", "entity_id", "kind", "canonical_name", "external_ref", "sport_key", "source_team_id",
           "loaded_by", "promoted_by", "former_refs", "location")
SEED = 13903401
# a registry sport family -> words a public item's own description uses for that sport
SPORT_WORDS = {
    "basketball": ("basketball",), "americanfootball": ("american football", "football player", "gridiron", "nfl"),
    "soccer": ("association football", "football club", "soccer", "footballer"), "icehockey": ("ice hockey", "hockey"),
    "baseball": ("baseball",), "tennis": ("tennis",), "golf": ("golf",), "mma": ("mixed martial", "ufc"),
    "boxing": ("boxer", "boxing"), "cricket": ("cricket",), "rugby": ("rugby",), "motorsport": ("racing", "formula"),
}


def sha(path):
    import hashlib
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def git_head():
    import subprocess
    try:
        return subprocess.run(["git", "-C", HERE, "rev-parse", "HEAD"], capture_output=True, text=True, timeout=20).stdout.strip() or None
    except Exception:
        return None


def rows(name):
    with gzip.open(os.path.join(EXPORT, name), "rt") as f:
        return [json.loads(l) for l in f if l.strip()]


def product(backend):
    sys.path.insert(0, os.path.abspath(backend))
    from app.services import entity_link_backfill as lb
    from app.services import entity_registry as er
    return er, lb


def load(name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    argv, sys.argv = sys.argv, ["x"]
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.argv = argv
    return mod


def all_names(er):
    """Every name in both catalog files, normalised by the product's own function (never a copy of it)."""
    out = set()
    for f in (W1_CATALOG, W2_CATALOG):
        for r in rows(f):
            for n in [r.get("name"), *(r.get("names") or [])]:
                if isinstance(n, str) and er.normalize_alias(n):
                    out.add(er.normalize_alias(n))
    return sorted(out)


def cmd_query(path, backend):
    er, _ = product(backend)
    names = all_names(er)
    assert all(re.fullmatch(r"[a-z0-9 ]+", n) for n in names)     # nothing that needs quoting
    values = ",\n".join(f"('{n}')" for n in names)
    sql = (
        "-- #13903 Wave 1b: who already holds these names. ONE read-only SELECT; it changes nothing.\n"
        f"-- {len(names)} names from the Wave 1 and Wave 2 catalog files.\n"
        "WITH wanted(norm) AS (VALUES\n" + values + "\n)\n"
        "SELECT a.alias_norm, e.id AS entity_id, e.kind, e.canonical_name, e.external_ref, e.sport_key,\n"
        "       e.source_team_id, e.entity_metadata->>'loaded_by' AS loaded_by,\n"
        "       e.entity_metadata->>'promoted_by' AS promoted_by, e.entity_metadata->'former_refs' AS former_refs,\n"
        "       e.entity_metadata->>'location' AS location\n"
        "FROM wanted w JOIN entity_aliases a ON a.alias_norm = w.norm JOIN entities e ON e.id = a.entity_id\n"
        "GROUP BY 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11 ORDER BY 1, 2;\n"
    )
    open(path, "w").write(sql)
    print(f"wrote {path}: one SELECT over {len(names)} names ({len(sql):,} characters)")


def read_holders(path, er):
    """HOLDERS.csv -> (holders by name, loaded (kind, ref) pairs, details by entity id)."""
    holders, loaded, detail = {}, set(), {}
    with open(path, newline="") as f:
        for r in csv.DictReader(f):
            eid = int(r["entity_id"])
            ref = r["external_ref"] or None
            holders.setdefault(r["alias_norm"], []).append(er.Holder(eid, r["kind"], ref))
            detail[eid] = r
            if ref:
                loaded.add((r["kind"], ref))
            for old in json.loads(r["former_refs"] or "null") or []:
                if isinstance(old, str):
                    loaded.add((r["kind"], old))
    return holders, loaded, detail


def in_file_split(er, catalog, ties):
    """The rows a file blocks on its own (two of its rows share a name), sorted by what shares it."""
    plan = er.plan_catalog_load(catalog, holders={}, loaded_refs=set())
    by_ref = {r["ref"]: r for r in catalog}
    mains = collections.defaultdict(set)
    for r in catalog:
        mains[er.normalize_alias(r["name"])].add(r["ref"])
    out = collections.Counter()
    for s in plan.skipped:
        others = [x for x in s["refs"] if x != s["ref"]]
        same_kind = all(by_ref[x]["kind"] == s["kind"] for x in others)
        main_too = any(x in mains[er.normalize_alias(s["name"])] for x in others)
        own = s["ref"].startswith("bl:") or any(x.startswith("bl:") for x in others)
        if not main_too:
            k = "a place or thing whose name is only another row's SECOND name"
        elif same_kind and own:
            k = "teams of one school under one short name (men's, women's, another sport)"
        elif same_kind:
            k = "two public items with the same name and kind"
        else:
            k = "the same main name under two kinds"
        out[k, "rows"] += 1
        out[k, "ties"] += ties[s["ref"]]
    return plan, out


def offline(er, lb, c1, l1, c2, l2):
    ties1 = collections.Counter(l["ref"] for l in l1)
    out = {"wave_1_file": {"rows": len(c1), "ties": len(l1), "markets": len({l["market_id"] for l in l1})}}
    plan, split = in_file_split(er, c1, ties1)
    blocked = {s["ref"] for s in plan.skipped}
    out["wave_1_rows_the_file_blocks_on_its_own"] = {
        "rows": len(blocked), "ties": sum(ties1[r] for r in blocked),
        "by_what_shares_the_name": {k: {"rows": split[k, "rows"], "ties": split[k, "ties"]} for k in sorted({k for k, _ in split})}}
    # a registry that holds what the Wave 1 FILE loads (production skipped 1,207 more rows; not knowable offline)
    ids, holders = {}, {}
    for i, e in enumerate(plan.create):
        ids[(e.kind, e.ref)] = 1000 + i
        for n in e.names:
            holders.setdefault(er.normalize_alias(n), []).append(er.Holder(1000 + i, e.kind, e.ref))
    p2 = er.plan_catalog_load(c2, holders=holders, loaded_refs=set(ids))
    out["wave_2_catalog_planned_offline"] = {**p2.summary(), "to_make_by_kind": dict(collections.Counter(e.kind for e in p2.create))}
    out["wave_2_catalog_against_an_empty_registry"] = er.plan_catalog_load(c2, holders={}, loaded_refs=set()).summary()
    ids2 = dict(ids)
    for i, e in enumerate(p2.create):
        ids2[(e.kind, e.ref)] = 900000 + i

    def kinds(d):
        k = collections.defaultdict(set)
        for kind, ref in d:
            k[ref].add(kind)
        return k

    state = {int(l["market_id"]): lb.MarketState(shape="object", links=None) for l in l1 + l2}
    w1 = lb.plan_link_backfill(l1, entity_ids=ids, kinds_by_ref=kinds(ids), markets=state, tag=er.catalog_tag(W1_BATCH))
    for m, v in w1.write.items():
        state[m] = lb.MarketState(shape="object", links=v)

    def said(p):
        new = 0
        for m, v in p.write.items():
            old = state[m].links or {"title": [], "options": []}
            assert set(old["title"]) <= set(v["title"]) and set(old["options"]) <= set(v["options"])   # no market loses a tie
            new += len(set(v["title"]) - set(old["title"])) + len(set(v["options"]) - set(old["options"]))
        return {"rows_read": p.rows_read, "markets_to_write": len(p.write), "new_ties": new,
                "links_skipped": dict(collections.Counter(x["why"] for x in p.skipped_links)),
                "markets_skipped": dict(collections.Counter(x["why"] for x in p.skipped_markets)),
                "ties_on_markets_refused_as_another_batchs": sum(x["ties"] for x in p.skipped_markets if x["why"] == lb.SKIP_OTHER_BATCH)}

    out["wave_2_links_under_their_own_tag"] = said(lb.plan_link_backfill(
        l2, entity_ids=ids2, kinds_by_ref=kinds(ids2), markets=state, tag=er.catalog_tag(W2_BATCH)))
    out["wave_2_links_as_one_file_with_wave_1_under_the_wave_1_tag"] = said(lb.plan_link_backfill(
        l1 + l2, entity_ids=ids2, kinds_by_ref=kinds(ids2), markets=state, tag=er.catalog_tag(W1_BATCH)))
    out["wave_2_file"] = {"rows": len(c2), "by_kind": dict(collections.Counter(r["kind"] for r in c2)), "ties": len(l2),
                          "markets": len({l["market_id"] for l in l2}),
                          "refs_also_in_the_wave_1_catalog": len({r["ref"] for r in c2} & {r["ref"] for r in c1}),
                          "markets_also_in_the_wave_1_links_file": len({l["market_id"] for l in l2} & {l["market_id"] for l in l1})}
    return out


def cmd_offline(backend):
    er, lb = product(backend)
    print(json.dumps(offline(er, lb, rows(W1_CATALOG), rows(W1_LINKS), rows(W2_CATALOG), rows(W2_LINKS)), indent=1))


def cmd_wave2(backend):
    """The Wave 2 files and their manifest. A row the Wave 1 catalog already carries is left out of the
    Wave 2 catalog: production either loaded it (its Wave 2 ties find it by ref) or held it back for a
    shared name, and a second file must not load what the first one deliberately held."""
    er, lb = product(backend)
    ex = load("export_catalog")
    c1, l1, c2, l2 = rows(W1_CATALOG), rows(W1_LINKS), rows(W2_CATALOG), rows(W2_LINKS)
    in_wave_1 = {r["ref"] for r in c1}
    catalog = [r for r in c2 if r["ref"] not in in_wave_1]
    out_dir = os.path.join(HERE, "wave2")
    os.makedirs(out_dir, exist_ok=True)
    files = {"cu13903_catalog_wave2.jsonl.gz": catalog, "cu13903_links_wave2.jsonl.gz": l2,
             "cu13903_links_wave1_plus_wave2.jsonl.gz": l1 + l2}
    manifest = {"batch_for_the_catalog": er.catalog_tag(W2_BATCH), "made_from_commit": git_head(),
                "built_on": {W1_CATALOG: sha(os.path.join(EXPORT, W1_CATALOG)), W1_LINKS: sha(os.path.join(EXPORT, W1_LINKS))},
                "files": {}}
    for name, data in files.items():
        ex.write_gz(os.path.join(out_dir, name), data)
        manifest["files"][name] = {"sha256": sha(os.path.join(out_dir, name)), "rows": len(data)}
    manifest["files"]["cu13903_catalog_wave2.jsonl.gz"].update(
        by_kind=dict(collections.Counter(r["kind"] for r in catalog)), provisional=sum(1 for r in catalog if r.get("provisional")),
        left_out_as_already_in_the_wave_1_catalog=len(c2) - len(catalog))
    manifest["files"]["cu13903_links_wave2.jsonl.gz"].update(
        markets=len({l["market_id"] for l in l2}), entities=len({l["ref"] for l in l2}),
        by_kind=dict(collections.Counter(l["kind"] for l in l2)))
    manifest["offline_dry_run"] = offline(er, lb, c1, l1, catalog, l2)
    manifest["graded"] = "model-typed entities: 295 of 300 right on grade_sheet_model_typed_v2 (independent lane, e4e0ac1571)"
    manifest["waits_on"] = ["the owner's sign-off", "a production dry run of both files (reads only)",
                            "the owner's line for the load itself"]
    json.dump(manifest, open(os.path.join(out_dir, "cu13903_wave2_manifest.json"), "w"), indent=1, ensure_ascii=False)
    print(json.dumps(manifest, indent=1, ensure_ascii=False))


def labels():
    """public id -> (the item's own label, its description), from the catalog and every look-up."""
    lk, md = load("link"), load("mint_dry_run")
    lk.ADDED[:] = [os.path.join(HERE, d, "entities_seed.jsonl.gz") for d in LOOKUPS]
    _, info, _, _, _ = lk.load_catalog()
    out = {q: (e.get("label"), e.get("description") or "") for q, e in info.items()}
    cands, _ = md.load_lookups([os.path.join(HERE, d) for d in LOOKUPS])
    for found in cands.values():
        for c in found:
            out.setdefault(c["qid"], (c.get("label"), c.get("description") or ""))
    return out


def sport_agrees(sport_key, text):
    """True: the item's own words name the registry row's sport. False: they name another. None: no telling."""
    family = (sport_key or "").lower().split("_", 1)[0]
    text = (text or "").lower()
    if not family or family not in SPORT_WORDS:
        return None
    if any(w in text for w in SPORT_WORDS[family]):
        return True
    return False if any(w in text for f, ws in SPORT_WORDS.items() if f != family for w in ws) else None


def classify(er, catalog, ties, holders, loaded, detail, label_of):
    """Every row the guard skips -> one class, with what a person or a rule needs to decide it."""
    plan = er.plan_catalog_load(catalog, holders=holders, loaded_refs=loaded)
    by_ref = {r["ref"]: r for r in catalog}
    out = []
    for s in plan.skipped:
        if s["why"] in (er.SKIP_LOADED,):
            continue
        row = by_ref.get(s.get("ref"), {})
        qid = s["ref"].split(":", 1)[1] if s.get("ref", "").startswith("wikidata:") else None
        label, says = label_of.get(qid, (None, "")) if qid else (None, "")
        rec = {"ref": s.get("ref"), "kind": s.get("kind") or row.get("kind"), "name": s.get("name"), "item_label": label,
               "item_says": says, "ties": ties[s.get("ref")], "why": s["why"]}
        held = [detail[i] for i, _ in s.get("held_by", [])]
        rec["held_by"] = [{k: h[k] for k in ("entity_id", "kind", "canonical_name", "external_ref", "sport_key",
                                             "source_team_id", "loaded_by", "location")} for h in held]
        if s["why"] == er.SKIP_IN_FILE:
            rec["class"] = "the file blocks it on its own"
        elif s["why"] == er.SKIP_SAME_KIND:
            ours = [h for h in held if (h["loaded_by"] or "").startswith(er.CATALOG_TAG_PREFIX)]
            if len(held) > 1:
                rec["class"] = "same kind: several registry rows hold the name"
            elif ours:
                rec["class"] = "same kind: held by an entity this catalog loaded"
            elif (held[0]["external_ref"] or "").startswith("wikidata:"):
                rec["class"] = "same kind: the holder already carries another public id"
            else:
                agrees = sport_agrees(held[0]["sport_key"], says + " " + (label or ""))
                rec["sport_agrees"] = agrees
                rec["class"] = ("same kind, one holder: sport agrees (anchor candidate)" if agrees
                                else "same kind, one holder: another sport (a namesake)" if agrees is False
                                else "same kind, one holder: no sport to compare")
        elif s["why"] == er.SKIP_OTHER_KIND:
            free = bool(label) and er.normalize_alias(label) != er.normalize_alias(s["name"]) and not holders.get(er.normalize_alias(label))
            rec["own_label_is_free"] = free
            rec["class"] = ("another kind holds the name: the item's own label is free" if free
                            else "another kind holds the name: it is the item's only name")
        else:
            rec["class"] = s["why"]
        out.append(rec)
    return plan, out


def cmd_plan(holders_path, backend):
    er, _ = product(backend)
    c1, l1, c2, l2 = rows(W1_CATALOG), rows(W1_LINKS), rows(W2_CATALOG), rows(W2_LINKS)
    in_wave_1 = {r["ref"] for r in c1}
    c2 = [r for r in c2 if r["ref"] not in in_wave_1]      # the Wave 2 catalog as wave2/ ships it
    holders, loaded, detail = read_holders(holders_path, er)
    label_of = labels()
    os.makedirs(OUT, exist_ok=True)
    summary = {"registry_rows_read": len(detail), "names_with_a_holder": len(holders)}
    for wave, catalog, links in (("wave_1", c1, l1), ("wave_2", c2, l2)):
        ties = collections.Counter(l["ref"] for l in links)
        plan, recs = classify(er, catalog, ties, holders, loaded, detail, label_of)
        by = collections.Counter()
        for r in recs:
            by[r["class"], "rows"] += 1
            by[r["class"], "ties"] += r["ties"]
        summary[wave] = {"planner": plan.summary(),
                         "skipped_by_class": {k: {"rows": by[k, "rows"], "ties": by[k, "ties"]} for k in sorted({k for k, _ in by})}}
        with open(os.path.join(OUT, f"{wave}_skipped_by_class.jsonl"), "w") as f:
            for r in sorted(recs, key=lambda r: (r["class"], -r["ties"], r["ref"] or "")):
                f.write(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n")
        if wave == "wave_1":
            cands = [r for r in recs if r["class"].endswith("(anchor candidate)")]
            sheet = random.Random(SEED).sample(cands, min(300, len(cands)))
            with open(os.path.join(OUT, "anchor_sheet.jsonl"), "w") as f:
                for i, r in enumerate(sheet, 1):
                    h = r["held_by"][0]
                    f.write(json.dumps({"row": i, "public_id": r["ref"], "item": r["item_label"] or r["name"], "item_says": r["item_says"],
                                        "registry_row": h["canonical_name"], "registry_sport": h["sport_key"], "registry_location": h["location"],
                                        "kind": r["kind"], "is_it_the_same_real_thing": "", "note": ""}, ensure_ascii=False) + "\n")
            summary["anchor_sheet_rows"] = len(sheet)
    json.dump(summary, open(os.path.join(OUT, "summary.json"), "w"), indent=1, ensure_ascii=False)
    print(json.dumps(summary, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    a = sys.argv
    backend = a[a.index("--backend") + 1] if "--backend" in a else None
    if len(a) >= 3 and a[1] == "query" and backend:
        cmd_query(a[2], backend)
    elif len(a) >= 2 and a[1] == "wave2" and backend:
        cmd_wave2(backend)
    elif len(a) >= 2 and a[1] == "offline" and backend:
        cmd_offline(backend)
    elif len(a) >= 3 and a[1] == "plan" and backend:
        cmd_plan(a[2], backend)
    else:
        sys.exit(__doc__)
