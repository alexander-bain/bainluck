"""#13903, plan C: the sheet an INDEPENDENT lane grades (ruled Dec 24: not the author, not the owner).

No network, no model. Builds mint_dry_run/grade_sheet.jsonl from the dry run's own files:

  part A  every practice-set decision that went the whole way: entities minted after a
          look-up, and links made by narrow fit. Graded end to end.
  part B  a fixed draw of roster entities whose look-up has not run yet, spread over the ways
          a list was typed. Graded on kind and scope only: is the list typed right?

Each row carries the facts a grader needs (the market, some of its other options, the item
for a link) and none of the tool's reasons. Answers go in the empty fields.

Usage: python3 -I grade_sample.py cu_dev_200_v1.json [--b 214]
"""
import collections, gzip, hashlib, importlib.util, json, os, random, sys

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "mint_dry_run")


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
    n_b = int(sys.argv[sys.argv.index("--b") + 1]) if "--b" in sys.argv else 214
    market = {m["market_id"]: (m.get("title"), m.get("outcome_names") or []) for m in json.loads(raw)["markets"]}
    export = rows(os.path.join(HERE, "markets_all_options.jsonl.gz"))
    sealed = reader.ids_to_leave_out()
    if any(int(r["market_id"]) in sealed for r in export):
        sys.exit("REFUSED: the export holds a market from the sealed set.")
    del sealed
    for r in export:
        market.setdefault(r["market_id"], (r.get("name"), r.get("options") or []))

    def context(mid, name):
        title, options = market[mid]
        others = [o for o in options if o != name]
        random.Random(mid).shuffle(others)
        return {"market_id": mid, "market": title, "some_other_options": others[:10], "options_in_all": len(options)}

    sheet = []
    for e in rows(os.path.join(OUT, "practice_entities.jsonl")):
        sheet.append({"part": "A: minted", "name": e["name"], "stated_kind": e["kind"], "kept_apart_by": e["scope"],
                      "made_by": e.get("by") or None, "on_markets": e.get("markets_count", len(e["markets"])),
                      **context(e["markets"][0], e["name"]),
                      "is_it_one_real_thing": "", "is_the_kind_right": "", "is_the_scope_right": "", "note": ""})
    seen = set()
    for d in rows(os.path.join(OUT, "practice_decisions.jsonl")):
        if d["decision"] == "link by narrow fit" and (d["name"], d["qid"]) not in seen:
            seen.add((d["name"], d["qid"]))
            sheet.append({"part": "A: linked", "name": d["name"], "item": d["item"], "item_says": d["item_description"],
                          "public_id": d["qid"], **context(d["market_id"], d["name"]),
                          "is_it_the_right_item": "", "note": ""})
    pool = [e for e in rows(os.path.join(OUT, "roster_entities.jsonl.gz")) if not e["looked_up"]]
    by = collections.defaultdict(list)
    for e in pool:
        by[(e["kind"], e["typed_by"][0])].append(e)
    rng = random.Random(13903)
    per = max(1, n_b // len(by))
    drawn = []
    for k in sorted(by):
        rng.shuffle(by[k])
        drawn += by[k][:per]
    rest = [e for k in sorted(by) for e in by[k][per:]]
    rng.shuffle(rest)
    drawn += rest[: max(0, n_b - len(drawn))]
    for e in drawn[:n_b]:
        sheet.append({"part": "B: typing only", "name": e["name"], "stated_kind": e["kind"], "kept_apart_by": e["scope"],
                      "made_by": e.get("by") or None, "on_markets": e.get("markets_count", len(e["markets"])),
                      **context(e["markets"][0], e["name"]),
                      "is_the_kind_right": "", "is_the_scope_right": "", "note": ""})
    for i, r in enumerate(sheet, 1):
        r["row"] = i
    with open(os.path.join(OUT, "grade_sheet.jsonl"), "w") as f:
        for r in sheet:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(len(sheet), "rows:", dict(collections.Counter(r["part"] for r in sheet)))
    print("part B strata:", dict(collections.Counter((e["kind"], e["typed_by"][0]) for e in drawn[:n_b])))


if __name__ == "__main__":
    main()
