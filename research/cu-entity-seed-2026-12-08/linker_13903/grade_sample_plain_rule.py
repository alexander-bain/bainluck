"""#13903: the blind sheet for the links the PLAIN RULE made to public items.

The plain rule (link.py) ties a name to a catalog item when the name is exactly one of the
item's names, the market's own field speaks for the item, the catalog rates the item sure, and
no other candidate fits. On the full roster it made 72,602 of the 74,854 links to public
items. An independent lane has graded narrow-fit links and minted entities; nobody has graded
these.

No network, no model. Reads mint_dry_run/full_market_entities.jsonl.gz (made by
mint_dry_run.py roster --full with every look-up folded in; no sealed market is in it, and
that is checked again here).

  part R  300 links drawn at random, every link equally likely. This is the number the 98%
          bar is read from: it weighs a name by how many markets carry it, as the product would.
  part S  100 more, one per entity, spread evenly over kind and over where the name sits
          (title or option). Reported apart: it shows where the rule is weakest, and it is not
          a fair estimate of the whole.

Each row carries the facts a grader needs and none of the rule's reasons.

Usage: python3 -I grade_sample_plain_rule.py cu_dev_200_v1.json [--r 300] [--s 100]
Writes mint_dry_run/grade_sheet_plain_rule.jsonl
"""
import collections, gzip, hashlib, importlib.util, json, os, random, sys

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "mint_dry_run")
LOOKUPS = ("practice_519_wd", "roster_5plus_1265_wd", "roster_3to4_1400_wd", "roster_2_2582_wd")


def load(name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, name + ".py"))
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    return mod


def rows(p):
    with (gzip.open(p, "rt") if p.endswith(".gz") else open(p)) as f:
        return [json.loads(l) for l in f if l.strip()]


def main():
    lk = load("link"); reader = load("read_all_options")
    raw = open(sys.argv[1], "rb").read()
    if hashlib.sha256(raw).hexdigest() != lk.PRACTICE_SHA:
        sys.exit("REFUSED: this tool reads the practice set only (cu_dev_200_v1.json, by name and by hash).")
    n_r = int(sys.argv[sys.argv.index("--r") + 1]) if "--r" in sys.argv else 300
    n_s = int(sys.argv[sys.argv.index("--s") + 1]) if "--s" in sys.argv else 100
    sealed = reader.ids_to_leave_out()
    market = {}
    for src in (os.path.join(HERE, "markets_all_options.jsonl.gz"), os.path.join(lk.R, "markets_r2.jsonl.gz")):
        for r in rows(src):
            if int(r["market_id"]) not in sealed:
                market.setdefault(r["market_id"], (r.get("name"), r.get("options") or []))
    for d in LOOKUPS:
        lk.ADDED.append(os.path.join(HERE, d, "entities_seed.jsonl.gz"))
    _, info, _, _, _ = lk.load_catalog()

    links = [r for r in rows(os.path.join(OUT, "full_market_entities.jsonl.gz")) if r["how"] == "linked by rule"]
    if any(int(r["market_id"]) in sealed for r in links):
        sys.exit("REFUSED: a link sits on a sealed market.")
    del sealed
    links.sort(key=lambda r: (r["market_id"], r["entity"]))
    rng = random.Random(1390372602)
    part_r = rng.sample(links, n_r)
    taken = {r["entity"] for r in part_r}
    cells = collections.defaultdict(dict)          # (kind, role) -> entity -> one link
    for r in links:
        if r["entity"] not in taken:
            cells[(r["kind"], r["role"])].setdefault(r["entity"], r)
    order = sorted(cells, key=str)
    picks = {k: rng.sample(sorted(cells[k].values(), key=lambda r: r["entity"]), len(cells[k])) for k in order}
    part_s, used, depth = [], set(), 0
    while len(part_s) < n_s and any(len(picks[k]) > depth for k in order):
        for k in order:
            if len(picks[k]) > depth and len(part_s) < n_s and picks[k][depth]["entity"] not in used:
                part_s.append(picks[k][depth]); used.add(picks[k][depth]["entity"])
        depth += 1

    def row(part, r):
        title, options = market[r["market_id"]]
        item = info[r["entity"].split(":", 1)[1]]
        others = [o for o in options if o != r["name"]]
        random.Random(r["market_id"]).shuffle(others)
        return {"part": part, "name": r["name"], "name_sits_in": r["role"], "market_id": r["market_id"],
                "market": title, "some_other_options": others[:10], "options_in_all": len(options),
                "item": item.get("label"), "item_says": item.get("description"), "item_kind": item.get("kind"),
                "public_id": item.get("wikidata_id"), "is_it_the_right_item": "", "note": ""}

    sheet = [row("R: random draw", r) for r in part_r] + [row("S: spread over kinds", r) for r in part_s]
    rng.shuffle(sheet)
    for i, r in enumerate(sheet, 1):
        r["row"] = i
    with open(os.path.join(OUT, "grade_sheet_plain_rule.jsonl"), "w") as f:
        for r in sheet:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(f"pool: {len(links)} plain-rule links to {len({r['entity'] for r in links})} public items on {len({r['market_id'] for r in links})} markets")
    print(f"sheet: {len(sheet)} rows", dict(collections.Counter(r["part"] for r in sheet)))
    print("part R by kind and place:", dict(collections.Counter((r["item_kind"], r["name_sits_in"]) for r in sheet if r["part"].startswith("R")).most_common()))
    print("part R distinct items:", len({r["public_id"] for r in sheet if r["part"].startswith("R")}))
    print("part S by kind and place:", dict(collections.Counter((r["item_kind"], r["name_sits_in"]) for r in sheet if r["part"].startswith("S")).most_common()))


if __name__ == "__main__":
    main()
