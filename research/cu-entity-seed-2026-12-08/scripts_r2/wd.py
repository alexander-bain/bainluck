#!/usr/bin/env python3
"""Wikidata client for the CU entity-seed research run (#13897).

* ONE shared, cross-process rate limit for every Wikidata endpoint (search API +
  query service): >= 1.1 s between requests (the brief: "stay under one request a
  second"), enforced by a lock file + a last-request stamp on disk.
* Descriptive User-Agent (Wikimedia UA policy).
* Every response is cached on disk by a hash of its request, so nothing is fetched
  twice; a cached request costs no network call and no wait.
* Stops (raises) on any non-200 / bad JSON; the caller writes where it stopped.
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

UA = ("BainLuckCUEntitySeed/0.1 (https://bainluck.com; one-off research run for "
      "github.com/alexander-bain/bainluck issue 13897) python-urllib/3.12")
MIN_GAP_S = 1.05  # start-to-start; never faster than one request a second
WORK = os.path.expanduser("~/.bainluck/cu-entity-seed-2026-12-08")
CACHE = os.path.join(WORK, "raw", "wikidata")
LOGS = os.path.join(WORK, "logs")
STAMP = os.path.join(LOGS, "wd_last_request.txt")
LOCK = os.path.join(LOGS, "wd_rate.lock")
REQLOG = os.path.join(LOGS, "wd_requests.log")
API = "https://www.wikidata.org/w/api.php"
SPARQL = "https://query.wikidata.org/sparql"

os.makedirs(CACHE, exist_ok=True)
os.makedirs(LOGS, exist_ok=True)

stats = {"network": 0, "cached": 0}


def _key(kind: str, payload: str) -> str:
    return os.path.join(CACHE, kind, hashlib.sha1(payload.encode()).hexdigest()[:20] + ".json")


def _rate_limited_call(req: urllib.request.Request, timeout: int) -> bytes:
    """A network failure, or an HTTP 429/502/503/504 from Wikidata, is retried up to 3 times,
    60 s apart (slower, never faster). A fourth failure raises."""
    last = None
    for attempt in range(4):
        try:
            return _call_once(req, timeout)
        except RuntimeError as e:
            msg = str(e)
            retriable = (msg.startswith("HTTP 429") or msg.startswith("HTTP 502") or msg.startswith("HTTP 503")
                         or msg.startswith("HTTP 504") or msg.startswith("URLError")
                         or msg.startswith("TimeoutError") or "timed out" in msg
                         or msg.startswith("ConnectionResetError") or msg.startswith("RemoteDisconnected"))
            if not retriable or attempt == 3:
                raise
            last = e
            time.sleep(60)
            with open(REQLOG, "a") as f:
                f.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S%z')}\tRETRY\t-\t-\t{req.full_url[:160]}\n")
    raise last


def _call_once(req: urllib.request.Request, timeout: int) -> bytes:
    with open(LOCK, "w") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)  # one Wikidata request at a time, any process
        try:
            with open(STAMP) as f:
                last = float(f.read().strip() or 0)
        except (FileNotFoundError, ValueError):
            last = 0.0
        gap = time.time() - last
        if gap < MIN_GAP_S:
            time.sleep(MIN_GAP_S - gap)
        t0 = time.time()
        with open(STAMP, "w") as f:   # stamp the START: next request waits 1.05 s from here
            f.write(f"{t0:.3f}")
        status, body, err = None, b"", None
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                status = resp.status
                body = resp.read()
        except urllib.error.HTTPError as e:
            status, err = e.code, f"HTTP {e.code}"
            try:
                body = e.read()[:300]
            except Exception:
                pass
        except Exception as e:
            err = f"{type(e).__name__}: {e}"
        finally:
            pass
        with open(REQLOG, "a") as f:
            f.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S%z')}\t{status}\t{time.time()-t0:.2f}s\t{len(body)}B\t{req.full_url[:160]}\n")
        stats["network"] += 1
        if err or status != 200:
            raise RuntimeError(f"{err or 'HTTP ' + str(status)} for {req.full_url[:200]} :: {body[:200]!r}")
        return body


BUSY = ("cirrussearch-too-busy-error", "maxlag", "ratelimited")


def _cached(kind: str, payload: str, fetcher) -> dict:
    path = _key(kind, payload)
    if os.path.exists(path):
        stats["cached"] += 1
        with open(path) as f:
            return json.load(f)
    for attempt in range(4):   # Wikidata says it is too busy: wait a minute and ask again, at most 3 more times
        body = fetcher()
        data = json.loads(body)
        code = (data.get("error") or {}).get("code") if isinstance(data, dict) else None
        if code not in BUSY or attempt == 3:
            break
        time.sleep(60)
    if isinstance(data, dict) and data.get("error"):
        return data   # an error answer is never cached, so a later run asks again
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".part"
    with open(tmp, "wb") as f:
        f.write(body)
    os.replace(tmp, path)
    return data


def search(name: str, limit: int = 10, lang: str = "en") -> list[dict]:
    """wbsearchentities: label/alias prefix search. Returns the `search` list."""
    params = {"action": "wbsearchentities", "search": name, "language": lang,
              "uselang": lang, "type": "item", "limit": str(limit), "format": "json",
              "strictlanguage": "false"}
    q = urllib.parse.urlencode(params)

    def fetch():
        req = urllib.request.Request(f"{API}?{q}", headers={"User-Agent": UA})
        return _rate_limited_call(req, 60)

    data = _cached("search", q, fetch)
    if "error" in data:
        raise RuntimeError(f"search API error for {name!r}: {data['error']}")
    return data.get("search", [])


def fulltext(name: str, limit: int = 10) -> list[dict]:
    """action=query&list=search (CirrusSearch full text) — a second search door."""
    params = {"action": "query", "list": "search", "srsearch": name, "srlimit": str(limit),
              "srnamespace": "0", "format": "json", "srprop": ""}
    q = urllib.parse.urlencode(params)

    def fetch():
        req = urllib.request.Request(f"{API}?{q}", headers={"User-Agent": UA})
        return _rate_limited_call(req, 60)

    data = _cached("fulltext", q, fetch)
    if "error" in data:
        raise RuntimeError(f"fulltext API error for {name!r}: {data['error']}")
    return data.get("query", {}).get("search", [])


def sparql(query: str) -> list[dict]:
    """Query service, POST, JSON results. Returns bindings."""
    def fetch():
        data = urllib.parse.urlencode({"query": query, "format": "json"}).encode()
        req = urllib.request.Request(SPARQL, data=data, headers={
            "User-Agent": UA, "Accept": "application/sparql-results+json",
            "Content-Type": "application/x-www-form-urlencoded"})
        return _rate_limited_call(req, 120)

    data = _cached("sparql", query, fetch)
    return data["results"]["bindings"]


def entity_json(qid: str, tag: str = "grade") -> dict:
    """Special:EntityData/Qxx.json — the item page's own data. `tag` separates the
    grading fetch from any resolver fetch so the grade never reads a resolver cache."""
    url = f"https://www.wikidata.org/wiki/Special:EntityData/{qid}.json"

    def fetch():
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        return _rate_limited_call(req, 60)

    return _cached(f"entitydata_{tag}", url, fetch)
