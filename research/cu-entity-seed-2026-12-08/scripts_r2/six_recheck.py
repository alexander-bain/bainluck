#!/usr/bin/env python3
"""Item 7: round 1's six sure-link errors, looked up one by one in round 2's links.

The expected item for each comes from the round 1 graders' own notes (what the market means);
a link counts as fixed when it now names that thing, and as "no longer wrong" when the name is
left unresolved or demoted to unsure rather than linked wrongly as sure."""
import csv
import json
import os

WORK = os.path.expanduser("~/.bainluck/cu-entity-seed-2026-12-08")
OUT = os.path.join(WORK, "out")

r1 = [r for r in csv.DictReader(open(os.path.join(OUT, "grade_r1", "sample_300.csv")))
      if r["status"] == "sure" and r["link_grade"] != "correct"]
# what the graders said the market means, as label fragments
EXPECT = {"Coachella": "festival", "Scotland": "national football team", "Portland": "trail blazers",
          "La Liga": "la liga", "Georgia Bulldogs": "football", "Vance": "vance"}
links = [json.loads(l) for l in open(os.path.join(OUT, "links.jsonl"))]
out = []
for r in r1:
    mid = int(r["market_id"])
    name = r["name_in_market"]
    mine = [x for x in links if x["market_id"] == mid and x["surface"] == name]
    best = sorted(mine, key=lambda x: {"sure": 0, "unsure": 1, "unresolved": 2}[x["status"]])
    x = best[0] if best else None
    exp = EXPECT.get(name, "").lower()
    if not x:
        now, verdict = "not pulled as a name", "no longer wrong"
    elif x["status"] == "unresolved":
        now, verdict = f"unresolved ({x.get('reason', '')[:60]})", "no longer wrong (left unresolved)"
    else:
        label = (x.get("label") or "")
        ok = exp and exp in label.lower() and not (name == "Vance" and "é" in label)
        if name == "Georgia Bulldogs" and x["qid"] == r["wikidata_id"]:
            ok = False
        now = f"{x['status']}: {label} ({x['qid']})"
        if ok:
            verdict = "fixed"
        elif x["status"] == "unsure":
            verdict = "demoted to unsure (still the wrong item)" if x["qid"] == r["wikidata_id"] else "unsure, different item"
        else:
            verdict = "still wrong"
    out.append({"name": name, "market_id": mid, "market": r["market_name"],
                "r1": f"sure: {r['wikidata_label']} ({r['wikidata_id']})", "r2": now, "verdict": verdict})
json.dump(out, open(os.path.join(OUT, "six_recheck.json"), "w"), indent=1)
for o in out:
    print(o["name"], "|", o["r2"], "|", o["verdict"])
