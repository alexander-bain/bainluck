"""#13903, plan C: the blind sheet for entities minted from lists THE MODEL typed.

The first sheet (grade_sheet.jsonl) held no such row. This one holds only such rows, so an
independent lane can check that slice against the same 98% bar.

No network, no model. Reads mint_dry_run/full_entities.jsonl.gz and practice_entities.jsonl
(made by mint_dry_run.py with every look-up and list answer folded in) and draws a fixed
sample, spread evenly over kind and over whether the name's look-up has run. Each row carries
the facts a grader needs and none of the tool's reasons: not how the list was typed, not the
model's reply.

Usage: python3 -I grade_sample_model_typed.py cu_dev_200_v1.json [--n 300]
Writes mint_dry_run/grade_sheet_model_typed.jsonl
"""
import collections, gzip, hashlib, importlib.util, json, os, random, sys

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "mint_dry_run")
MODEL_TYPED = "the model's one answer for the list"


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
    n = int(sys.argv[sys.argv.index("--n") + 1]) if "--n" in sys.argv else 300
    sealed = reader.ids_to_leave_out()
    market = {m["market_id"]: (m.get("title"), m.get("outcome_names") or []) for m in json.loads(raw)["markets"]}
    for src in (os.path.join(HERE, "markets_all_options.jsonl.gz"), os.path.join(lk.R, "markets_r2.jsonl.gz")):
        for r in rows(src):
            if int(r["market_id"]) not in sealed:
                market.setdefault(r["market_id"], (r.get("name"), r.get("options") or []))

    pool = collections.defaultdict(list)
    seen = set()
    for e in rows(os.path.join(OUT, "practice_entities.jsonl")) + rows(os.path.join(OUT, "full_entities.jsonl.gz")):
        if MODEL_TYPED in e["typed_by"] and e["key"] not in seen:
            seen.add(e["key"])
            if int(e["markets"][0]) in sealed:      # cannot happen: the run leaves them out; checked all the same
                sys.exit("REFUSED: an entity came from a sealed market.")
            pool[(e["kind"], bool(e["looked_up"]))].append(e)
    rng = random.Random(1390325)
    order = sorted(pool, key=str)
    for k in order:
        pool[k].sort(key=lambda e: e["key"]); rng.shuffle(pool[k])
    drawn, depth = [], 0
    while len(drawn) < n and any(len(pool[k]) > depth for k in order):
        for k in order:                 # one from each kind, looked up or not, in turn
            if len(pool[k]) > depth and len(drawn) < n:
                drawn.append(pool[k][depth])
        depth += 1
    rng.shuffle(drawn)
    with open(os.path.join(OUT, "grade_sheet_model_typed.jsonl"), "w") as f:
        for i, e in enumerate(drawn, 1):
            mid = e["markets"][0]
            title, options = market[mid]
            others = [o for o in options if o != e["name"]]
            random.Random(mid).shuffle(others)
            f.write(json.dumps({
                "row": i, "name": e["name"], "stated_kind": e["kind"], "kept_apart_by": e["scope"],
                "made_by": e.get("by") or None, "on_markets": e.get("markets_count", len(e["markets"])),
                "look_up_has_run": bool(e["looked_up"]), "market_id": mid, "market": title,
                "some_other_options": others[:10], "options_in_all": len(options),
                "is_it_one_real_thing": "", "is_the_kind_right": "", "is_the_scope_right": "", "note": "",
            }, ensure_ascii=False) + "\n")
    print(f"pool: {sum(len(v) for v in pool.values())} entities from model-typed lists", {str(k): len(v) for k, v in sorted(pool.items(), key=str)})
    print(f"drawn: {len(drawn)}", dict(collections.Counter((e['kind'], 'looked up' if e['looked_up'] else 'look-up pending') for e in drawn)))


if __name__ == "__main__":
    main()
