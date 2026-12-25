"""#13903: a fresh holdout of 300 markets, after the sealed shot missed the bar by two ties.

The sealed 300 were measured once (390 of 400) and are spent for this version of the rules:
nothing about their rows was read or used. The plain rule was then tightened from the eight
misses of the graded practice sheet only. This tool draws 300 OTHER markets that those
changes were written without, runs the frozen linker over them exactly as the sealed shot
did (sealed_300.measure), and writes a blind sheet of the ties for an independent lane.

A market can be drawn only if it is none of these:
  * a sealed market, or one of the 200 practice markets;
  * a market with a row on any graded sheet (the first sheet, the plain-rule sheet, both
    model-typed sheets);
  * a market in the half of the roster the author read while writing the Dec 25 rules (the
    halves are cut by a hash of the market id, fixed before those rules were written);
  * a market that names one of four companies whose markets the author listed for #16673.
Before that cut existed the author had read samples of the roster's names that have NO
catalog item (the minting work); no list of those was kept. The plain rule itself, the
part that missed, had been built on the practice set alone.

The draw mirrors the sealed set's: 200 markets at random, each equally likely, then 100
spread evenly over the roster's categories. The holdout is not sealed: its rows are committed
so the grading lane can read them. The author does not read them before they are graded.

  draw      draw the markets, run the linker, write holdout_300/{market_ids.json, sheet.jsonl,
            ties.jsonl.gz, summary.json} and HOLDOUT-300-FREEZE.json. Prints counts only.
  check     confirm every frozen file and the sheet still match the freeze (run before grading)
  score     python3 -I sealed_300.py score holdout_300 holdout_300/answers.jsonl

Usage: python3 -I holdout_300.py draw PATH_TO_cu_dev_200_v1.json | check
"""
import collections, gzip, hashlib, importlib.util, json, os, random, re, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "holdout_300")
FREEZE = os.path.join(HERE, "HOLDOUT-300-FREEZE.json")
SEED = 13903301
N_RANDOM, N_SPREAD = 200, 100
SHEETS = ("grade_sheet.jsonl", "grade_sheet_plain_rule.jsonl", "grade_sheet_model_typed.jsonl", "grade_sheet_model_typed_v2.jsonl")
LISTED_FOR_16673 = re.compile(r"anthropic|nvidia|advanced micro|\bamd\b|coreweave|\bNVDA\b|\bCRWV\b", re.I)
EXTRA_FROZEN = ("holdout_300.py", "markets_all_options.jsonl.gz", os.path.join("..", "markets_r2.jsonl.gz"),
                "check_against_plain_rule_grades.py")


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


def held_out(market_id):
    """True for the half of the markets nobody read while the Dec 25 rules were written."""
    return int(hashlib.sha256(("13903-v2:" + str(market_id)).encode()).hexdigest(), 16) % 2 == 1


def roster(lk, sealed):
    """The full roster the dry run reads, as the linker's own market shape; sealed markets left out."""
    exported = rows(os.path.join(HERE, "markets_all_options.jsonl.gz"))
    have = {int(r["market_id"]) for r in exported}
    whole = [r for r in rows(os.path.join(lk.R, "markets_r2.jsonl.gz"))
             if int(r["market_id"]) not in have and (r.get("outcome_count") or 0) <= len(r.get("options") or [])]
    return [{"market_id": r["market_id"], "title": r.get("name") or "", "category": r.get("category"),
             "llm_sport_category": None, "resolution_date": r.get("resolution_date"),
             "outcome_names": r.get("options") or []}
            for r in exported + whole if int(r["market_id"]) not in sealed]


def frozen_inputs(s3):
    inputs = s3.frozen_inputs()
    for p in EXTRA_FROZEN:
        inputs[p.replace(os.sep, "/")] = s3.sha(os.path.join(HERE, p))
    return inputs


