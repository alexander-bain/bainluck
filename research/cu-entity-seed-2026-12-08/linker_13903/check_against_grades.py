"""#13903: after a rule change, are the rows an independent lane graded RIGHT still decided the same way?

No network, no model. Reads mint_dry_run/grade_sheet.jsonl, grade_sheet_answers.jsonl and a
folder of dry-run outputs made with the SAME inputs the sheet was drawn from
(--lookups practice_519_wd --lookups roster_5plus_1265_wd, no list answers).

Usage: python3 -I check_against_grades.py DIR_WITH_DRY_RUN_OUTPUTS
Exit code 1 if any row graded right has changed.
"""
import collections, gzip, importlib.util, json, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("md", os.path.join(HERE, "mint_dry_run.py"))
sys_argv, sys.argv = sys.argv, ["x"]
md = importlib.util.module_from_spec(spec); spec.loader.exec_module(md)
sys.argv = sys_argv


def main():
    d_out = sys.argv[1]
    dec = {}
    for f in ("practice_decisions.jsonl", "roster_decisions.jsonl.gz"):
        p = os.path.join(d_out, f)
        with (gzip.open(p, "rt") if p.endswith(".gz") else open(p)) as fh:
            for line in fh:
                d = json.loads(line)
                dec.setdefault((d["market_id"], md.fold(d["name"])), d)
    sheet = {r["row"]: r for r in map(json.loads, open(os.path.join(HERE, "mint_dry_run", "grade_sheet.jsonl")))}
    grades = {a["row"]: a for a in map(json.loads, open(os.path.join(HERE, "mint_dry_run", "grade_sheet_answers.jsonl")))}
    tally, changed_right = collections.Counter(), 0
    for i, r in sheet.items():
        if not r["part"].startswith("A"):
            continue
        graded = "wrong" if any(str(v).strip().lower() == "no" for k, v in grades[i].items() if k.startswith("is_")) else "right"
        d = dec.get((r["market_id"], md.fold(r["name"])))
        if r["part"] == "A: linked":
            same = bool(d) and d["decision"] == "link by narrow fit" and d["qid"] == r["public_id"]
        else:
            same = bool(d) and d["decision"].startswith("mint") and d["kind"] == r["stated_kind"] and d["scope"] == r["kept_apart_by"]
        tally[(r["part"], "graded " + graded, "unchanged" if same else "changed")] += 1
        if not same:
            changed_right += graded == "right"
            print(f"  {graded:5s} | {r['name']} | was {r.get('stated_kind')} / {r.get('kept_apart_by')} | now: "
                  f"{(d or {}).get('decision', '(no decision)')[:60]} {(d or {}).get('kind') or ''} / {(d or {}).get('scope') or ''}")
    for k, v in sorted(tally.items()):
        print(f"{v:4d}  {k}")
    return 1 if changed_right else 0


if __name__ == "__main__":
    sys.exit(main())
