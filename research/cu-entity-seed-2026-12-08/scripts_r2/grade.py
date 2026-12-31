#!/usr/bin/env python3
"""THE CHECK — draw 300 links (200 sure, 100 unsure), grade them against the
Wikidata page itself (a fresh Special:EntityData read, never the resolver's
search/SPARQL caches), and report link precision and per-fact precision.

  draw   --round R --seed S   population = distinct (name, item, field, status) links
  fetch  --round R            fresh page reads + blind worksheets for link judging
  facts  --round R            each stored fact checked against the fresh page JSON
  merge  --round R            verdicts + fact checks -> sample_300.csv + summary
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import random
import sys
import urllib.parse
import urllib.request
from collections import Counter, defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import wd  # noqa: E402

OUT = os.path.join(wd.WORK, "out")


def rdir(r):
    d = os.path.join(OUT, f"grade_r{r}")
    os.makedirs(d, exist_ok=True)
    return d


def draw(r, seed, n_sure=200, n_unsure=100):
    links = [json.loads(ln) for ln in open(os.path.join(OUT, "links.jsonl"))]
    markets = {json.loads(ln)["market_id"]: json.loads(ln) for ln in open(os.path.join(OUT, "markets.jsonl"))}
    prior = set()
    for pr in range(1, r):
        p = os.path.join(OUT, f"grade_r{pr}", "sample.json")
        if os.path.exists(p):
            for s in json.load(open(p)):
                prior.add((s["norm"], s["qid"], s["category"]))
    pop = defaultdict(list)
    for ln in links:
        if ln["status"] not in ("sure", "unsure"):
            continue
        key = (ln["norm"], ln["qid"], ln.get("category") or "", ln["status"])
        pop[key].append(ln)
    keys = {"sure": [], "unsure": []}
    for k in sorted(pop):
        if (k[0], k[1], k[2]) in prior:
            continue
        keys[k[3]].append(k)
    rng = random.Random(seed)
    pick = rng.sample(keys["sure"], min(n_sure, len(keys["sure"]))) + rng.sample(keys["unsure"], min(n_unsure, len(keys["unsure"])))
    sample = []
    for k in pick:
        ex = rng.choice(pop[k])
        m = markets[ex["market_id"]]
        sample.append({"norm": k[0], "qid": k[1], "category": k[2], "status": k[3],
                       "markets_with_this_link": len({x["market_id"] for x in pop[k]}),
                       "market_id": ex["market_id"], "market_name": m["name"],
                       "options": m["options"][:8], "surface": ex["surface"], "rule": ex["rule"],
                       "resolver_label": ex.get("label"), "kind": ex.get("kind"),
                       "why_not_sure": ex.get("reasons")})
    json.dump(sample, open(os.path.join(rdir(r), "sample.json"), "w"), indent=1)
    print(f"population: sure={len(keys['sure'])} unsure={len(keys['unsure'])}; drew {len(sample)} (seed {seed})")


def labels_for(ids):
    """English labels via wbgetentities, cached under its own grade namespace."""
    out = {}
    ids = sorted({i for i in ids if i and i.startswith("Q")})
    for i in range(0, len(ids), 50):
        b = ids[i:i + 50]
        params = urllib.parse.urlencode({"action": "wbgetentities", "ids": "|".join(b), "props": "labels",
                                         "languages": "en", "format": "json"})

        def fetch():
            req = urllib.request.Request(f"{wd.API}?{params}", headers={"User-Agent": wd.UA})
            return wd._rate_limited_call(req, 60)

        data = wd._cached(GRADE_TAG + "_labels", params, fetch)
        for q, e in data.get("entities", {}).items():
            out[q] = (e.get("labels", {}).get("en") or {}).get("value")
    return out


def claims(ent, pid):
    """Non-deprecated values of `pid` on the page, in page order."""
    out = []
    for st in ent.get("claims", {}).get(pid, []):
        if st.get("rank") == "deprecated":
            continue
        dv = st.get("mainsnak", {}).get("datavalue", {})
        v = dv.get("value")
        if isinstance(v, dict) and "id" in v:
            out.append((v["id"], st))
        elif isinstance(v, dict) and "time" in v:
            out.append((v["time"], st))
        elif isinstance(v, dict) and "amount" in v:
            out.append(((v["amount"], v.get("unit", "")), st))
        elif v is not None:
            out.append((v, st))
    return out


GRADE_TAG = os.environ.get("CU_GRADE_TAG", "grade")


def page(qid):
    d = wd.entity_json(qid, tag=GRADE_TAG)   # round 2 uses its own tag: a fresh read, never round 1's
    ents = d.get("entities", {})
    if qid in ents:
        return ents[qid]
    return next(iter(ents.values())) if ents else {}  # redirects land under the target id


CARD_PIDS = [("P31", "instance of"), ("P106", "occupation"), ("P641", "sport"), ("P118", "league"),
             ("P54", "member of sports team"), ("P17", "country"), ("P27", "citizenship"),
             ("P19", "place of birth"), ("P569", "born"), ("P570", "died"), ("P571", "inception"),
             ("P576", "dissolved"), ("P159", "headquarters"), ("P131", "located in"),
             ("P577", "published"), ("P57", "director"), ("P50", "author"), ("P175", "performer"),
             ("P161", "cast")]


def fetch(r):
    sample = json.load(open(os.path.join(rdir(r), "sample.json")))
    pages = {}
    for s in sample:
        pages[s["qid"]] = page(s["qid"])
    want = set()
    for e in pages.values():
        for pid, _ in CARD_PIDS:
            for v, _st in claims(e, pid)[:6]:
                if isinstance(v, str) and v.startswith("Q"):
                    want.add(v)
    lab = labels_for(want)
    rows = []
    for i, s in enumerate(sample):
        e = pages[s["qid"]]
        card = {"label": (e.get("labels", {}).get("en") or {}).get("value"),
                "description": (e.get("descriptions", {}).get("en") or {}).get("value"),
                "aliases": [a["value"] for a in e.get("aliases", {}).get("en", [])][:8],
                "enwiki": (e.get("sitelinks", {}).get("enwiki") or {}).get("title"),
                "sitelinks": len(e.get("sitelinks", {}))}
        for pid, name in CARD_PIDS:
            vals = []
            for v, _st in claims(e, pid)[:6]:
                if isinstance(v, str) and v.startswith("Q"):
                    vals.append(lab.get(v) or v)
                elif isinstance(v, str):
                    vals.append(v[1:11] if v.startswith("+") else v)
            if vals:
                card[name] = vals
        rows.append({"row": None, "qid": s["qid"], "market": s["market_name"], "options": s["options"],
                     "field": s["category"], "name_in_market": s["surface"], "page": card})
    rng = random.Random(1000 + r)
    order = list(range(len(rows)))
    rng.shuffle(order)
    key = {}
    for n, idx in enumerate(order, 1):
        rows[idx]["row"] = n
        key[n] = idx
    json.dump(key, open(os.path.join(rdir(r), "row_key.json"), "w"))
    shuffled = [rows[key[n]] for n in sorted(key)]
    size = -(-len(shuffled) // 3)
    for part in range(3):
        chunk = shuffled[part * size:(part + 1) * size]
        with open(os.path.join(rdir(r), f"sheet_{part+1}.jsonl"), "w") as f:
            for row in chunk:
                f.write(json.dumps({k: v for k, v in row.items() if k != "qid"} | {"wikidata_id": row["qid"]}, ensure_ascii=False) + "\n")
    print(f"fetched {len(pages)} pages, wrote 3 blind sheets in {rdir(r)}")


# ------------------------------------------------------------- fact checks
UNIT_CM = {"http://www.wikidata.org/entity/Q11573": 100.0, "http://www.wikidata.org/entity/Q174728": 1.0,
           "http://www.wikidata.org/entity/Q3710": 30.48, "http://www.wikidata.org/entity/Q218593": 2.54}


def reachable(start, target, hops=5, cap=15):
    """Is `target` the start or reachable from it via P131 on the pages themselves?"""
    if start == target:
        return True
    frontier, seen, n = [start], {start}, 0
    for _ in range(hops):
        nxt = []
        for x in frontier:
            if n >= cap:
                return False
            n += 1
            for v, _st in claims(page(x), "P131"):
                if v == target:
                    return True
                if v not in seen:
                    seen.add(v)
                    nxt.append(v)
        frontier = nxt
    return False


def check_item(qid, f):
    e = page(qid)
    res = []

    def ids(pid):
        return {v for v, _ in claims(e, pid) if isinstance(v, str)}

    for k, val in f.items():
        items = val if isinstance(val, list) else [val]
        for it in items:
            ok, note = None, ""
            pid = it.get("pid")
            if k in ("type", "country", "educated_at", "occupation", "headquarters", "league", "creators") or k == "birthplace":
                ok = it["id"] in ids(pid)
            elif k == "date_of_birth":
                n = len(it["value"])   # 4, 7 or 10 characters: the stored precision
                ok = any(isinstance(v, str) and v.lstrip("+")[:n] == it["value"][:n] for v, _ in claims(e, "P569"))
            elif k == "height_cm":
                ok = False
                for v, _ in claims(e, "P2048"):
                    if isinstance(v, tuple):
                        amt, unit = v
                        if unit in UNIT_CM and abs(float(amt) * UNIT_CM[unit] - it["value"]) <= 0.6:
                            ok = True
            elif k == "current_team":
                sts = [st for v, st in claims(e, "P54") if v == it["id"]]
                # ended = an end time (P582) with a value or "unknown value"; "no value" says it has not ended
                ok = any(not any(q.get("snaktype") in ("value", "somevalue") for q in st.get("qualifiers", {}).get("P582", []))
                         for st in sts)
            elif k == "current_league":
                team = f.get("current_team", {}).get("id")
                ok = bool(team) and it["id"] in {v for v, _ in claims(page(team), "P118")}
            elif k in ("birthplace_city", "birthplace_state"):
                bp = f.get("birthplace", {}).get("id")
                ok = bool(bp) and reachable(bp, it["id"])
            elif k in ("headquarters_city", "headquarters_state"):
                hq = (f.get("headquarters") or [{}])[0].get("id")
                ok = bool(hq) and reachable(hq, it["id"])
            elif k in ("in_city", "in_state"):
                ok = reachable(qid, it["id"])
            elif k == "year":
                yrs = sorted(int(v.lstrip("+")[:4]) for v, _ in claims(e, "P577") if isinstance(v, str) and v.lstrip("+")[:4].isdigit())
                ok = bool(yrs) and yrs[0] == it["value"]
            elif k == "main_cast":
                order = [v for v, _ in claims(e, "P161")]
                ok = it["id"] in order[:8]
            else:
                note = "unchecked kind"
            res.append({"fact": k, "pid": pid, "value": it.get("id", it.get("value")), "ok": ok, "note": note})
    return res


def facts_check(r):
    sample = json.load(open(os.path.join(rdir(r), "sample.json")))
    facts = json.load(open(os.path.join(OUT, "facts.json")))
    out = {}
    for s in sample:
        out[s["qid"]] = check_item(s["qid"], facts.get(s["qid"], {}))
    json.dump(out, open(os.path.join(rdir(r), "fact_checks.json"), "w"), indent=1)
    tot, good = Counter(), Counter()
    for res in out.values():
        for x in res:
            if x["ok"] is None:
                continue
            tot[x["fact"]] += 1
            good[x["fact"]] += bool(x["ok"])
    for k in sorted(tot):
        print(f"{k:22s} {good[k]}/{tot[k]} = {good[k]/tot[k]:.3f}")


def merge(r):
    d = rdir(r)
    sample = json.load(open(os.path.join(d, "sample.json")))
    key = {int(k): v for k, v in json.load(open(os.path.join(d, "row_key.json"))).items()}
    verdict = {}
    for part in range(1, 4):
        p = os.path.join(d, f"verdicts_{part}.csv")
        for row in csv.DictReader(open(p)):
            verdict[int(row["row"])] = (row["verdict"].strip().lower(), row.get("note", "").strip())
    fc = json.load(open(os.path.join(d, "fact_checks.json")))
    rows = []
    for n in sorted(key):
        s = sample[key[n]]
        v, note = verdict.get(n, ("missing", ""))
        checks = fc.get(s["qid"], [])
        bad = [f"{x['fact']}({x['pid']})={x['value']}" for x in checks if x["ok"] is False]
        rows.append({"row": n, "status": s["status"], "market_id": s["market_id"], "market_name": s["market_name"],
                     "field": s["category"], "name_in_market": s["surface"], "rule": s["rule"],
                     "wikidata_id": s["qid"], "wikidata_label": s["resolver_label"], "kind": s["kind"],
                     "markets_with_this_link": s["markets_with_this_link"],
                     "link_grade": v, "grade_note": note,
                     "facts_checked": sum(1 for x in checks if x["ok"] is not None),
                     "facts_correct": sum(1 for x in checks if x["ok"] is True),
                     "fact_errors": "; ".join(bad), "why_not_sure": "; ".join(s.get("why_not_sure") or [])})
    with open(os.path.join(d, "sample_300.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    summ = {}
    for st in ("sure", "unsure"):
        rs = [x for x in rows if x["status"] == st]
        c = sum(1 for x in rs if x["link_grade"] == "correct")
        wr = sum(1 for x in rs if x["link_grade"] == "wrong")
        un = sum(1 for x in rs if x["link_grade"] not in ("correct", "wrong"))
        wt = sum(x["markets_with_this_link"] for x in rs)
        wc = sum(x["markets_with_this_link"] for x in rs if x["link_grade"] == "correct")
        summ[st] = {"n": len(rs), "correct": c, "wrong": wr, "unclear": un,
                    "precision_strict": round(c / max(len(rs), 1), 4),
                    "precision_excl_unclear": round(c / max(c + wr, 1), 4),
                    "market_weighted_precision_strict": round(wc / max(wt, 1), 4)}
    tot, good, tot_e2e, good_e2e = Counter(), Counter(), Counter(), Counter()
    for n in sorted(key):
        s = sample[key[n]]
        v = verdict.get(n, ("missing", ""))[0]
        for x in fc.get(s["qid"], []):
            if x["ok"] is None:
                continue
            tot[x["fact"]] += 1
            good[x["fact"]] += bool(x["ok"])
            tot_e2e[x["fact"]] += 1
            good_e2e[x["fact"]] += bool(x["ok"]) and v == "correct"
    tot_s, good_s = Counter(), Counter()
    for n in sorted(key):
        s = sample[key[n]]
        if s["status"] != "sure":
            continue
        v = verdict.get(n, ("missing", ""))[0]
        for x in fc.get(s["qid"], []):
            if x["ok"] is None:
                continue
            tot_s[x["fact"]] += 1
            good_s[x["fact"]] += bool(x["ok"]) and v == "correct"
    summ["facts_end_to_end_sure"] = {k: {"checked": tot_s[k], "correct": good_s[k], "precision": round(good_s[k] / tot_s[k], 4)} for k in sorted(tot_s)}
    summ["facts_vs_page"] = {k: {"checked": tot[k], "correct": good[k], "precision": round(good[k] / tot[k], 4)} for k in sorted(tot)}
    summ["facts_end_to_end"] = {k: {"checked": tot_e2e[k], "correct": good_e2e[k], "precision": round(good_e2e[k] / tot_e2e[k], 4)} for k in sorted(tot_e2e)}
    json.dump(summ, open(os.path.join(d, "summary.json"), "w"), indent=1)
    print(json.dumps({k: v for k, v in summ.items() if k in ("sure", "unsure")}, indent=1))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["draw", "fetch", "facts", "merge"])
    ap.add_argument("--round", type=int, default=1)
    ap.add_argument("--seed", type=int, default=20261208)
    ap.add_argument("--n-sure", type=int, default=200)
    ap.add_argument("--n-unsure", type=int, default=100)
    a = ap.parse_args()
    {"draw": lambda: draw(a.round, a.seed, a.n_sure, a.n_unsure), "fetch": lambda: fetch(a.round),
     "facts": lambda: facts_check(a.round), "merge": lambda: merge(a.round)}[a.cmd]()


if __name__ == "__main__":
    main()