def cmd_draw(practice_path):
    if os.path.exists(FREEZE) or os.path.exists(OUT):
        sys.exit("REFUSED: the holdout has been drawn. It is drawn once; a second draw would let a result pick its sample.")
    s3 = load("sealed_300"); lk = load("link"); reader = load("read_all_options")
    raw = open(practice_path, "rb").read()
    if hashlib.sha256(raw).hexdigest() != lk.PRACTICE_SHA:
        sys.exit("REFUSED: name the practice set (cu_dev_200_v1.json), so its markets can be left out.")
    practice = {str(m["market_id"]) for m in json.loads(raw)["markets"]}
    sealed = reader.ids_to_leave_out()
    on_a_sheet = {str(r["market_id"]) for name in SHEETS for r in rows(os.path.join(HERE, "mint_dry_run", name))}
    left_out, pool = collections.Counter(), []
    for m in roster(lk, sealed):
        mid = str(m["market_id"])
        if mid in practice:
            left_out["a practice market"] += 1
        elif mid in on_a_sheet:
            left_out["has a row on a graded sheet"] += 1
        elif not held_out(mid):
            left_out["in the half the author read"] += 1
        elif LISTED_FOR_16673.search(m["title"]) or any(LISTED_FOR_16673.search(o or "") for o in m["outcome_names"]):
            left_out["names a company listed for #16673"] += 1
        else:
            pool.append(m)
    del sealed
    pool.sort(key=lambda m: str(m["market_id"]))
    rng = random.Random(SEED)
    drawn = rng.sample(pool, N_RANDOM)
    taken = {m["market_id"] for m in drawn}
    by_cat = collections.defaultdict(list)
    for m in pool:
        if m["market_id"] not in taken:
            by_cat[m["category"] or ""].append(m)
    cats = sorted(by_cat)
    for c in cats:
        rng.shuffle(by_cat[c])
    spread, depth = [], 0
    while len(spread) < N_SPREAD and any(len(by_cat[c]) > depth for c in cats):
        for c in cats:                          # one from each category in turn
            if len(by_cat[c]) > depth and len(spread) < N_SPREAD:
                spread.append(by_cat[c][depth])
        depth += 1
    markets = drawn + spread
    summary, ties, sheet = s3.measure(markets, "holdout")
    os.makedirs(OUT)
    ids = sorted(str(m["market_id"]) for m in markets)
    json.dump(ids, open(os.path.join(OUT, "market_ids.json"), "w"))
    with open(os.path.join(OUT, "sheet.jsonl"), "w") as f:
        for r in sheet:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    with open(os.path.join(OUT, "ties.jsonl.gz"), "wb") as raw_f, gzip.GzipFile(filename="", fileobj=raw_f, mode="wb", mtime=0) as f:
        for r in ties:
            f.write((json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n").encode())
    summary.update(pool=len(pool), left_out=dict(left_out), drawn_at_random=len(drawn), drawn_spread_over_categories=len(spread),
                   categories_in_the_spread=len({m["category"] for m in spread}),
                   markets_by_category=dict(collections.Counter(m["category"] for m in markets).most_common()))
    json.dump(summary, open(os.path.join(OUT, "summary.json"), "w"), indent=1, ensure_ascii=False)
    json.dump({"frozen_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "git_head_when_frozen": s3.git_head(),
               "seed": SEED, "sheet_rows": s3.SHEET_ROWS, "bar": s3.BAR,
               "market_ids_sha256": s3.sha(os.path.join(OUT, "market_ids.json")),
               "sheet_sha256": s3.sha(os.path.join(OUT, "sheet.jsonl")), "ties_sha256": s3.sha(os.path.join(OUT, "ties.jsonl.gz")),
               "inputs": frozen_inputs(s3)}, open(FREEZE, "w"), indent=1, sort_keys=True)
    print(json.dumps(summary, indent=1, ensure_ascii=False))       # counts only: no row is printed
    print("\nDrawn and frozen. Commit holdout_300/ and HOLDOUT-300-FREEZE.json without reading the sheet.")


def cmd_check():
    s3 = load("sealed_300")
    if not os.path.exists(FREEZE):
        sys.exit("REFUSED: no HOLDOUT-300-FREEZE.json.")
    frozen = json.load(open(FREEZE))
    now = frozen_inputs(s3)
    changed = sorted(p for p in set(frozen["inputs"]) | set(now) if frozen["inputs"].get(p) != now.get(p))
    for label, name in (("market_ids_sha256", "market_ids.json"), ("sheet_sha256", "sheet.jsonl"), ("ties_sha256", "ties.jsonl.gz")):
        if s3.sha(os.path.join(OUT, name)) != frozen[label]:
            changed.append("holdout_300/" + name)
    if changed:
        sys.exit("REFUSED: these differ from the freeze: " + ", ".join(changed))
    print(f"The freeze holds: {len(now)} rule and input files, the market list, the ties and the sheet ({frozen['sheet_rows']} rows at most, bar {frozen['bar']}).")


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "draw":
        cmd_draw(sys.argv[2])
    elif len(sys.argv) >= 2 and sys.argv[1] == "check":
        cmd_check()
    else:
        sys.exit(__doc__)
