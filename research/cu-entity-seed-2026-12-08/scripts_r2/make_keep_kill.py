#!/usr/bin/env python3
"""Round 2, item 6: the first things a person could see, for the founder to mark Keep or Kill.

connections.csv  the strongest sets where ONE fact joins >= 3 open markets from >= 2 fields:
                 born in the same city / headquartered in it / the city itself; studied at the
                 same school; in the same film (cast or creator); plays for the same team.
rankings.csv     for each awards night or final in the next 30 days, every ranking a kept fact
                 allows across its nominees (height, date of birth, a work's year), with how
                 many nominees carry the fact.

Sure links only. Quality over count: a set needs >= 2 member entities (one entity's own
markets are not a connection); generic places (countries, states) never join; nothing that
reads badly to a friend: markets about deaths, crimes, divorces, health or arrests, and people
described as criminals or victims, are left out.
"""
from __future__ import annotations

import csv
import gzip
import json
import os
import re
import sys
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import wd  # noqa: E402

WORK = wd.WORK
OUT = os.path.join(WORK, "out")
DEL = os.environ.get("CU_DELIVER", os.path.join(OUT, "deliver_r2"))
TODAY = "2026-12-09"
WINDOW_END = "2027-01-08"

NOT_FOR_A_FRIEND = re.compile(
    r"\b(die|dies|died|death|dead|murder|killed|kill|shooting|shot|assassinat|arrest|arrested|indict|indicted|"
    r"charged|sentenced|convicted|prison|jail|trial|lawsuit|sued|divorce|divorced|pregnan|baby|cancer|illness|"
    r"hospital|rehab|overdose|suicide|rape|abuse|scandal|pardon|deport|fired)\b", re.I)
BAD_PERSON = re.compile(r"murderer|criminal|convicted|killer|terrorist|victim|fugitive|serial", re.I)


def load():
    markets = {json.loads(l)["market_id"]: json.loads(l) for l in open(os.path.join(OUT, "markets.jsonl"))}
    me = [json.loads(l) for l in gzip.open(os.path.join(DEL, "market_entities.jsonl.gz"), "rt")]
    ents = {}
    for l in gzip.open(os.path.join(DEL, "entities_seed.jsonl.gz"), "rt"):
        e = json.loads(l)
        if e["status"] == "linked":
            ents[e["wikidata_id"]] = e
    return markets, me, ents


def friendly(e, m):
    if NOT_FOR_A_FRIEND.search(m.get("name") or ""):
        return False
    if e["kind"] == "person" and BAD_PERSON.search(e.get("description") or ""):
        return False
    return True


def wlink(q, pid=None):
    return f"https://www.wikidata.org/wiki/{q}" + (f"#{pid}" if pid else "")


def join_sentence(kind, value_label, groups):
    """One plain sentence for the set."""
    def names(xs):
        xs = [x for x in xs]
        return xs[0] if len(xs) == 1 else ", ".join(xs[:-1]) + " and " + xs[-1]
    parts = []
    if kind == "city":
        if groups.get("born"):
            parts.append(f"{names(groups['born'])} {'was' if len(groups['born']) == 1 else 'were'} born in {value_label}")
        if groups.get("hq"):
            parts.append(f"{names(groups['hq'])} {'has its' if len(groups['hq']) == 1 else 'have their'} headquarters there"
                         if parts else f"{names(groups['hq'])} {'has its' if len(groups['hq']) == 1 else 'have their'} "
                         f"headquarters in {value_label}")
        if groups.get("plays"):
            parts.append(f"{names(groups['plays'])} {'plays' if len(groups['plays']) == 1 else 'play'} for a team based there")
        if groups.get("self"):
            parts.append(f"and markets ask about {value_label} itself")
        s = "; ".join(parts)
    elif kind == "school":
        s = f"{names(groups['studied'])} studied at {value_label}"
        if groups.get("self"):
            s += ", which has markets of its own"
    elif kind == "work":
        s = f"{names(groups['made'])} {'is' if len(groups['made']) == 1 else 'are'} in the cast or credits of {value_label}"
        if groups.get("self"):
            s += ", which is itself in the markets"
    else:
        s = f"{names(groups['plays'])} {'plays' if len(groups['plays']) == 1 else 'play'} for {value_label}"
        if groups.get("self"):
            s += ", which has markets of its own"
    return s[0].upper() + s[1:] + "."


