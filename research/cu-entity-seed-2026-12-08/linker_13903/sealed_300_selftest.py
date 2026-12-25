"""#13903: checks of sealed_300.py on made-up and practice rows only. It never opens the sealed set.

Usage: python3 -I sealed_300_selftest.py     (exit code 0 when every check holds)

The sealed command is exercised here against a MADE-UP set and a made-up manifest, through the
same function the real shot calls, so every refusal and the happy path are tested without the
real file. Each refusal that must come before the set is opened is tested with a set path that
does not exist: opening it would fail the check.
"""
import hashlib, importlib.util, json, os, shutil, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("sealed_300", os.path.join(HERE, "sealed_300.py"))
s3 = importlib.util.module_from_spec(spec); spec.loader.exec_module(s3)

MADE_UP = {"dataset": "made up", "markets": [
    {"market_id": "900001", "title": "Will the San Jose Sharks make the 2026-27 NHL Playoffs?", "category": "game_prop",
     "llm_sport_category": "hockey", "source": "polymarket", "resolution_date": "2027-04-16T03:59:00+00:00", "outcome_names": ["No", "Yes"]},
    {"market_id": "900002", "title": "Which companies will announce an IPO in 2027?", "category": "business",
     "llm_sport_category": None, "source": "kalshi", "resolution_date": "2027-12-31T00:00:00+00:00",
     "outcome_names": ["Anthropic", "CoreWeave", "Placeholder Q", "Company Z", "None of these"]},
    {"market_id": "900003", "title": "Who will win the 2027 Masters?", "category": "golf", "llm_sport_category": "golf",
     "source": "kalshi", "resolution_date": "2027-04-12T00:00:00+00:00", "outcome_names": ["Viktor Hovland", "Scottie Scheffler", "Tomas Madeupname"]},
]}
checks = []


def check(what, ok):
    checks.append((what, bool(ok)))
    print(("ok   " if ok else "FAIL ") + what)


def refused(fn, *a, **k):
    try:
        fn(*a, **k)
    except SystemExit as e:
        return str(e.code) if isinstance(e.code, str) and e.code.startswith("REFUSED") else None
    except Exception as e:           # opened something it should not have reached
        return None
    return None


tmp = tempfile.mkdtemp(prefix="sealed300-selftest-")
set_path = os.path.join(tmp, "made_up_set.json")
json.dump(MADE_UP, open(set_path, "w"))
set_sha = hashlib.sha256(open(set_path, "rb").read()).hexdigest()
manifest = os.path.join(tmp, "manifest.json")
json.dump({"files": {"cu_sealed_300_v1.json": {"sha256": set_sha, "count": 3}}}, open(manifest, "w"))
freeze, receipt, summary_path = (os.path.join(tmp, n) for n in ("freeze.json", "receipt.json", "summary.json"))
missing = os.path.join(tmp, "no_such_set.json")
paths = dict(manifest_path=manifest, freeze_path=freeze, receipt_path=receipt, summary_path=summary_path)

# ---- the run itself, on made-up rows
summary, ties, sheet = s3.measure(MADE_UP["markets"], "made up")
check("a made-up set runs and ties its known names", summary["markets"] == 3 and summary["ties_that_would_be_loaded"] >= 3)
check("a stand-in and a catch-all are tied to nothing", not any(t["name"] in ("Placeholder Q", "Company Z", "None of these") for t in ties))
check("the sheet numbers its rows from 1 and leaves every answer empty",
      [r["row"] for r in sheet] == list(range(1, len(sheet) + 1))
      and all(r[q] == "" for r in sheet for q in s3.ASKED[r["tie"]]) and all(r["note"] == "" for r in sheet))
check("a sheet row gives the market and never the rule's reason", all("how" not in r and "why" not in r and r["market"] for r in sheet))
flat = json.dumps(summary)
check("the summary holds counts and no row: no title, no name",
      not any(m["title"] in flat or any(o in flat for o in m["outcome_names"] if len(o) > 3) for m in MADE_UP["markets"]))
check("the sheet is every tie when there are fewer than the cap", summary["sheet_is"] == "every tie" and len(sheet) == summary["ties_that_would_be_loaded"])

# ---- where rows may be written
check("rows are refused inside the repository", refused(s3.write_out, os.path.join(HERE, "x_out"), summary, ties, sheet))
full = os.path.join(tmp, "full"); os.makedirs(full); open(os.path.join(full, "a"), "w").write("x")
check("a non-empty folder is refused", refused(s3.write_out, full, summary, ties, sheet))

# ---- the shot's refusals, each before the set is opened (the set path does not exist)
out = os.path.join(tmp, "out")
check("no runner named: refused", refused(s3.cmd_sealed, ["x", "sealed", out], set_path=missing, **paths))
check("runner named but not stated as not the author: refused", refused(s3.cmd_sealed, ["x", "sealed", "--runner", "Builder C", out], set_path=missing, **paths))
check("the author as runner: refused", refused(s3.cmd_sealed, ["x", "sealed", "--runner", "Fable", "--i-am-not-the-author", out], set_path=missing, **paths))
ok_args = ["x", "sealed", "--runner", "a lane that is not the author", "--i-am-not-the-author", out]
check("no freeze file: refused", refused(s3.cmd_sealed, ok_args, set_path=missing, **paths))
frozen = {"frozen_at_utc": "2026-01-01T00:00:00Z", "git_head_when_frozen": None, "sheet_rows": s3.SHEET_ROWS, "bar": s3.BAR,
          "seed": s3.SEED, "inputs": s3.frozen_inputs()}
