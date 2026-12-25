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
      With the read in hand: sort every Wave 1 row the guard skipped into Track A (give the
      one existing row of its kind the public id), B1 (file it under its free fuller name),
      B2 (make it with no name: another kind holds its only one) or C (left alone), count
      the ties, and write the files, the blind sheet and the summary under wave1b/.
  manifest
      Hash the package (after wave1b_rehearsal.py has run) into wave1b/manifest.json.
  check
      Confirm every file still matches the manifest (run before grading and before a load).
  score [ANSWERS]
      Score the Track A sheet: every row answered, at least 98% "yes".

Usage: python3 wave1b_plan.py query OUT.sql --backend PATH | wave2 --backend PATH | offline --backend PATH
       | plan HOLDERS.csv --backend PATH | manifest | check | score [ANSWERS]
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
SEED, SHEET_ROWS = 13903401, 300
B1_CATALOG, B2_CATALOG = "cu13903_catalog_wave1b_b1.jsonl.gz", "cu13903_catalog_wave1b_b2_no_alias.jsonl.gz"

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


# --- Wave 1b: every row Wave 1 held back, sorted into one track -------------------------------
GENERIC = set(  # club words that are not the club's own name: "FC Augsburg" is "Augsburg", "Como 1907" is "Como"
    "fc cf sc ac afc sv fk bk sk if ff cd ud us ssc acf as ca rc rcd club calcio futbol football de the tsg vfb vfl sd nk hnk pfc "
    "cp ec kv krc olympique deportivo balompie".split())
SPORTS = {  # a registry sport family -> the words a public item's own record uses for that sport
    "basketball": ("basketball", "nba", "wnba"), "americanfootball": ("american football", "national football league", "nfl", "gridiron"),
    "soccer": ("association football", "football club", "football team", "soccer", "footballer", "futbol"), "icehockey": ("hockey",),
    "baseball": ("baseball",), "tennis": ("tennis",), "golf": ("golf",), "mma": ("mixed martial", "ultimate fighting"),
    "boxing": ("boxer", "boxing"), "cricket": ("cricket",), "rugby": ("rugby",), "rugbyleague": ("rugby",), "rugbyunion": ("rugby",),
    "motorsport": ("racing", "formula one", "nascar"), "motorsports": ("racing", "formula one", "nascar"), "lacrosse": ("lacrosse",),
}
LEAGUE_COUNTRY = {  # a word in a soccer sport key -> the countries whose clubs play in it
    "germany": {"Germany"}, "italy": {"Italy"}, "spain": {"Spain"}, "france": {"France", "Monaco"}, "portugal": {"Portugal"},
    "netherlands": {"Netherlands", "Kingdom of the Netherlands"}, "belgium": {"Belgium"}, "turkey": {"Turkey", "Türkiye"},
    "mexico": {"Mexico"}, "usa": {"United States", "United States of America", "Canada"}, "japan": {"Japan"}, "korea": {"South Korea"},
    "brazil": {"Brazil"}, "argentina": {"Argentina"}, "chile": {"Chile"}, "norway": {"Norway"}, "sweden": {"Sweden"},
    "denmark": {"Denmark", "Kingdom of Denmark"}, "switzerland": {"Switzerland", "Liechtenstein"}, "austria": {"Austria"},
    "poland": {"Poland"}, "greece": {"Greece"}, "russia": {"Russia"}, "australia": {"Australia", "New Zealand"},
    "saudi": {"Saudi Arabia"}, "china": {"People's Republic of China", "China"}, "finland": {"Finland"},
    "ireland": {"Republic of Ireland", "Ireland"}, "epl": {"United Kingdom", "England"}, "efl": {"United Kingdom", "England", "Wales"},
    "england": {"United Kingdom", "England", "Wales"}, "spl": {"United Kingdom", "Scotland"}, "scotland": {"United Kingdom", "Scotland"},
}
COLLEGE = re.compile(r"college|collegiate|university|ncaa")
WOMEN_ROW = re.compile(r"wnba|wncaab|women")
SISTER_KINDS = {"competition", "event_concept"}  # one tournament is filed under either
HELD_OUT = {  # rows whose TIES are wrong or mixed, found by reading every small row and the odd titles of the large ones
    ("place", "McDonald"): "its markets are about the restaurant company",
    ("place", "Sullivan"): "its markets are about Sullivan County, New Hampshire",
    ("place", "Hampshire"): "its market is about a Massachusetts district",
    ("place", "Hidalgo"): "its markets are about a Texas county",
    ("place", "Nice"): "a word in a title, not the city",
    ("place", "Basel"): "a word on an earnings call, likely the banking standard",
    ("place", "Creighton"): "a word on an earnings call, not the town",
    ("organisation", "America"): "a word in an album's name, not the band",
    ("person", "Arouca"): "its markets are about the club of that name",
    ("creative_work", "Hamnet"): "the item is the novel; its markets are about the film",
    ("competition", "PGA Tour"): "7 of its 24 ties are Producers Guild awards",
}


