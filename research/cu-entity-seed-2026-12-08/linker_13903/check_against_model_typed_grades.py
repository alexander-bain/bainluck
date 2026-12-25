"""#13903: after a rule change, how is each row of the graded model-typed sheet decided now?

No network, no model. Reads mint_dry_run/grade_sheet_model_typed.jsonl, its answers and the
dry-run outputs in mint_dry_run/ (made with every look-up and list answer folded in, as the
sheet was). A row graded right must be decided as graded, or no longer be minted at all
(that is lost coverage, counted apart); a row graded right that is minted DIFFERENTLY is a
regression. A row graded wrong should be decided differently.

Usage: python3 -I check_against_model_typed_grades.py [DIR_WITH_DRY_RUN_OUTPUTS] [--v2] [--quiet]
(--v2 checks the second sheet; --quiet prints counts only)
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
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    d_out = args[0] if args else os.path.join(HERE, "mint_dry_run")
    name = "grade_sheet_model_typed_v2" if "--v2" in sys.argv else "grade_sheet_model_typed"
    quiet = "--quiet" in sys.argv
    # An entity is found by its own key (kind, scope, name), not by how one market wrote it:
    # "Hyatt Hotels (Class A)" is the entity "Hyatt Hotels".
    by_key, by_name = {}, collections.defaultdict(list)
    for f in ("practice_entities.jsonl", "full_entities.jsonl.gz"):
        for e in rows(os.path.join(d_out, f)):
            by_key[e["key"]] = e
            by_name[(md.fold(e["name"]))].append(e)
    sheet = {r["row"]: r for r in rows(os.path.join(HERE, "mint_dry_run", name + ".jsonl"))}
    grades = {a["row"]: a for a in rows(os.path.join(HERE, "mint_dry_run", name + "_answers.jsonl"))}
    tally, regressions, still_wrong = collections.Counter(), 0, []
    for i, r in sorted(sheet.items()):
        g = grades[i]
        graded = "right" if all(g[k] == "yes" for k in ASKED) else "wrong"
        tail = md.BRACKET_TAIL.match(r["name"])
        forms = {md.fold(r["name"])} | ({md.fold(tail.group(1))} if tail else set())    # "Nuevas Ideas (NI)" is "Nuevas Ideas"
        same = any(f"bl:{r['stated_kind']}:{r['kept_apart_by']}:{n}" in by_key for n in forms)
        others = [e for n in forms for e in by_name.get(n, [])
                  if r["market_id"] in e["markets"] or e.get("markets_count", 0) > len(e["markets"])]
        now = "as graded" if same else ("minted differently" if others else "no longer minted by code")
        tally[(f"graded {graded}", now)] += 1
        if graded == "right" and now == "minted differently":
            regressions += 1
        if graded == "wrong" and same:
            still_wrong.append(r["name"])
        if not same and not quiet:
            print(f"  {graded:5s} | row {i:3d} | {r['name'][:34]:34s} | was {r['stated_kind']} / {r['kept_apart_by']} | now: "
                  + (", ".join(f"{e['kind']} / {e['scope']}" for e in others) or "not minted"))
    for k, v in sorted(tally.items()):
        print(f"{v:4d}  {k}")
    if still_wrong and not quiet:
        print("graded wrong and decided as before:", ", ".join(still_wrong))
    elif still_wrong:
        print(f"graded wrong and decided as before: {len(still_wrong)} rows (the rules were frozen from this sheet)")
    return 1 if regressions else 0


if __name__ == "__main__":
    sys.exit(main())
