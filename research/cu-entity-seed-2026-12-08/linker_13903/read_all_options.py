#!/usr/bin/env python3
"""#13903: read EVERY option of the markets the Dec 8 run saw only the first three of.

Research only. It reads Bain Luck's PUBLIC API with no credentials, writes nothing to the
product, and keeps its pages outside the repository (~/.bainluck/cu-13903-all-options).

Why: the Dec 8 catalog was built from /api/futures/browse, which serves at most three
options a market. On its 29,040 markets that left 98,898 option names unread, on 7,398
markets. GET /api/futures/{id} returns them all.

Rules, the same as the Dec 8 run's fetcher (scripts_r2/api_fetch.py, whose `fetch` this uses,
so the two share one clock and can never add up to more than the limit):
  * at most 6 requests a minute, one at a time (10.5 s apart, enforced on disk);
  * every raw page is kept, so nothing is fetched twice and a stopped run picks up where it was;
  * a 404 is a result (the market has gone since Dec 8): it is written down and the run goes on;
  * ANY other failure stops the run and says where (logs/stop.txt, exit code 2);
  * a file named PAUSE in the work folder stops it cleanly before the next request.

The sealed set stays untouched. Its markets are skipped: this script opens the sealed file
for one thing only, the market ids to leave out. It keeps nothing else from it, prints only how
many it skipped, and refuses to run if it cannot build that list.

  python3 -I read_all_options.py plan              no network: what would be read, and how long
  python3 -I read_all_options.py run [--limit N]   read (N markets at most), then write the rows
  python3 -I read_all_options.py collect           no network: rebuild the rows from kept pages
"""
from __future__ import annotations

import fcntl, gzip, hashlib, importlib.util, json, os, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
SEED = os.path.join(HERE, "..")
EVALS = os.path.join(HERE, "..", "..", "..", "backend", "data", "evals")
WORK = os.path.expanduser("~/.bainluck/cu-13903-all-options")
RAW = os.path.join(WORK, "raw")
LOGS = os.path.join(WORK, "logs")
OUT = os.path.join(WORK, "out", "markets_all_options.jsonl")
GONE_RUN_LIMIT = 25   # this many 404s in a row is not "markets closed", it is something wrong

spec = importlib.util.spec_from_file_location("api_fetch_r2", os.path.join(SEED, "scripts_r2", "api_fetch.py"))
api = importlib.util.module_from_spec(spec); spec.loader.exec_module(api)
api.UA = ("BainLuck-CU-all-options-research/0.1 (one-off research read for issue #13903; "
          "contact: github.com/alexander-bain/bainluck)")


def ids_to_leave_out() -> set[int]:
    """The sealed set's market ids, and nothing else from it."""
    manifest = json.load(open(os.path.join(EVALS, "cu_datasets_manifest.json")))
    entry = manifest["files"]["cu_sealed_300_v1.json"]
    raw = open(os.path.join(EVALS, "cu_sealed_300_v1.json"), "rb").read()
    if hashlib.sha256(raw).hexdigest() != entry["sha256"]:
        sys.exit("REFUSED: the sealed file is not the one the manifest names, so its markets cannot be skipped safely.")
    ids = {int(m["market_id"]) for m in json.loads(raw)["markets"]}
    if len(ids) != entry["count"]:
        sys.exit("REFUSED: the sealed id list is not complete.")
    return ids


def worklist():
    cut, total_missing = [], 0
    with gzip.open(os.path.join(SEED, "markets_r2.jsonl.gz"), "rt") as f:
        for line in f:
            if not line.strip():
                continue
            m = json.loads(line)
            have, count = len(m.get("options") or []), m.get("outcome_count") or 0
            if count > have:
                cut.append(m)
                total_missing += count - have
    skip = ids_to_leave_out()
    todo = [m for m in cut if int(m["market_id"]) not in skip]
    todo.sort(key=lambda m: -((m.get("outcome_count") or 0) - len(m.get("options") or [])))  # most unread names first
    return cut, todo, len(cut) - len(todo), total_missing


def page_path(mid) -> str:
    return os.path.join(RAW, f"detail_{int(mid)}.json")


def gone_path(mid) -> str:
    return os.path.join(RAW, f"gone_{int(mid)}.txt")


