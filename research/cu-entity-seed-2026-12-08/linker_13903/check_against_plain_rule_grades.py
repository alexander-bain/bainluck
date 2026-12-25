"""#13903: after a change to the plain rule, how is each row of the graded plain-rule sheet decided now?

No network, no model. Reads mint_dry_run/grade_sheet_plain_rule.jsonl and its answers (graded
by an independent lane at bcad8bdf59: part R 295 of 300, part S 97 of 100) and puts every
row's name back through link.decide with today's rules and the catalog the sheet was drawn
with.

A row graded right must still be tied to the same item, or be left alone (lost coverage,
counted apart). A row graded right that is now tied to ANOTHER item is a regression. A row
graded wrong should no longer be tied to that item.

Usage: python3 -I check_against_plain_rule_grades.py [--quiet]
Exit code 1 on a regression.
"""
import collections, gzip, importlib.util, json, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
LOOKUPS = ("practice_519_wd", "roster_5plus_1265_wd", "roster_3to4_1400_wd", "roster_2_2582_wd")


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


def main():
    quiet = "--quiet" in sys.argv
    lk = load("link")
    lk.ADDED[:] = [os.path.join(HERE, d, "entities_seed.jsonl.gz") for d in LOOKUPS]
    alias, info, untied, short, _ = lk.load_catalog()
    sheet = {r["row"]: r for r in rows(os.path.join(HERE, "mint_dry_run", "grade_sheet_plain_rule.jsonl"))}
    grades = {a["row"]: a for a in rows(os.path.join(HERE, "mint_dry_run", "grade_sheet_plain_rule_answers.jsonl"))}
    wanted = {r["market_id"] for r in sheet.values()}
    market = {}
    for src in (os.path.join(HERE, "markets_all_options.jsonl.gz"), os.path.join(lk.R, "markets_r2.jsonl.gz")):
        for r in rows(src):
            if r["market_id"] in wanted:
                market.setdefault(r["market_id"], {"market_id": r["market_id"], "title": r.get("name") or "", "category": r.get("category"),
                                                    "llm_sport_category": None, "resolution_date": r.get("resolution_date"),
                                                    "outcome_names": r.get("options") or []})
    tally, regressions = collections.Counter(), 0
    for i, r in sorted(sheet.items()):
        m = market[r["market_id"]]
        graded = "right" if grades[i]["is_it_the_right_item"] == "yes" else "wrong"
        outcome, q, _ = lk.decide(r["name"], r["name_sits_in"], m, alias, info, untied, short, lk.tickers_in(m["title"], alias, info))
        now = "tied to the same item" if outcome == "linked" and q == r["public_id"] else \
              ("tied to ANOTHER item" if outcome == "linked" else "left alone")
        tally[(r["part"][:1], f"graded {graded}", now)] += 1
        if graded == "right" and now == "tied to ANOTHER item":
            regressions += 1
        if now != "tied to the same item" and not quiet:
            print(f"  {graded:5s} | {r['part'][:1]} row {i:3d} | {r['name'][:28]:28s} | {r['name_sits_in']:6s} | {r['item'][:30]:30s} | now: {outcome[:70]}")
    for k, v in sorted(tally.items()):
        print(f"{v:4d}  {k}")
    return 1 if regressions else 0


if __name__ == "__main__":
    sys.exit(main())
