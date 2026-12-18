#!/usr/bin/env python3
"""examples.md — the founder's two cards, rebuilt only from the seed data.

1. "Cincinnati possibilities": markets from >= 2 fields whose main figures share a
   city, tied by a stored fact (headquarters, birthplace, the city itself, a place
   in the city, or a current team headquartered there).
2. "The shortest nominee": for the soonest awards night among the open markets,
   the person nominees named as options, ordered by stored height (P2048).
"""
from __future__ import annotations

import gzip
import json
import os
import re
import sys
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import wd  # noqa: E402

OUT = os.path.join(wd.WORK, "out")
DEL = os.path.join(OUT, "deliver")


def load():
    markets = {json.loads(l)["market_id"]: json.loads(l) for l in open(os.path.join(OUT, "markets.jsonl"))}
    me = [json.loads(l) for l in gzip.open(os.path.join(DEL, "market_entities.jsonl.gz"), "rt")]
    ents = {}
    for l in gzip.open(os.path.join(DEL, "entities_seed.jsonl.gz"), "rt"):
        e = json.loads(l)
        if e["status"] == "linked":
            ents[e["wikidata_id"]] = e
    return markets, me, ents


def city_ties(city: str, ents: dict):
    """entity -> list of (fact, pid, value label) tying it to `city`."""
    ties = defaultdict(list)
    for q, e in ents.items():
        f = e.get("facts", {})
        if q == city:
            ties[q].append(("is the city", "self", e["label"]))
        for h in f.get("headquarters", []):
            if h["id"] == city:
                ties[q].append(("headquarters", "P159", h["label"]))
        if f.get("headquarters_city", {}).get("id") == city and not any(t[0] == "headquarters" for t in ties[q]):
            ties[q].append(("headquarters is in", "P159>P131", f["headquarters_city"]["label"]))
        if f.get("birthplace", {}).get("id") == city:
            ties[q].append(("born in", "P19", f["birthplace"]["label"]))
        elif f.get("birthplace_city", {}).get("id") == city:
            ties[q].append(("born in", "P19>P131", f["birthplace_city"]["label"]))
        if f.get("in_city", {}).get("id") == city:
            ties[q].append(("located in", "P131", f["in_city"]["label"]))
    # one hop: a person whose current team (P54) has its headquarters (P159) in the city
    tied_teams = {q for q, t in ties.items() if t and ents[q]["kind"] == "team"}
    try:
        team_hq = json.load(open(os.path.join(OUT, "team_hq.json")))
    except FileNotFoundError:
        team_hq = {}
    for t, hqs in team_hq.items():
        if any(h["id"] == city for h in hqs):
            tied_teams.add(t)
    for q, e in ents.items():
        ct = e.get("facts", {}).get("current_team")
        if ct and ct["id"] in tied_teams:
            ties[q].append(("plays for", "P54, team's P159", ct["label"]))
    return {q: t for q, t in ties.items() if t}


