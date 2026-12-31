#!/usr/bin/env python3
"""The worst namesake cases: decisions where two or more Wikidata items carry the
market's name exactly (label or alias) and are of a kind we keep.

severity = markets carrying the decision x closeness, where closeness =
min(1, sitelinks of the strongest exact rival / sitelinks of the chosen item).
Decisions the check graded wrong are listed first, whatever their severity."""
from __future__ import annotations

import csv
import json
import os
import sys
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from resolve import decision_key, load_mentions  # noqa: E402

WORK = os.path.expanduser("~/.bainluck/cu-entity-seed-2026-12-08")
OUT = os.path.join(WORK, "out")


def main(grade_dirs=()):
    markets, mentions = load_mentions()
    for mn in mentions:
        if mn["rule"] == "title_state":
            markets[mn["market_id"]]["country_hint"] = "Q30"
    count = defaultdict(set)
    example = {}
    for mn in mentions:
        k = decision_key(mn, markets[mn["market_id"]])
        count[k].add(mn["market_id"])
        example.setdefault(k, mn["market_id"])
    wrong = set()
    for d in grade_dirs:
        p = os.path.join(d, "sample_300.csv")
        if os.path.exists(p):
            for r in csv.DictReader(open(p)):
                if r["link_grade"] == "wrong":
                    from extract import norm as _n
                    wrong.add((_n(r["name_in_market"]), r["wikidata_id"], r["field"], r["status"]))
    rows = []
    for ln in open(os.path.join(OUT, "decisions.jsonl")):
        d = json.loads(ln)
        cons = d.get("considered") or []
        ex = [c for c in cons if c["exact"]]
        if len(ex) < 2:
            continue
        k = (d["norm"], d["category"], d["role"], d["title_state"], d["country_hint"], d["hosting"], d["rule"]) + tuple(d["key"])
        n = len(count.get(k, ()))
        chosen = d.get("qid")
        best_sl = max([c["sitelinks"] for c in ex if c["qid"] == chosen] or [0])
        rivals = sorted([c for c in ex if c["qid"] != chosen], key=lambda c: -c["sitelinks"])
        top_rival = rivals[0]["sitelinks"] if rivals else 0
        closeness = min(1.0, top_rival / max(best_sl, 1)) if chosen else 1.0
        why = []
        for c in rivals[:3]:
            if c["fit"] == "mismatch":
                why.append(f"{c['qid']} {c['label']} ({c['description'][:40]}; {c['sitelinks']} sl): field says no")
            elif c["defunct"]:
                why.append(f"{c['qid']} {c['label']} ({c['description'][:40]}; {c['sitelinks']} sl): dissolved/deceased")
            else:
                why.append(f"{c['qid']} {c['label']} ({c['description'][:40]}; {c['sitelinks']} sl): fewer sitelinks/no field evidence")
        flipped = bool(chosen) and any(c["sitelinks"] > best_sl for c in ex if c["qid"] != chosen)
        graded_wrong = (d["norm"], chosen, d["category"], d["status"]) in wrong if chosen else False
        rows.append({"name": d["norm"], "field": d["category"], "role": d["role"], "markets": n,
                     "status": d["status"], "chosen": chosen, "chosen_label": d.get("label"),
                     "chosen_desc": (d.get("description") or "")[:60], "chosen_sitelinks": best_sl,
                     "rivals": why, "closeness": round(closeness, 2), "field_flipped_popularity": flipped,
                     "graded_wrong": graded_wrong, "severity": round(n * closeness, 2),
                     "example_market": example.get(k), "reason": d.get("reason") or "; ".join(d.get("reasons") or [])})
    rows = [r for r in rows if r["chosen"]]   # linked decisions only: an unresolved generic word is not a namesake case
    best = {}
    for r in rows:   # one row per name and field (the most severe)
        k = (r["name"], r["field"])
        if k not in best or r["severity"] > best[k]["severity"]:
            best[k] = r
    rows = list(best.values())
    rows.sort(key=lambda r: (not (r["graded_wrong"] and r["status"] == "sure"), -r["severity"], -r["markets"]))
    json.dump(rows, open(os.path.join(OUT, "namesakes.json"), "w"), indent=1)
    print(f"namesake decisions: {len(rows)}; flipped by field: {sum(r['field_flipped_popularity'] for r in rows)}")
    for r in rows[:30]:
        print(r["severity"], r["name"], r["field"], r["markets"], r["status"], r["chosen"], r["chosen_label"], "|", r["rivals"][:1])
    return rows


if __name__ == "__main__":
    main(sys.argv[1:])
