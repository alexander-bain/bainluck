"""#13903: the one-shot measurement on the sealed 300, for a lane that is NOT the author.

The sealed set (#13898) is 300 markets no fix has ever seen. This tool runs the frozen linker
and the frozen on-paper minting over a set of markets, counts what they would tie, and writes
a blind sheet of those ties for a person or lane to grade. It calls no model and no network
and writes nothing to production.

  freeze                       the author, once the rules stop changing: records the hash of
                               every code file and input the run reads (SEALED-300-FREEZE.json)
  rehearse OUT_DIR             the whole run on the PRACTICE set (checked by hash)
  synthetic FILE OUT_DIR       the whole run on a made-up file of the same shape
  sealed --runner NAME --i-am-not-the-author OUT_DIR
                               the one shot. Refuses unless the freeze file matches every
                               hash, no receipt exists yet, the set is the one the manifest
                               names, and the runner is not the author
  score OUT_DIR ANSWERS        counts a graded sheet against the bar

Row-level output (the links and the sheet) goes to OUT_DIR, which must be outside the
repository. Only the receipt and the summary, which hold counts and hashes and no row, are
written into this folder for committing. SEALED-300.md is the procedure.
"""
import collections, gzip, hashlib, importlib.util, json, os, random, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
EVALS = os.path.normpath(os.path.join(HERE, "..", "..", "..", "backend", "data", "evals"))
LOOKUPS = ("practice_519_wd", "roster_5plus_1265_wd", "roster_3to4_1400_wd", "roster_2_2582_wd")
LIST_ANSWERS = os.path.join("mint_dry_run", "list_answers_by_title.jsonl")
CODE = ("link.py", "filter_queue.py", "mint_dry_run.py", "sealed_300.py", os.path.join("..", "scripts_r2", "extract.py"))
CATALOG = (os.path.join("..", "entities_seed_r2.jsonl.gz"), os.path.join("..", "market_entities_r2.jsonl.gz"))
FREEZE = os.path.join(HERE, "SEALED-300-FREEZE.json")
RECEIPT = os.path.join(HERE, "SEALED-300-RECEIPT.json")
SUMMARY = os.path.join(HERE, "SEALED-300-SUMMARY.json")
SHEET_ROWS = 400            # every tie if there are fewer; else this many, each tie equally likely
BAR = 0.98
SEED = 13903300
AUTHOR = ("fable",)         # the lane that wrote the rules may rehearse; it may not take the shot
LOADED = ("linked by rule", "linked by narrow fit", "linked by rule, brackets dropped", "our own entity, looked up")