tampered = json.loads(json.dumps(frozen)); tampered["inputs"]["mint_dry_run.py"] = "0" * 64
json.dump(tampered, open(freeze, "w"))
why = refused(s3.cmd_sealed, ok_args, set_path=missing, **paths)
check("a rule file changed after the freeze: refused, and the file is named", why and "mint_dry_run.py" in why)
fewer = json.loads(json.dumps(frozen)); fewer["sheet_rows"] = 50
json.dump(fewer, open(freeze, "w"))
check("a sheet size other than the frozen one: refused", refused(s3.cmd_sealed, ok_args, set_path=missing, **paths))
json.dump(frozen, open(freeze, "w"))
check("the freeze covers the rules, the extractor, the catalog, every look-up file and the list answers",
      {"link.py", "filter_queue.py", "mint_dry_run.py", "sealed_300.py", "../scripts_r2/extract.py", "../entities_seed_r2.jsonl.gz",
       "mint_dry_run/list_answers_by_title.jsonl"} <= set(frozen["inputs"])
      and all(any(k.startswith(d + "/") for k in frozen["inputs"]) for d in s3.LOOKUPS))
open(receipt, "w").write("{}")
check("a receipt already there: refused (the shot is taken once)", refused(s3.cmd_sealed, ok_args, set_path=missing, **paths))
os.remove(receipt)

# ---- the set must be the one the manifest names
other = os.path.join(tmp, "other_set.json"); json.dump({"markets": MADE_UP["markets"][:1]}, open(other, "w"))
check("a set whose hash the manifest does not name: refused", refused(s3.cmd_sealed, ok_args, set_path=other, **paths))
check("nothing was written by any refusal", not os.path.exists(receipt) and not os.path.exists(summary_path) and not os.path.exists(out))
check("a trial refuses the sealed set by its hash", refused(s3.read_set, set_path, None, (set_sha,)))
check("the rehearsal refuses anything but the practice set", refused(s3.read_set, set_path, "0" * 64))

# ---- the happy path, on the made-up set, through the same function the real shot calls
s3.cmd_sealed(ok_args, set_path=set_path, **paths)
r = json.load(open(receipt)); sm = json.load(open(summary_path))
check("the shot writes a receipt with hashes and counts, and a summary",
      r["set_sha256"] == set_sha and r["runner"] and r["sheet_rows"] == sm["sheet_rows"] and len(r["sheet_sha256"]) == 64)
check("the receipt and the summary hold no row", not any(m["title"] in json.dumps([r, sm]) for m in MADE_UP["markets"]))
check("the rows are in the folder outside the repository", sorted(os.listdir(out)) == ["sheet.jsonl", "summary.json", "ties.jsonl"])
check("a second shot is refused", refused(s3.cmd_sealed, ok_args[:-1] + [os.path.join(tmp, "out2")], set_path=set_path, **paths))
check("a freeze after the shot is refused", True if not os.path.exists(s3.RECEIPT) else refused(s3.cmd_freeze))

# ---- scoring
def sheet_of(n_public, n_own):
    return [{"row": i + 1, "tie": "a public item"} for i in range(n_public)] + \
           [{"row": n_public + i + 1, "tie": "our own entity"} for i in range(n_own)]


def answers_for(sheet, wrong=(), unsure=(), skip=()):
    out = []
    for r in sheet:
        if r["row"] in skip:
            continue
        a = {"row": r["row"]}
        for q in s3.ASKED[r["tie"]]:
            a[q] = "yes"
        if r["row"] in wrong:
            a[s3.ASKED[r["tie"]][-1]] = "no"
        if r["row"] in unsure:
            a[s3.ASKED[r["tie"]][0]] = "cannot tell"
        out.append(a)
    return out


sh = sheet_of(360, 40)
check("400 rows all right: passes", s3.score(sh, answers_for(sh))["passes"])
check("8 wrong of 400 is the most the bar allows", s3.score(sh, answers_for(sh, wrong=range(1, 9)))["passes"] and s3.score(sh, answers_for(sh))["allowed_wrong"] == 8)
check("9 wrong of 400: fails", not s3.score(sh, answers_for(sh, wrong=range(1, 10)))["passes"])
check("one 'no' among an own entity's three answers makes the row wrong", s3.score(sh, answers_for(sh, wrong=[400]))["our own entity: wrong"] == 1)
check("'cannot tell' is not right: 9 of them fail the bar", not s3.score(sh, answers_for(sh, unsure=range(1, 10)))["passes"])
check("an unanswered row: no pass until every row is answered", not s3.score(sh, answers_for(sh, skip=[5]))["passes"])
small = sheet_of(120, 0)
check("a sheet of 120 rows allows 2 wrong, not 3",
      s3.score(small, answers_for(small, wrong=[1, 2]))["passes"] and not s3.score(small, answers_for(small, wrong=[1, 2, 3]))["passes"])

shutil.rmtree(tmp, ignore_errors=True)
bad = [w for w, ok in checks if not ok]
print(f"\n{len(checks) - len(bad)} of {len(checks)} checks hold" + ("" if not bad else ": FAILED: " + "; ".join(bad)))
sys.exit(1 if bad else 0)
