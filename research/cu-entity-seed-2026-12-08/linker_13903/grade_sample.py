"""#13903, plan C: the sheet an INDEPENDENT lane grades (ruled Dec 24: not the author, not the owner).

No network, no model. Builds mint_dry_run/grade_sheet.jsonl from the dry run's own files:

  part A  decisions that went the whole way, graded end to end: every one on the practice
          set, plus a fixed draw of roster names whose look-up has run, spread evenly over
          the kinds of decision (minted or linked, by kind, by how the list was typed).
  part B  a fixed draw of roster entities whose look-up has not run yet. Graded on kind and
          scope only: is the list typed right?

Each row carries the facts a grader needs (the market, some of its other options, the item
for a link) and none of the tool's reasons. Answers go in the empty fields.

Usage: python3 -I grade_sample.py cu_dev_200_v1.json [--a 300] [--b 100]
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
    n_a = int(sys.argv[sys.argv.index("--a") + 1]) if "--a" in sys.argv else 300
    n_b = int(sys.argv[sys.argv.index("--b") + 1]) if "--b" in sys.argv else 100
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

    def minted_row(part, e):
        return {"part": part, "name": e["name"], "stated_kind": e["kind"], "kept_apart_by": e["scope"],
                "made_by": e.get("by") or None, "on_markets": e.get("markets_count", len(e["markets"])),
                **context(e["markets"][0], e["name"]),
                "is_it_one_real_thing": "", "is_the_kind_right": "", "is_the_scope_right": "", "note": ""}

    def linked_row(d):
        return {"part": "A: linked", "name": d["name"], "item": d["item"], "item_says": d["item_description"],
                "public_id": d["qid"], **context(d["market_id"], d["name"]),
                "is_it_the_right_item": "", "note": ""}

    rng = random.Random(13903)
    sheet, seen = [], set()
    # part A, practice: everything
    for e in rows(os.path.join(OUT, "practice_entities.jsonl")):
        seen.add(e["key"]); sheet.append(minted_row("A: minted", e))
    for d in rows(os.path.join(OUT, "practice_decisions.jsonl")):
        if d["decision"] == "link by narrow fit" and (d["name"], d["qid"]) not in seen:
            seen.add((d["name"], d["qid"])); sheet.append(linked_row(d))
    # part A, roster: names whose look-up has run, drawn evenly over kind and how the list was typed
    roster = rows(os.path.join(OUT, "roster_entities.jsonl.gz"))
    looked = collections.defaultdict(list)
    for e in roster:
        if e["looked_up"] and e["key"] not in seen:
            looked[("minted", e["kind"], e["typed_by"][0])].append(e)
    for d in rows(os.path.join(OUT, "roster_decisions.jsonl.gz")):
        if d["decision"] == "link by narrow fit" and (d["name"], d["qid"]) not in seen:
            seen.add((d["name"], d["qid"])); looked[("linked", d.get("kind"), d.get("why"))].append(d)
    room = max(0, n_a - len(sheet))
    order = sorted(looked, key=str)
    for k in order:
        rng.shuffle(looked[k])
    drawn_a, depth = [], 0
    while len(drawn_a) < room and any(len(looked[k]) > depth for k in order):
        for k in order:                      # one from each kind of decision in turn
            if len(looked[k]) > depth and len(drawn_a) < room:
                drawn_a.append((k, looked[k][depth]))
        depth += 1
    for k, x in drawn_a:
        sheet.append(minted_row("A: minted", x) if k[0] == "minted" else linked_row(x))
    # part B: not looked up yet; kind and scope only
    by = collections.defaultdict(list)
    for e in roster:
        if not e["looked_up"]:
            by[(e["kind"], e["typed_by"][0])].append(e)
    per = max(1, n_b // max(1, len(by)))
    drawn = []
    for k in sorted(by):
        rng.shuffle(by[k])
        drawn += by[k][:per]
    rest = [e for k in sorted(by) for e in by[k][per:]]
    rng.shuffle(rest)
    drawn += rest[: max(0, n_b - len(drawn))]
    for e in drawn[:n_b]:
        r = minted_row("B: typing only", e)
        del r["is_it_one_real_thing"]
        sheet.append(r)
    for i, r in enumerate(sheet, 1):
        r["row"] = i
    with open(os.path.join(OUT, "grade_sheet.jsonl"), "w") as f:
        for r in sheet:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(len(sheet), "rows:", dict(collections.Counter(r["part"] for r in sheet)))
    print("part A pool on the roster (looked up):", {str(k): len(v) for k, v in looked.items()})
    print("part B strata:", dict(collections.Counter((e["kind"], e["typed_by"][0]) for e in drawn[:n_b])))


if __name__ == "__main__":
    main()