def cincinnati(markets, me, ents, lines):
    cands = [q for q, e in ents.items() if e["label"] == "Cincinnati" and e["kind"] == "place"]
    city = None
    for q in cands:
        st = ents[q].get("facts", {}).get("in_state", {})
        if st.get("label") == "Ohio":
            city = q
    if not city:  # the city may be named only inside facts, not as a market entity
        for e in ents.values():
            for k in ("headquarters_city", "birthplace_city"):
                v = e.get("facts", {}).get(k, {})
                if v.get("label") == "Cincinnati":
                    city = v["id"]
        for e in ents.values():
            for h in e.get("facts", {}).get("headquarters", []):
                if h.get("label") == "Cincinnati":
                    city = h["id"]
        try:
            for hqs in json.load(open(os.path.join(OUT, "team_hq.json"))).values():
                for h in hqs:
                    if h.get("label") == "Cincinnati":
                        city = h["id"]
        except FileNotFoundError:
            pass
    lines.append("## 1. Cincinnati possibilities\n")
    if not city:
        lines.append("No linked entity's facts point at Cincinnati, Ohio, so the card cannot be built from this seed.\n")
        return
    ties = city_ties(city, ents)
    by_field = defaultdict(list)
    for row in me:
        if row["wikidata_id"] in ties:
            by_field[row.get("category") or "none"].append(row)
    lines.append(f"The city is [Cincinnati ({city})](https://www.wikidata.org/wiki/{city}). An entity is tied to it only by a "
                 "stored fact: its headquarters (P159), its birthplace (P19), being the city or a place in it (P131), "
                 "or a current team (P54) headquartered there. Every market listed names the entity, by option or title.\n")
    lines.append(f"**{len(ties)} entities tie to Cincinnati; {sum(len(v) for v in by_field.values())} market links in "
                 f"{len(by_field)} fields.**\n")
    for field, rows in sorted(by_field.items(), key=lambda kv: -len(kv[1])):
        lines.append(f"### {field} ({len(rows)} market links)\n")
        lines.append("| Entity | Tie (property) | Link | Market |")
        lines.append("|---|---|---|---|")
        shown = 0
        for row in sorted(rows, key=lambda r: (r["status"] != "sure", r["wikidata_id"], r["market_id"])):
            if shown >= 8:
                break
            e = ents[row["wikidata_id"]]
            tie = "; ".join(f"{t[0]} {t[2]} ({t[1]})" for t in ties[row["wikidata_id"]])
            m = markets.get(row["market_id"], {})
            lines.append(f"| {e['label']} ([{e['wikidata_id']}](https://www.wikidata.org/wiki/{e['wikidata_id']})) | {tie} | "
                         f"{row['status']} | {row['market_id']}: {(m.get('name') or '')[:90]} |")
            shown += 1
        if len(rows) > shown:
            lines.append(f"\n…and {len(rows) - shown} more in this field.\n")
        lines.append("")


CEREMONY_QUERIES = {   # label of this season's edition, label of the previous one, how its markets are titled
    "Game Awards": ("2026 The Game Awards", "2025 The Game Awards", re.compile(r"^game awards:", re.I)),
    "Golden Globes": ("84th Golden Globe Awards", "83rd Golden Globe Awards", re.compile(r"golden globe", re.I)),
    "Grammys": ("69th Annual Grammy Awards", "68th Annual Grammy Awards", re.compile(r"grammy", re.I)),
    "Oscars": ("99th Academy Awards", "98th Academy Awards", re.compile(r"oscars? 2027|99th academy|academy award", re.I)),
}


def item_and_date(label: str):
    for r in wd.search(label, limit=5):
        if (r.get("label") or "").lower() == label.lower():
            rows = wd.sparql(f"SELECT ?d WHERE {{ wd:{r['id']} wdt:P585 ?d }}")
            return r["id"], (rows[0]["d"]["value"][:10] if rows else None)
    return None, None


def ceremony_date(label: str, prev_label: str):
    """The night's date from Wikidata (P585). If the item or its date is missing, the
    previous edition's P585 plus one year, marked as an estimate."""
    qid, date = item_and_date(label)
    if date:
        return qid, date, "P585"
    pq, pdate = item_and_date(prev_label)
    if pdate:
        y = int(pdate[:4]) + 1
        return qid, f"{y}{pdate[4:]}", f"estimate: {prev_label} ({pq}) P585 {pdate} + 1 year"
    return qid, None, "no date on Wikidata"


