#!/usr/bin/env python3
"""Rate-limited, one-at-a-time fetcher for Bain Luck's PUBLIC API (no credentials).

Rules from the brief (#13897 research run, 2026-12-08):
  * at most 6 requests a minute, one at a time  -> >= 10.5 s between requests,
    enforced across processes by a lock file + a last-request stamp on disk;
  * stop on ANY error and say where it stopped   -> logs/api_stop.txt + exit 2;
  * keep the raw pages on disk so nothing is fetched twice -> skip if file exists.

Modes:
  browse   page GET /api/futures/browse?sort=soonest&limit=200 newest-offset-last:
           offset 0 first (for `total`), then from the last page backwards with a
           10-item overlap, then offset 0 again (catches front removals).
  detail   GET /api/futures/{id} for ids listed (one per line) in a file.
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import sys
import time
import urllib.error
import urllib.request

BASE = "https://api.bainluck.com"
UA = ("BainLuck-CU-entity-seed-research/0.1 (one-off research run for issue #13897; "
      "contact: github.com/alexander-bain/bainluck)")
MIN_GAP_S = 10.5
WORK = os.path.expanduser("~/.bainluck/cu-entity-seed-2026-12-08")
RAW = os.path.join(WORK, "raw", "api")
LOGS = os.path.join(WORK, "logs")
STAMP = os.path.join(LOGS, "api_last_request.txt")
LOCK = os.path.join(LOGS, "api.lock")
STOP = os.path.join(LOGS, "api_stop.txt")
REQLOG = os.path.join(LOGS, "api_requests.log")


def _wait_turn() -> None:
    try:
        with open(STAMP) as f:
            last = float(f.read().strip() or 0)
    except FileNotFoundError:
        last = 0.0
    gap = time.time() - last
    if gap < MIN_GAP_S:
        time.sleep(MIN_GAP_S - gap)


def _stamp() -> None:
    with open(STAMP, "w") as f:
        f.write(f"{time.time():.3f}")


def fetch(path: str, out_file: str) -> dict:
    """GET BASE+path once, save raw body to out_file, return parsed JSON. Raises on error."""
    if os.path.exists(out_file):
        with open(out_file) as f:
            return json.load(f)
    _wait_turn()
    url = BASE + path
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    t0 = time.time()
    status, body = None, b""
    _stamp()  # stamp BEFORE the call so a hang still counts against the budget
    try:
        with urllib.request.urlopen(req, timeout=90) as resp:
            status = resp.status
            body = resp.read()
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"HTTP {e.code} for {url}") from e
    except Exception as e:  # network, timeout
        raise RuntimeError(f"{type(e).__name__}: {e} for {url}") from e
    finally:
        _stamp()
    dt = time.time() - t0
    with open(REQLOG, "a") as f:
        f.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S%z')}\t{status}\t{dt:.2f}s\t{len(body)}B\t{path}\n")
    if status != 200:
        raise RuntimeError(f"HTTP {status} for {url}")
    data = json.loads(body)  # raises on bad JSON -> stop
    tmp = out_file + ".part"
    with open(tmp, "wb") as f:
        f.write(body)
    os.replace(tmp, out_file)
    return data


def browse(limit: int, step: int) -> None:
    first = fetch(f"/api/futures/browse?sort=soonest&limit={limit}&offset=0",
                  os.path.join(RAW, "browse_soonest_o000000.json"))
    total = int(first["total"])
    print(f"total={total}", flush=True)
    last = max(0, ((total - 1) // step) * step)
    offsets = list(range(last, 0, -step))
    for i, off in enumerate(offsets):
        d = fetch(f"/api/futures/browse?sort=soonest&limit={limit}&offset={off}",
                  os.path.join(RAW, f"browse_soonest_o{off:06d}.json"))
        print(f"[{i+1}/{len(offsets)}] offset={off} items={len(d.get('items', []))} total={d.get('total')}", flush=True)
    fetch(f"/api/futures/browse?sort=soonest&limit={limit}&offset=0",
          os.path.join(RAW, "browse_soonest_o000000_final.json"))
    print("browse sweep complete", flush=True)


def detail(ids_file: str) -> None:
    with open(ids_file) as f:
        ids = [ln.strip() for ln in f if ln.strip()]
    for i, mid in enumerate(ids):
        if not mid.isdigit():
            raise RuntimeError(f"bad id {mid!r}")
        fetch(f"/api/futures/{mid}", os.path.join(RAW, f"detail_{mid}.json"))
        print(f"[{i+1}/{len(ids)}] detail {mid}", flush=True)
    print("detail fetch complete", flush=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["browse", "detail"])
    ap.add_argument("--limit", type=int, default=200)
    ap.add_argument("--step", type=int, default=190)
    ap.add_argument("--ids-file")
    a = ap.parse_args()
    os.makedirs(RAW, exist_ok=True)
    os.makedirs(LOGS, exist_ok=True)
    lockf = open(LOCK, "w")
    try:
        fcntl.flock(lockf, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print("another api_fetch is running; refusing to run two at once", file=sys.stderr)
        return 3
    try:
        if a.mode == "browse":
            browse(a.limit, a.step)
        else:
            detail(a.ids_file)
    except Exception as e:
        msg = f"{time.strftime('%Y-%m-%dT%H:%M:%S%z')} STOPPED: {e}\n"
        with open(STOP, "a") as f:
            f.write(msg)
        print(msg, file=sys.stderr, flush=True)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