def connections(markets, me, ents):
    sure = defaultdict(list)       # entity -> sure market rows (friendly only)
    for r in me:
        if r["status"] != "sure" or r["wikidata_id"] not in ents:
            continue
        m = markets.get(r["market_id"])
        if m and friendly(ents[r["wikidata_id"]], m):
            sure[r["wikidata_id"]].append(r)
    # the backbone entities (the two U.S. parties, the states) sit in hundreds of markets: they join
    # everything and surprise no one, so they are not members of a connection
    sure = {q: rows for q, rows in sure.items() if len(rows) <= 200}
    sets = defaultdict(lambda: {"members": defaultdict(set), "value_label": None})   # (kind, value) -> ...
    for q, rows in sure.items():
        e, f = ents[q], ents[q].get("facts", {})
        def add(kind, value, label, tie):
            s = sets[(kind, value)]
            s["value_label"] = s["value_label"] or label
            s["members"][q].add(tie)
        bc = f.get("birthplace_city")
        if e["kind"] == "person" and bc and bc.get("id", "").startswith("Q"):
            add("city", bc["id"], bc["label"], ("born", "P19"))
        hc = f.get("headquarters_city")
        if e["kind"] in ("organisation", "team") and hc and hc.get("id", "").startswith("Q"):
            add("city", hc["id"], hc["label"], ("hq", "P159"))
        if e["kind"] == "place":
            add("city", q, e["label"], ("self", None))
        if e["kind"] == "person":
            for sch in f.get("educated_at", []):
                add("school", sch["id"], sch["label"], ("studied", "P69"))
            ct = f.get("current_team")
            if ct:
                add("team", ct["id"], ct["label"], ("plays", "P54"))
        if e["kind"] == "organisation":
            add("school", q, e["label"], ("self", None))
        if e["kind"] == "team":
            add("team", q, e["label"], ("self", None))
        if e["kind"] == "creative_work":
            add("work", q, e["label"], ("self", None))
            for x in f.get("main_cast", []) + f.get("creators", []):
                if x["id"] in sure:
                    s = sets[("work", q)]
                    s["value_label"] = s["value_label"] or e["label"]
                    s["members"][x["id"]].add(("made", x["pid"]))
    # a person who plays for a team headquartered in a city joins that city too
    team_hq = {}
    for q, e in ents.items():
        hc = e.get("facts", {}).get("headquarters_city")
        if e["kind"] == "team" and hc:
            team_hq[q] = hc
    for q in sure:
        ct = ents[q].get("facts", {}).get("current_team")
        if ents[q]["kind"] == "person" and ct and ct["id"] in team_hq:
            hc = team_hq[ct["id"]]
            s = sets[("city", hc["id"])]
            s["value_label"] = s["value_label"] or hc["label"]
            s["members"][q].add(("plays", "P54"))
    out = []
    for (kind, value), s in sets.items():
        members = {q: ties for q, ties in s["members"].items() if q in sure}
        # one company filed as several Wikidata items ("Rocket Lab", "Rocket Lab USA") is one member
        labs = sorted(members, key=lambda q: len(ents[q]["label"] or ""))
        for q in labs:
            if q in members and any(o != q and o in members and (ents[q]["label"] or "").startswith((ents[o]["label"] or "\0") + " ")
                                    for o in labs):
                members.pop(q)
        if len(members) > 8:   # readable sets: the 8 members with the most sure markets
            keep = sorted(members, key=lambda q: (-len(sure[q]), q))[:8]
            members = {q: members[q] for q in keep}
        real = [q for q, ties in members.items() if any(t[0] != "self" for t in ties)]
        if len(members) < 2 or not real:
            continue
        mk = {}
        for q in members:
            for r in sorted(sure[q], key=lambda r: r["market_id"])[:3]:    # at most 3 markets per member shown
                mk[r["market_id"]] = (q, r)
        fields = {markets[mid].get("category") for mid in mk}
        if len(mk) < 3 or len(fields) < 2:
            continue
        groups = defaultdict(list)
        for q, ties in members.items():
            for t in ties:
                groups[t[0]].append(ents[q]["label"])
        for g in groups:
            groups[g] = sorted(set(groups[g]))
        strength = (len(fields), len(members), len(mk))
        out.append({
            "kind": kind, "value": value, "value_label": s["value_label"], "strength": strength,
            "fact": join_sentence(kind, s["value_label"], groups),
            "members": [(q, sorted(members[q])) for q in members], "markets": mk, "fields": sorted(f for f in fields if f),
        })
    out.sort(key=lambda x: x["strength"], reverse=True)
    # one set per value; the same people should not fill the list twice (a work's cast and its team, say)
    chosen, seen_member_sets = [], set()
    for x in out:
        key = frozenset(q for q, _ in x["members"])
        if key in seen_member_sets:
            continue
        seen_member_sets.add(key)
        chosen.append(x)
        if len(chosen) == 40:
            break
    path = os.path.join(DEL, "connections.csv")
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["rank", "keep_or_kill", "fact", "joined_by", "joined_by_wikidata", "fields", "n_markets",
                    "markets", "members", "wikidata_links_carrying_the_fact"])
        for i, x in enumerate(chosen, 1):
            members_txt = "; ".join(f"{ents[q]['label']} ({q}): " + ", ".join(t[0] for t in ties) for q, ties in x["members"])
            links = "; ".join(wlink(q, t[1]) for q, ties in x["members"] for t in ties if t[1])
            mk_txt = " | ".join(f"{mid}: {markets[mid]['name']}" for mid in sorted(x["markets"]))
            w.writerow([i, "", x["fact"], x["value_label"], wlink(x["value"]), ", ".join(x["fields"]), len(x["markets"]),
                        mk_txt, members_txt, links])
    print(f"connections: {len(out)} qualifying sets, wrote {len(chosen)}")
    return chosen


