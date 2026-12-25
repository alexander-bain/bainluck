"""#13903: after a rule change, how is each row of the graded model-typed sheet decided now?

No network, no model. Reads mint_dry_run/grade_sheet_model_typed.jsonl, its answers and the
dry-run outputs in mint_dry_run/ (made with every look-up and list answer folded in, as the
sheet was). A row graded right must be decided as graded, or no longer be minted at all
(that is lost coverage, counted apart); a row graded right that is minted DIFFERENTLY is a
regression. A row graded wrong should be decided differently.

Usage: python3 -I check_against_model_typed_grades.py [DIR_WITH_DRY_RUN_OUTPUTS]
Exit code 1 if any row graded right is now minted under another kind or scope.
"""
import collections, gzip, importlib.util, json, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("md", os.path.join(HERE, "mint_dry_run.py"))
sys_argv, sys.argv = sys.argv, ["x"]
md = importlib.util.module_from_spec(spec); spec.loader.exec_module(md)
sys.argv = sys_argv
ASKED = ("is_it_one_real_thing", "is_the_kind_right", "is_the_scope_right")


def rows(p):
    with (gzip.open(p, "rt") if p.endswith(".gz") else open(p)) as f:
        return [json.loads(l) for l in f if l.strip()]


def main():
    d_out = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "mint_dry_run")
    dec = {}
    for f in ("practice_decisions.jsonl", "full_decisions.jsonl.gz"):
        for d in rows(os.path.join(d_out, f)):
            dec.setdefault((d["market_id"], md.fold(d["name"])), d)
    sheet = {r["row"]: r for r in rows(os.path.join(HERE, "mint_dry_run", "grade_sheet_model_typed.jsonl"))}
    grades = {a["row"]: a for a in rows(os.path.join(HERE, "mint_dry_run", "grade_sheet_model_typed_answers.jsonl"))}
    tally, regressions, still_wrong = collections.Counter(), 0, []
    for i, r in sorted(sheet.items()):
        g = grades[i]
        graded = "right" if all(g[k] == "yes" for k in ASKED) else "wrong"
        d = dec.get((r["market_id"], md.fold(r["name"]))) or {}
        minted = d.get("decision", "").startswith("mint")
        same = minted and d["kind"] == r["stated_kind"] and d["scope"] == r["kept_apart_by"]
        now = "as graded" if same else ("minted differently" if minted else "no longer minted by code")
        tally[(f"graded {graded}", now)] += 1
        if graded == "right" and now == "minted differently":
            regressions += 1
        if graded == "wrong" and same:
            still_wrong.append(r["name"])
        if not same:
            print(f"  {graded:5s} | row {i:3d} | {r['name'][:34]:34s} | was {r['stated_kind']} / {r['kept_apart_by']} | now: "
                  f"{d.get('decision', '(no decision)')[:70]}" + (f" {d.get('kind')} / {d.get('scope')}" if minted else ""))
    for k, v in sorted(tally.items()):
        print(f"{v:4d}  {k}")
    if still_wrong:
        print("graded wrong and decided as before:", ", ".join(still_wrong))
    return 1 if regressions else 0


if __name__ == "__main__":
    sys.exit(main())