def read_items():
    """public ref -> the item's own record: label, description, and every word its structured facts use."""
    lk, md = load("link"), load("mint_dry_run")
    lk.ADDED[:] = [os.path.join(HERE, d, "entities_seed.jsonl.gz") for d in LOOKUPS]
    _, info, _, _, _ = lk.load_catalog()
    cands, _ = md.load_lookups([os.path.join(HERE, d) for d in LOOKUPS])
    said = {}
    for found in cands.values():
        for c in found:
            said.setdefault(c["qid"], c)

    def label_of(v):
        return [x.get("label") or "" for x in ([v] if isinstance(v, dict) else v or []) if isinstance(x, dict)]

    def item(ref):
        if not ref.startswith("wikidata:"):
            return None
        q = ref.split(":", 1)[1]
        e, c = info.get(q) or {}, said.get(q) or {}
        facts = e.get("facts") or {}
        says, label = e.get("description") or c.get("description") or "", e.get("label") or c.get("label") or ""
        words = [says, label] + [w for k in ("type", "occupation", "league", "current_league") for w in label_of(facts.get(k))]
        return {"label": label, "says": says, "text": " | ".join(words).lower(), "country": label_of(facts.get("country"))}

    return item


def sports_named(text):
    """The sport families a public item's record names. 'American football team' is not a soccer team."""
    out = set()
    for family, words in SPORTS.items():
        t = re.sub(r"american football|national football league", " ", text) if family == "soccer" else text
        if any(re.search(r"\b" + re.escape(w), t) for w in words):
            out.add(family)
    return out


def core(name, norm):
    """A club's own name without club words and founding years, as a set of words."""
    words = norm(name).split()
    own = [w for w in words if w not in GENERIC and not re.fullmatch(r"(18|19|20)\d\d|1", w)]
    return tuple(sorted(own or words))


def why_not_the_same(er, row, item, h):
    """None when this one registry row is an anchor candidate for this item, else what speaks against it."""
    norm, own = er.normalize_alias, h["canonical_name"]
    if row["kind"] == "person":
        agrees = norm(own) in {norm(n) for n in er._clean_names(row)}
    else:
        agrees = core(own, norm) in {core(n, norm) for n in [item["label"], *er._clean_names(row)] if n}
    if not agrees:
        return "the row's own name is another (the shared name is recorded on the wrong team or person)"
    key, named = (h["sport_key"] or "").lower(), sports_named(item["text"])
    if key.split("_", 1)[0] not in named:
        return "the row is another sport's" if named else "the item's record names no sport"
    if row["kind"] == "team":
        women_row = bool(WOMEN_ROW.search(key)) or bool(re.search(r"\b(women|womens|femenino|feminino|ladies|w)\b", norm(own)))
        if women_row != bool(re.search(r"\bwom[ae]n|female|ladies|femin", item["text"])):
            return "one is the women's side and one the men's"
        if ("ncaa" in key) != bool(COLLEGE.search(item["text"])):
            return "one is a college side and one is not"
        if key.startswith("soccer") and item["country"]:
            for part in key.split("_")[1:]:
                if part in LEAGUE_COUNTRY:
                    return None if LEAGUE_COUNTRY[part] & set(item["country"]) else "the row sits in another country's league"
    return None