def row_from(seed_row: dict, page: dict) -> dict:
    names = [o.get("name") for o in (page.get("outcomes") or []) if (o.get("name") or "").strip()]
    reported = page.get("outcome_count")
    return {
        "market_id": seed_row["market_id"],
        "name": page.get("name") or seed_row.get("name"),
        "category": page.get("llm_sport_category") or page.get("category") or seed_row.get("category"),
        "source": page.get("source") or seed_row.get("source"),
        "resolution_date": page.get("resolution_date") or seed_row.get("resolution_date"),
        "options": names,
        "options_complete": reported is None or len(names) >= reported,
        "outcome_count": reported if reported is not None else len(names),
        "year_hint": seed_row.get("year_hint"),
        "status": page.get("status"),
        "fetched_from": "api/detail",
    }


def collect(todo) -> dict:
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    n = gone = short = names = 0
    tmp = OUT + ".part"
    with open(tmp, "w") as f:
        for m in todo:
            if os.path.exists(gone_path(m["market_id"])):
                gone += 1
                continue
            p = page_path(m["market_id"])
            if not os.path.exists(p):
                continue
            row = row_from(m, json.load(open(p)))
            n += 1; names += len(row["options"]); short += 0 if row["options_complete"] else 1
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    os.replace(tmp, OUT)
    return {"markets read": n, "markets gone since Dec 8": gone, "option names held": names,
            "markets whose page held fewer options than it reported": short,
            "markets still to read": len(todo) - n - gone}


def main() -> int:
    mode = sys.argv[1] if len(sys.argv) > 1 else "plan"
    if mode not in ("plan", "run", "collect"):
        print(__doc__); return 1
    cut, todo, skipped, missing = worklist()
    done = sum(1 for m in todo if os.path.exists(page_path(m["market_id"])) or os.path.exists(gone_path(m["market_id"])))
    left = len(todo) - done
    print(f"{len(cut):6d}  markets the Dec 8 run read only in part ({missing} option names unread)")
    print(f"{skipped:6d}  of them left out because they are in the sealed set")
    print(f"{done:6d}  already read (pages kept)")
    print(f"{left:6d}  still to read: about {left * api.MIN_GAP_S / 3600:.1f} hours at 6 requests a minute")
    if mode == "plan":
        return 0
    if mode == "collect":
        print(json.dumps(collect(todo), indent=1)); return 0

    limit = int(sys.argv[sys.argv.index("--limit") + 1]) if "--limit" in sys.argv else None
    for d in (RAW, LOGS, api.LOGS):
        os.makedirs(d, exist_ok=True)
    lockf = open(api.LOCK, "w")
    try:
        fcntl.flock(lockf, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print("another research fetch is running; refusing to run two at once", file=sys.stderr)
        return 3
    fetched = gone_in_a_row = 0
    try:
        for m in todo:
            mid = int(m["market_id"])
            if os.path.exists(page_path(mid)) or os.path.exists(gone_path(mid)):
                continue
            if limit is not None and fetched >= limit:
                break
            if os.path.exists(os.path.join(WORK, "PAUSE")):
                print("PAUSE file found: stopping before the next request", flush=True)
                break
            try:
                api.fetch(f"/api/futures/{mid}", page_path(mid))
                gone_in_a_row = 0
            except RuntimeError as e:
                if not str(e).startswith("HTTP 404 "):
                    raise
                with open(gone_path(mid), "w") as f:
                    f.write(time.strftime("%Y-%m-%dT%H:%M:%S%z") + "\n")
                gone_in_a_row += 1
                if gone_in_a_row >= GONE_RUN_LIMIT:
                    raise RuntimeError(f"{GONE_RUN_LIMIT} markets in a row answered 404: that is not ordinary closing")
            fetched += 1
            print(f"[{fetched}] market {mid}", flush=True)
    except Exception as e:
        msg = f"{time.strftime('%Y-%m-%dT%H:%M:%S%z')} STOPPED: {e}\n"
        with open(os.path.join(LOGS, "stop.txt"), "a") as f:
            f.write(msg)
        print(msg, file=sys.stderr, flush=True)
        print(json.dumps(collect(todo), indent=1))
        return 2
    print(json.dumps(collect(todo), indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