def event_dates(qids):
    """P585 (point in time) or P580 (start) for event items, from the query service."""
    out = {}
    q = sorted(qids)
    for i in range(0, len(q), 150):
        b = q[i:i + 150]
        rows = wd.sparql("SELECT ?e ?d ?s WHERE { VALUES ?e { " + " ".join("wd:" + x for x in b) +
                         " } OPTIONAL { ?e wdt:P585 ?d } OPTIONAL { ?e wdt:P580 ?s } }")
        for r in rows:
            e = r["e"]["value"].rsplit("/", 1)[1]
            d = (r.get("d") or r.get("s") or {}).get("value")
            if d and (e not in out or d[:10] < out[e]):
                out[e] = d[:10]
    return out


def rankings(markets, me, ents):
    """Nights and finals in the next 30 days: event items linked (sure) to markets, dated by
    Wikidata; the nominees are the people and works linked (sure) as those markets' options."""
    ev = {r["wikidata_id"] for r in me if r["status"] == "sure" and ents.get(r["wikidata_id"], {}).get("kind") == "event_concept"}
    # plus the known ceremonies by their own items (the markets name them without linking the item)
    extra = {"2026 The Game Awards": ("Q137363932", re.compile(r"^game awards:", re.I))}
    dates = event_dates(ev | {v[0] for v in extra.values()})
    rows = []
    groups = {}
    for q in ev:
        d = dates.get(q)
        if d and TODAY <= d <= WINDOW_END:
            mids = {r["market_id"] for r in me if r["wikidata_id"] == q and r["status"] == "sure"}
            groups[q] = (ents[q]["label"], d, mids)
    for label, (q, pat) in extra.items():
        d = dates.get(q)
        if d and TODAY <= d <= WINDOW_END:
            mids = {mid for mid, m in markets.items() if pat.search(m.get("name") or "")}
            groups[q] = (label, d, mids)
    for q, (label, d, mids) in sorted(groups.items(), key=lambda kv: kv[1][1]):
        nominees = defaultdict(set)
        for r in me:
            if r["market_id"] in mids and r["role"] == "option" and r["status"] == "sure":
                k = ents.get(r["wikidata_id"], {}).get("kind")
                if k in ("person", "creative_work", "team"):
                    nominees[k].add(r["wikidata_id"])
        for k, qs in nominees.items():
            facts = {x: ents[x].get("facts", {}) for x in qs}
            specs = []
            if k == "person":
                specs += [("height_cm", "tallest", True, lambda f: f.get("height_cm", {}).get("value"), "P2048"),
                          ("height_cm", "shortest", False, lambda f: f.get("height_cm", {}).get("value"), "P2048"),
                          ("date_of_birth", "youngest", True, lambda f: f.get("date_of_birth", {}).get("value"), "P569"),
                          ("date_of_birth", "oldest", False, lambda f: f.get("date_of_birth", {}).get("value"), "P569")]
            if k == "creative_work":
                specs += [("year", "newest", True, lambda f: f.get("year", {}).get("value"), "P577"),
                          ("year", "oldest", False, lambda f: f.get("year", {}).get("value"), "P577")]
            for fact, name, desc, get, pid in specs:
                have = [(get(facts[x]), x) for x in qs if get(facts[x]) is not None]
                if len(have) < 2:
                    rows.append([label, wlink(q), d, k, name, f"{len(have)} of {len(qs)}", "",
                                 "fewer than two nominees carry the fact", ""])
                    continue
                have.sort(key=lambda t: str(t[0]), reverse=desc)
                top = have[0]
                def lab(x):
                    return ents[x]["label"] or x
                def val(v):
                    return f"{v} (year only)" if fact == "date_of_birth" and len(str(v)) == 4 else str(v)
                ranked = "; ".join(f"{lab(x)} {val(v)}" for v, x in have)
                rows.append([label, wlink(q), d, k, name, f"{len(have)} of {len(qs)}", f"{lab(top[1])} ({val(top[0])})",
                             ranked, wlink(top[1], pid)])
            if k == "person":
                rows.append([label, wlink(q), d, k, "first-time nominee", "n/a", "",
                             "not derivable from the kept facts: it needs nomination history (P1411), which is outside "
                             "the brief's fact list", ""])
        if not nominees:
            rows.append([label, wlink(q), d, "", "", "0 of 0", "", "no sure-linked nominees among its markets' options", ""])
    path = os.path.join(DEL, "rankings.csv")
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["event", "event_wikidata", "date (Wikidata P585 or P580)", "nominee kind", "ranking",
                    "nominees with the fact", "top", "full order", "wikidata_link_for_top"])
        w.writerows(rows)
    print(f"rankings: {len(groups)} nights/finals in the window, {len(rows)} rows")
    return groups, rows


def main():
    markets, me, ents = load()
    connections(markets, me, ents)
    rankings(markets, me, ents)


if __name__ == "__main__":
    main()