def assign_tracks(er, catalog, holders, loaded, detail, item_of):
    """Every row the loader skipped -> one record with its track: A, B1, B2 or C, and why."""
    norm = er.normalize_alias
    plan = er.plan_catalog_load(catalog, holders=holders, loaded_refs=loaded)
    by_ref, carriers = {r["ref"]: r for r in catalog}, collections.defaultdict(set)
    for r in catalog:
        for n in er._clean_names(r):
            carriers[norm(n)].add(r["ref"])
    family = lambda h: (h["sport_key"] or "").lower().split("_", 1)[0]
    copies = collections.Counter((h["kind"], h["canonical_name"], family(h)) for h in detail.values())
    out = []
    for s in plan.skipped:
        if s["why"] == er.SKIP_LOADED:
            continue
        row = by_ref[s["ref"]]
        name, kind = norm(row["name"]), row["kind"]
        held = [detail[h.entity_id] for h in holders.get(name, ())]
        same, other = [h for h in held if h["kind"] == kind], [h for h in held if h["kind"] != kind]
        in_file = carriers[name] - {row["ref"]}
        item = item_of(row["ref"])
        rec = {"ref": row["ref"], "kind": kind, "name": row["name"], "why_skipped": s["why"], "row": row, "item": item, "held_by": held}
        if any(by_ref[x]["kind"] == kind for x in in_file):
            rec.update(track="C", why="two rows of the file share the name and the kind")
        elif len(same) > 1:
            rec.update(track="C", why="several registry rows of its kind hold the name")
        elif len(same) == 1:
            h = same[0]
            if item is None:
                rec.update(track="C", why="our own entity: it has no public id to give the row")
            elif h["loaded_by"] or (h["external_ref"] or "").startswith("wikidata:"):
                rec.update(track="C", why="the row already carries a public id")
            elif copies[(h["kind"], h["canonical_name"], family(h))] > 1:
                rec.update(track="C", why="the row still has same-name copies in its sport (promote would refuse)")
            else:
                against = why_not_the_same(er, row, item, h)
                rec.update(track="C", why=against) if against else rec.update(track="A", why="anchor to the one row of its kind", entity=h)
        elif (kind, row["name"]) in HELD_OUT:
            rec.update(track="C", why="held out by reading: the tie itself is wrong or mixed", detail=HELD_OUT[(kind, row["name"])])
        elif kind in SISTER_KINDS and any(h["kind"] in SISTER_KINDS for h in other):
            rec.update(track="C", why="the same tournament is already filed under a sister kind")
        else:
            words = set(name.split())
            fuller = [n for n in er._clean_names(row)[1:]
                      if words < set(norm(n).split()) and not holders.get(norm(n)) and carriers[norm(n)] == {row["ref"]}]
            if fuller:
                rec.update(track="B1", why="another kind holds its name; its fuller name is free", label=fuller[0])
            else:
                rec.update(track="B2", why="another kind holds its only name")
        out.append(rec)
    wanted = collections.Counter(r["entity"]["entity_id"] for r in out if r["track"] == "A")
    for r in out:                                      # one registry row can stand for one public item only
        if r["track"] == "A" and wanted[r["entity"]["entity_id"]] > 1:
            r.update(track="C", why="two items want the same row")
    return plan, out


def made_beside_an_older_row(er, catalog, holders, detail, item_of):
    """Wave 1 entities that look like a second copy of an older registry row.

    The loader's guard compares main names. "Manchester City F.C." was free, so an entity was made, although
    its second name "Manchester City" was held by the older club row (and was dropped for that reason). Listed
    when exactly one older row of the kind holds one of the entity's names and passes every Track A test."""
    norm, out = er.normalize_alias, []
    made = {d["external_ref"]: d for d in detail.values() if d["loaded_by"]}
    for row in catalog:
        if row["ref"] not in made:
            continue
        item, older = item_of(row["ref"]), {}
        for n in er._clean_names(row):
            for h in holders.get(norm(n), ()):
                d = detail[h.entity_id]
                if d["kind"] == row["kind"] and not d["loaded_by"]:
                    older[h.entity_id] = d
        fits = [d for d in older.values() if item and why_not_the_same(er, row, item, d) is None]
        if len(fits) == 1:
            out.append({"public_ref": row["ref"], "kind": row["kind"], "made_by_wave_1": int(made[row["ref"]]["entity_id"]), "its_name": row["name"],
                        "older_row": int(fits[0]["entity_id"]), "older_name": fits[0]["canonical_name"], "older_sport": fits[0]["sport_key"]})
    return out