def load(name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    argv, sys.argv = sys.argv, ["x"]
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.argv = argv
    return mod


def sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def frozen_inputs():
    """Every file the run reads apart from the set of markets itself: relative path -> sha256."""
    paths = list(CODE) + list(CATALOG) + [LIST_ANSWERS]
    for d in LOOKUPS:
        for name in sorted(os.listdir(os.path.join(HERE, d))):
            paths.append(os.path.join(d, name))
    return {p.replace(os.sep, "/"): sha(os.path.join(HERE, p)) for p in paths}


def git_head():
    try:
        return subprocess.run(["git", "-C", HERE, "rev-parse", "HEAD"], capture_output=True, text=True, timeout=20).stdout.strip() or None
    except Exception:
        return None


def measure(markets, label):
    """The frozen pipeline over these markets -> (summary of counts, row-level ties, sheet rows)."""
    md = load("mint_dry_run")
    lk = md.lk
    dirs = [os.path.join(HERE, d) for d in LOOKUPS]
    lk.ADDED[:] = [os.path.join(d, "entities_seed.jsonl.gz") for d in dirs if os.path.exists(os.path.join(d, "entities_seed.jsonl.gz"))]
    alias, info, untied, short, _ = lk.load_catalog()
    cands, looked = md.load_lookups(dirs)
    answers = {}
    for line in open(os.path.join(HERE, LIST_ANSWERS)):
        x = json.loads(line)
        if x.get("ok", True):
            answers[(x["title_key"], x["field"])] = x
    entities, _, lists, decisions, tally, links, names = md.run(markets, alias, info, untied, short, cands, looked, label, answers)
    by_id = {m["market_id"]: m for m in markets}
    ties = sorted(links.values(), key=lambda r: (str(r["market_id"]), r["entity"]))
    loaded = [r for r in ties if r["how"] in LOADED]
    pending = [r for r in ties if r["how"] not in LOADED]
    summary = {
        "set": label, "markets": len(markets),
        "names_counted_once_a_market": names["names (counted once a market)"],
        "names_linked_by_the_plain_rule": names["linked by rule"],
        "names_left_for_a_model_or_a_person": names["left for a model or a person (a candidate exists)"],
        "names_with_no_catalog_item": names["no catalog item"],
        "ties_that_would_be_loaded": len(loaded),
        "ties_that_would_be_loaded_by_how": dict(collections.Counter(r["how"] for r in loaded)),
        "ties_waiting_for_a_look_up": len(pending),
        "markets_with_a_tie_that_would_be_loaded": len({r["market_id"] for r in loaded}),
        "entities_tied": len({r["entity"] for r in loaded}),
        "decisions_on_names_with_no_item": dict(tally),
        "unknown_lists_left_for_the_model": len(lists),
    }
    rng = random.Random(SEED)
    drawn = loaded if len(loaded) <= SHEET_ROWS else rng.sample(loaded, SHEET_ROWS)
    summary["sheet_rows"] = len(drawn)
    summary["sheet_is"] = "every tie" if len(drawn) == len(loaded) else f"{len(drawn)} ties drawn at random, each equally likely"
    sheet = []
    for r in drawn:
        m = by_id[r["market_id"]]
        options = list(m.get("outcome_names") or [])
        others = [o for o in options if o != r["name"]]
        random.Random(str(r["market_id"])).shuffle(others)
        row = {"name": r["name"], "name_sits_in": r["role"], "market_id": r["market_id"], "market": m.get("title"),
               "some_other_options": others[:10], "options_in_all": len(options)}
        if r["entity"].startswith("wikidata:"):
            item = info.get(r["entity"].split(":", 1)[1]) or {}
            row.update(tie="a public item", item=item.get("label"), item_says=item.get("description"),
                       item_kind=item.get("kind") or r["kind"], public_id=r["entity"].split(":", 1)[1],
                       is_it_the_right_item="", note="")
        else:
            e = entities[r["entity"]]
            row.update(tie="our own entity", stated_kind=e["kind"], kept_apart_by=e["scope"],
                       is_it_one_real_thing="", is_the_kind_right="", is_the_scope_right="", note="")
        sheet.append(row)
    rng.shuffle(sheet)
    for i, row in enumerate(sheet, 1):
        row["row"] = i
    return summary, ties, sheet


def write_out(out_dir, summary, ties, sheet):
    out_dir = os.path.abspath(out_dir)
    repo = os.path.normpath(os.path.join(HERE, "..", "..", ".."))
    if os.path.commonpath([out_dir, repo]) == repo:
        sys.exit("REFUSED: OUT_DIR must be outside the repository, so no row can be committed by accident.")
    if os.path.exists(out_dir) and os.listdir(out_dir):
        sys.exit("REFUSED: OUT_DIR is not empty.")
    os.makedirs(out_dir, exist_ok=True)
    for name, rows in (("ties.jsonl", ties), ("sheet.jsonl", sheet)):
        with open(os.path.join(out_dir, name), "w") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
    json.dump(summary, open(os.path.join(out_dir, "summary.json"), "w"), indent=1, ensure_ascii=False)
    return out_dir


def read_set(path, want_sha=None, refuse_shas=()):
    raw = open(path, "rb").read()
    got = hashlib.sha256(raw).hexdigest()
    if want_sha and got != want_sha:
        sys.exit("REFUSED: the file is not the one named (its hash differs).")
    if got in refuse_shas:
        sys.exit("REFUSED: this command does not read that set.")
    return json.loads(raw)["markets"], got


def manifest_sha(name, manifest_path=None):
    return json.load(open(manifest_path or os.path.join(EVALS, "cu_datasets_manifest.json")))["files"][name]["sha256"]


def cmd_freeze():
    if os.path.exists(RECEIPT):
        sys.exit("REFUSED: the shot has been taken (a receipt exists). The freeze is history now.")
    json.dump({"frozen_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "git_head_when_frozen": git_head(),
               "sheet_rows": SHEET_ROWS, "bar": BAR, "seed": SEED, "inputs": frozen_inputs()},
              open(FREEZE, "w"), indent=1, sort_keys=True)
    print(f"frozen: {len(frozen_inputs())} files. Commit SEALED-300-FREEZE.json; any later change to one of them refuses the shot.")


def check_freeze(freeze_path=FREEZE):
    if not os.path.exists(freeze_path):
        sys.exit("REFUSED: no freeze file. The author runs `freeze` once the rules stop changing, and commits it.")
    frozen = json.load(open(freeze_path))
    now = frozen_inputs()
    changed = sorted(p for p in set(frozen["inputs"]) | set(now) if frozen["inputs"].get(p) != now.get(p))
    if changed:
        sys.exit("REFUSED: these files differ from the freeze: " + ", ".join(changed[:8]) + (" …" if len(changed) > 8 else ""))
    if (frozen["sheet_rows"], frozen["bar"], frozen["seed"]) != (SHEET_ROWS, BAR, SEED):
        sys.exit("REFUSED: the sheet size, the bar or the seed differs from the freeze.")
    return frozen


def cmd_sealed(argv, set_path=None, manifest_path=None, freeze_path=FREEZE, receipt_path=RECEIPT, summary_path=SUMMARY):
    # Every refusal below comes before the set is opened.
    if "--runner" not in argv or "--i-am-not-the-author" not in argv:
        sys.exit("REFUSED: name the runner (--runner NAME) and state --i-am-not-the-author.")
    runner = argv[argv.index("--runner") + 1]
    if any(a in runner.lower() for a in AUTHOR):
        sys.exit("REFUSED: the author of the rules does not take the shot.")
    if os.path.exists(receipt_path):
        sys.exit("REFUSED: the shot has been taken (a receipt exists). It is taken once.")
    frozen = check_freeze(freeze_path)
    out_dir = argv[-1]
    markets, got = read_set(set_path or os.path.join(EVALS, "cu_sealed_300_v1.json"),
                            want_sha=manifest_sha("cu_sealed_300_v1.json", manifest_path))
    summary, ties, sheet = measure(markets, "sealed")
    out_dir = write_out(out_dir, summary, ties, sheet)
    receipt = {"taken_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "runner": runner,
               "set_sha256": got, "git_head": git_head(), "frozen_at_utc": frozen["frozen_at_utc"],
               "inputs_sha256": hashlib.sha256(json.dumps(frozen["inputs"], sort_keys=True).encode()).hexdigest(),
               "sheet_sha256": sha(os.path.join(out_dir, "sheet.jsonl")), "ties_sha256": sha(os.path.join(out_dir, "ties.jsonl")),
               "sheet_rows": len(sheet), "bar": BAR}
    json.dump(receipt, open(receipt_path, "w"), indent=1, sort_keys=True)
    json.dump(summary, open(summary_path, "w"), indent=1, ensure_ascii=False)
    print(json.dumps(summary, indent=1, ensure_ascii=False))
    print(f"\nThe shot is taken. Rows are in {out_dir} and stay there. Commit SEALED-300-RECEIPT.json and SEALED-300-SUMMARY.json.")


def cmd_trial(label, set_path, out_dir, want_sha=None):
    sealed_sha = manifest_sha("cu_sealed_300_v1.json")
    markets, _ = read_set(set_path, want_sha=want_sha, refuse_shas=(sealed_sha,))
    summary, ties, sheet = measure(markets, label)
    out_dir = write_out(out_dir, summary, ties, sheet)
    print(json.dumps(summary, indent=1, ensure_ascii=False))
    print(f"\n{label}: rows are in {out_dir}. No receipt is written for a trial.")


ASKED = {"a public item": ("is_it_the_right_item",),
         "our own entity": ("is_it_one_real_thing", "is_the_kind_right", "is_the_scope_right")}


def score(sheet, answers, bar=BAR):
    """-> counts. A row is right when every question it asks is 'yes', wrong when any is 'no'."""
    by_row = {a["row"]: a for a in answers}
    out = collections.Counter()
    for r in sheet:
        a = by_row.get(r["row"])
        if a is None:
            out["not answered"] += 1
            continue
        got = [str(a.get(q, "")).strip().lower() for q in ASKED[r["tie"]]]
        verdict = "wrong" if "no" in got else ("right" if all(g == "yes" for g in got) else "cannot tell")
        out[verdict] += 1
        out[f"{r['tie']}: {verdict}"] += 1
    graded = out["right"] + out["wrong"] + out["cannot tell"]
    result = dict(out)
    result.update(rows=len(sheet), graded=graded,
                  allowed_wrong=int(len(sheet) * (1 - bar) + 1e-9),
                  share_right=round(out["right"] / graded, 4) if graded else None)
    # "cannot tell" is not right: the bar is on rows shown right, of all rows on the sheet
    result["passes"] = bool(graded == len(sheet) and out["right"] >= len(sheet) - result["allowed_wrong"])
    return result


def cmd_score(out_dir, answers_path):
    rows = lambda p: [json.loads(l) for l in open(p) if l.strip()]
    result = score(rows(os.path.join(out_dir, "sheet.jsonl")), rows(answers_path))
    json.dump(result, open(os.path.join(out_dir, "score.json"), "w"), indent=1)
    print(json.dumps(result, indent=1))


def main(argv):
    if len(argv) < 2:
        sys.exit(__doc__)
    cmd = argv[1]
    if cmd == "freeze":
        cmd_freeze()
    elif cmd == "rehearse":
        lk = load("link")
        cmd_trial("practice", os.path.join(EVALS, "cu_dev_200_v1.json"), argv[2], want_sha=lk.PRACTICE_SHA)
    elif cmd == "synthetic":
        cmd_trial("synthetic", argv[2], argv[3])
    elif cmd == "sealed":
        cmd_sealed(argv)
    elif cmd == "score":
        cmd_score(argv[2], argv[3])
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv)