def shortest(markets, me, ents, lines):
    lines.append("## 2. The shortest nominee\n")
    nights = []
    for name, (wlabel, prev, pat) in CEREMONY_QUERIES.items():
        mids = [mid for mid, m in markets.items() if pat.search(m.get("name") or "")]
        if not mids:
            continue
        qid, date, basis = ceremony_date(wlabel, prev)
        nights.append((date or "9999", name, wlabel, qid, basis, mids))
    nights.sort()
    lines.append("Awards nights with open markets, soonest first. The date comes from Wikidata: P585 on the ceremony's own item, or, "
                 "where that is missing, the previous edition's date plus one year (marked).\n")
    for date, name, wlabel, qid, basis, mids in nights:
        lines.append(f"- {wlabel} ({qid or 'no item on Wikidata'}): {date if date != '9999' else '?'} ({basis}), {len(mids)} open markets")
    lines.append("")
    today = "2026-12-08"
    for date, name, wlabel, qid, basis, mids in nights:
        if date < today:
            continue
        mset = set(mids)
        people = defaultdict(list)
        for row in me:
            if row["market_id"] in mset and row["kind"] == "person" and row["role"] == "option":
                people[row["wikidata_id"]].append(row)
        with_h = {q: ents[q]["facts"]["height_cm"]["value"] for q in people if ents[q].get("facts", {}).get("height_cm")}
        lines.append(f"### {wlabel}, {date}\n")
        lines.append(f"{len(people)} people are linked as options in its markets; {len(with_h)} have a height on Wikidata (P2048).\n")
        if not with_h:
            lines.append("No nominee on this night has a stored height, so it cannot answer the question; moving to the next night.\n")
            continue
        q0 = min(with_h, key=lambda q: with_h[q])
        lines.append(f"**Shortest nominee with a stored height: {ents[q0]['label']} ([{q0}](https://www.wikidata.org/wiki/{q0})), "
                     f"{with_h[q0]:g} cm (P2048).**\n")
        # per category: the founder's sentence, made answerable before the night
        by_market = defaultdict(list)
        for q, rows in people.items():
            for r in rows:
                by_market[r["market_id"]].append(q)
        lines.append("Per category: the nominees each market shows (its top three, favourite first), their stored heights, and "
                     "whether the shortest of them is the market's favourite today.\n")
        lines.append("| Market | Nominees shown (height, P2048) | Shortest | Favourite? |")
        lines.append("|---|---|---|---|")
        fav_short, comparable = 0, 0
        for mid in sorted(by_market, key=lambda x: markets[x]["name"]):
            m = markets[mid]
            order = []
            for opt in m["options"]:
                for q in by_market[mid]:
                    if q not in order and ents[q]["label"] and (opt == ents[q]["label"] or opt in [s for s in people[q][0]["surfaces"]]):
                        order.append(q)
            for q in by_market[mid]:
                if q not in order:
                    order.append(q)
            shown = ", ".join(f"{ents[q]['label']} ({with_h[q]:g} cm)" if q in with_h else f"{ents[q]['label']} (no height)" for q in order)
            hs = [q for q in order if q in with_h]
            if len(hs) >= 2:
                comparable += 1
                sq = min(hs, key=lambda q: with_h[q])
                fav = order and sq == order[0]
                fav_short += bool(fav)
                lines.append(f"| {mid}: {m['name'][:70]} | {shown} | {ents[sq]['label']} | {'yes' if fav else 'no'} |")
            else:
                lines.append(f"| {mid}: {m['name'][:70]} | {shown} | n/a (fewer than two heights) | |")
        lines.append(f"\n**The shortest shown nominee is the favourite in {fav_short} of the {comparable} categories where at least "
                     f"two shown nominees have a stored height.**\n")
        lines.append("Caveats: only the options the list route shows (its top three per market) are here, because the fetch stopped "
                     "on an error before the detail reads (see REPORT.md); a missing height is a blank on Wikidata, not a guess; "
                     "heights are as stored (P2048), unreferenced ones included.\n")
        break


def main():
    markets, me, ents = load()
    lines = ["# Examples rebuilt from the seed\n",
             "Both cards below are built only from `entities_seed.jsonl.gz`, `market_entities.jsonl.gz` and the "
             "market list. Each fact carries its Wikidata property id.\n"]
    cincinnati(markets, me, ents, lines)
    shortest(markets, me, ents, lines)
    open(os.path.join(DEL, "examples.md"), "w").write("\n".join(lines) + "\n")
    print("\n".join(lines)[:6000])


if __name__ == "__main__":
    main()