def write_jsonl(path, data):
    with open(path, "w") as f:
        for r in data:
            f.write(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n")


def counted(records, ties):
    by = collections.defaultdict(lambda: {"rows": 0, "ties": 0})
    for r in records:
        by[r["track"] + " | " + r["why"]]["rows"] += 1
        by[r["track"] + " | " + r["why"]]["ties"] += ties[r["ref"]]
    return {k: by[k] for k in sorted(by)}


def cmd_plan(holders_path, backend):
    er, _ = product(backend)
    ex = load("export_catalog")
    c1, l1 = rows(W1_CATALOG), rows(W1_LINKS)
    ties = collections.Counter(l["ref"] for l in l1)
    holders, loaded, detail = read_holders(holders_path, er)
    item_of = read_items()
    plan, recs = assign_tracks(er, c1, holders, loaded, detail, item_of)
    os.makedirs(OUT, exist_ok=True)
    track = lambda t: sorted((r for r in recs if r["track"] == t), key=lambda r: (-ties[r["ref"]], r["ref"]))
    a, b1, b2, c = (track(t) for t in ("A", "B1", "B2", "C"))
    write_jsonl(os.path.join(OUT, "track_a_promote.jsonl"), [
        {"entity_id": int(r["entity"]["entity_id"]), "public_ref": r["ref"], "kind": r["kind"], "item": r["item"]["label"] or r["name"],
         "registry_name": r["entity"]["canonical_name"], "registry_sport": r["entity"]["sport_key"], "ties": ties[r["ref"]],
         "another_kind_holds_the_name_too": any(h["kind"] != r["kind"] for h in r["held_by"])} for r in a])
    comma = lambda s: re.sub(r"^(.*[a-z.]) ([A-Z]{2})$", r"\1, \2", s)       # "Denver CO" -> "Denver, CO": the same normalised name
    ex.write_gz(os.path.join(OUT, B1_CATALOG), [{**r["row"], "name": comma(r["label"]), "names": [comma(r["label"])]} for r in b1])
    ex.write_gz(os.path.join(OUT, B2_CATALOG), [{**r["row"], "names": [r["row"]["name"]], "no_alias": True} for r in b2])
    write_jsonl(os.path.join(OUT, "track_c_left_alone.jsonl"), [
        {"ref": r["ref"], "kind": r["kind"], "name": r["name"], "why": r["why"], **({"detail": r["detail"]} if r.get("detail") else {}),
         "ties": ties[r["ref"]], "rows_of_its_kind": [[int(h["entity_id"]), h["canonical_name"], h["sport_key"]] for h in r["held_by"] if h["kind"] == r["kind"]]}
        for r in sorted(c, key=lambda r: (r["why"], -ties[r["ref"]], r["ref"]))])
    sheet = random.Random(SEED).sample(a, min(SHEET_ROWS, len(a)))
    write_jsonl(os.path.join(OUT, "grade_sheet_track_a_promote.jsonl"), [
        {"row": i, "public_id": r["ref"].split(":", 1)[1], "item": r["item"]["label"] or r["name"], "item_says": r["item"]["says"], "kind": r["kind"],
         "registry_name": r["entity"]["canonical_name"], "registry_sport": r["entity"]["sport_key"],
         "registry_place": r["entity"]["location"] or None, "is_it_the_same_real_thing": "", "note": ""} for i, r in enumerate(sheet, 1)])
    twice = [{**d, "ties": ties[d["public_ref"]]} for d in made_beside_an_older_row(er, c1, holders, detail, item_of)]
    write_jsonl(os.path.join(OUT, "wave_1_entities_beside_an_older_row.jsonl"), sorted(twice, key=lambda d: (-d["ties"], d["public_ref"])))
    # what a later pass could take from "several rows hold the name", counted only
    several = [r for r in c if r["why"].startswith("several registry rows")]
    fam = lambda h: (h["sport_key"] or "").lower().split("_", 1)[0]
    same = lambda r: [h for h in r["held_by"] if h["kind"] == r["kind"]]
    one = [r for r in several if r["item"] and sum(1 for h in same(r) if not why_not_the_same(er, r["row"], r["item"], h)) == 1]
    fold = [r for r in several if len({(h["canonical_name"], fam(h)) for h in same(r)}) == 1]
    summary = {
        "holders_csv_rows": sum(1 for _ in csv.DictReader(open(holders_path, newline=""))), "registry_rows": len(detail), "names_held": len(holders),
        "what_the_loader_says_of_the_wave_1_file": plan.summary(),
        "held_back": {"rows": len(recs), "ties": sum(ties[r["ref"]] for r in recs)},
        "tracks": {t: {"rows": len(x), "ties": sum(ties[r["ref"]] for r in x)} for t, x in (("A", a), ("B1", b1), ("B2", b2), ("C", c))},
        "by_track_and_reason": counted(recs, ties),
        "track_a_by_kind": dict(collections.Counter(r["kind"] for r in a)),
        "track_a_rows_whose_name_another_kind_holds_too": sum(1 for r in a if any(h["kind"] != r["kind"] for h in r["held_by"])),
        "of_several_rows_hold_the_name": {
            "exactly_one_of_them_passes_every_track_a_test": {"rows": len(one), "ties": sum(ties[r["ref"]] for r in one)},
            "all_of_them_are_same_name_copies_in_one_sport": {"rows": len(fold), "ties": sum(ties[r["ref"]] for r in fold)}},
        "wave_1_entities_that_sit_beside_an_older_row": {"rows": len(twice), "ties": sum(d["ties"] for d in twice)},
        "grade_sheet_rows": len(sheet)}
    json.dump(summary, open(os.path.join(OUT, "summary.json"), "w"), indent=1, ensure_ascii=False)
    print(json.dumps(summary, indent=1, ensure_ascii=False))


PACKAGE = {  # what the manifest pins: path under this folder -> what it is
    "wave1b/holders.csv": "the read-only production read (Step 0)",
    "wave1b/track_a_promote.jsonl": "Track A: existing entity id -> public id",
    "wave1b/" + B1_CATALOG: "Track B1: catalog rows under a free fuller name",
    "wave1b/" + B2_CATALOG: "Track B2: catalog rows with no_alias",
    "wave1b/track_c_left_alone.jsonl": "Track C: rows left alone, with the reason",
    "wave1b/wave_1_entities_beside_an_older_row.jsonl": "Wave 1 entities that look like a second copy of an older row",
    "wave1b/grade_sheet_track_a_promote.jsonl": "the blind Track A sheet",
    "wave1b/GRADING-track-a.md": "how to grade it",
    "wave1b/rehearsal.json": "the private rehearsal's results",
    "wave2/cu13903_catalog_wave2.jsonl.gz": "Wave 2 catalog",
    "wave2/cu13903_links_wave1_plus_wave2.jsonl.gz": "the one links file for Wave 1, 1b and 2",
    "export/cu13903_catalog_wave1.jsonl.gz": "Wave 1 catalog, as loaded",
    "wave1b_plan.py": "this tool", "wave1b_rehearsal.py": "the rehearsal",
}


def line_count(path):
    with (gzip.open(path, "rt") if path.endswith(".gz") else open(path)) as f:
        return sum(1 for l in f if l.strip()) - (1 if path.endswith(".csv") else 0)


def cmd_manifest():
    summary, rehearsal = (json.load(open(os.path.join(OUT, n))) for n in ("summary.json", "rehearsal.json"))
    files = {}
    for p, what in PACKAGE.items():
        full = os.path.join(HERE, p)
        files[p] = {"what": what, "sha256": sha(full)}
        if p.endswith((".gz", ".jsonl", ".csv")):
            files[p]["rows"] = line_count(full)
    manifest = {
        "built_on_commit": git_head(),
        "batches": {"track_a_b1_b2": "cu13903:wave1b-20261225", "wave_2_catalog": "cu13903:" + W2_BATCH, "the_one_links_file": "cu13903:" + W1_BATCH},
        "files": files, "tracks": summary["tracks"], "by_track_and_reason": summary["by_track_and_reason"], "rehearsal": rehearsal,
        "waits_on": ["an independent grade of the Track A sheet at 98%", "the no_alias loader option on master (Track B2 only)",
                     "a production dry run of each step (reads only)", "the owner's line for each real run"]}
    json.dump(manifest, open(os.path.join(OUT, "manifest.json"), "w"), indent=1, ensure_ascii=False)
    print(f"wrote wave1b/manifest.json over {len(files)} files")


def cmd_check():
    manifest = json.load(open(os.path.join(OUT, "manifest.json")))
    changed = [p for p, f in manifest["files"].items() if not os.path.exists(os.path.join(HERE, p)) or sha(os.path.join(HERE, p)) != f["sha256"]]
    if changed:
        sys.exit("REFUSED: these differ from the manifest: " + ", ".join(changed))
    print(f"The package holds: {len(manifest['files'])} files match wave1b/manifest.json.")


def cmd_score(answers_path):
    lines = lambda p: [json.loads(l) for l in open(p) if l.strip()]
    sheet = lines(os.path.join(OUT, "grade_sheet_track_a_promote.jsonl"))
    got = {a["row"]: str(a.get("is_it_the_same_real_thing", "")).strip().lower() for a in lines(answers_path)}
    c = collections.Counter(got.get(r["row"], "not answered") or "not answered" for r in sheet)
    need = len(sheet) - int(len(sheet) * 0.02 + 1e-9)
    result = {"rows": len(sheet), **{k: c[k] for k in sorted(c)}, "needed": need, "passes": c["yes"] >= need and not c["not answered"],
              "rows_not_yes": [r["row"] for r in sheet if got.get(r["row"]) != "yes"]}
    json.dump(result, open(os.path.join(OUT, "grade_sheet_track_a_promote_score.json"), "w"), indent=1)
    print(json.dumps(result, indent=1))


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
    elif len(a) == 2 and a[1] == "manifest":
        cmd_manifest()
    elif len(a) == 2 and a[1] == "check":
        cmd_check()
    elif len(a) >= 2 and a[1] == "score":
        cmd_score(a[2] if len(a) > 2 else os.path.join(OUT, "grade_sheet_track_a_promote_answers.jsonl"))
    else:
        sys.exit(__doc__)
