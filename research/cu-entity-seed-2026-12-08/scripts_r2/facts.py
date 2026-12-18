#!/usr/bin/env python3
"""Step 4 — the fixed list of public facts for every linked Wikidata item.

Kept, and nothing else (the brief): type; country; birthplace and the city and
state it is in; date of birth; height; educated at; current team and league;
headquarters; occupation; and, for a work, its year, creators and main cast.
Every value carries its Wikidata property id. No health, religion, ethnicity,
family or address property is ever queried.

Rules (written down, applied mechanically):
  * deprecated-rank statements are dropped; if a single-valued fact has a
    preferred-rank statement, only preferred values are kept;
  * country = P17 (country) for non-persons, P27 (citizenship) for persons;
  * current team = a P54 statement with no P582 end time, latest P580 start
    (no start counts as oldest); national teams (label contains "national") are
    skipped; if two no-end statements tie with no start, no current team is kept;
  * league = P118 of the current team (persons) or of the team itself (teams);
  * city/state = walk P131 up from the birthplace / headquarters / the place
    itself (at most 5 hops): city = first settlement-class item (the start
    counts), state = first first-level-division item;
  * main cast = the first 8 P161 values in the item page's own statement order
    (read with wbgetentities, which returns statements in page order).
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import wd  # noqa: E402

OUT = os.path.join(wd.WORK, "out")
FACTS_RAW = os.path.join(OUT, "facts_raw.json")
PLACES = os.path.join(OUT, "place_chain.json")
TEAMLEAGUE = os.path.join(OUT, "team_league.json")
CAST = os.path.join(OUT, "cast_order.json")
CLOSURE = os.path.join(OUT, "type_closure.json")

PIDS = ["P31", "P17", "P27", "P19", "P569", "P2048", "P69", "P54", "P118", "P159",
        "P106", "P577", "P57", "P58", "P50", "P170", "P86", "P175", "P161", "P131"]


def jload(p, d):
    try:
        with open(p) as f:
            return json.load(f)
    except FileNotFoundError:
        return d


def jsave(p, o):
    with open(p + ".part", "w") as f:
        json.dump(o, f)
    os.replace(p + ".part", p)


def q(uri):
    return uri.rsplit("/", 1)[-1] if uri.startswith("http://www.wikidata.org/entity/") else uri


def fetch_facts(qids: list[str], batch: int = 60):
    raw = jload(FACTS_RAW, {})
    want = [x for x in qids if x not in raw]
    vals_pid = " ".join(f'("{p}" p:{p} ps:{p})' for p in PIDS)
    for i in range(0, len(want), batch):
        b = want[i:i + batch]
        vals = " ".join("wd:" + x for x in b)
        query = (
            "SELECT ?item ?pid ?v ?vLabel ?rank ?start ?end ?prec ?prec2 ?hm WHERE { "
            f"VALUES ?item {{ {vals} }} VALUES (?pid ?p ?ps) {{ {vals_pid} }} "
            "?item ?p ?st . ?st ?ps ?v . ?st wikibase:rank ?rank . "
            "FILTER(?rank != wikibase:DeprecatedRank) "
            "OPTIONAL { ?st pq:P580 ?start } OPTIONAL { ?st pq:P582 ?end } "
            "OPTIONAL { ?st psv:P569 ?tv . ?tv wikibase:timePrecision ?prec } "
            "OPTIONAL { ?st psv:P577 ?tv2 . ?tv2 wikibase:timePrecision ?prec2 } "
            "OPTIONAL { ?st psn:P2048 ?hn . ?hn wikibase:quantityAmount ?hm } "
            'OPTIONAL { ?v rdfs:label ?vLabel FILTER(lang(?vLabel) = "en") } }')
        rows = wd.sparql(query)
        for x in b:
            raw.setdefault(x, [])
        for r in rows:
            it = q(r["item"]["value"])
            raw[it].append({
                "pid": r["pid"]["value"], "v": q(r["v"]["value"]),
                "label": r.get("vLabel", {}).get("value"),
                "rank": r["rank"]["value"].rsplit("#", 1)[-1],
                "start": r.get("start", {}).get("value"), "end": r.get("end", {}).get("value"),
                "prec": r.get("prec", r.get("prec2", {})).get("value"), "hm": r.get("hm", {}).get("value")})
        jsave(FACTS_RAW, raw)
        print(f"{time.strftime('%H:%M:%S')} facts +{len(b)} ({i+len(b)}/{len(want)})", flush=True)
    return raw


def fetch_place_chain(start_ids: set[str], hops: int = 5):
    """P31 + P131 + English label for places, walked upward."""
    pc = jload(PLACES, {})
    frontier = {x for x in start_ids if x.startswith("Q")}
    for _ in range(hops):
        want = sorted(x for x in frontier if x not in pc)
        for i in range(0, len(want), 150):
            b = want[i:i + 150]
            vals = " ".join("wd:" + x for x in b)
            query = ("SELECT ?x ?xl ?t ?up WHERE { VALUES ?x { " + vals + " } "
                     'OPTIONAL { ?x rdfs:label ?xl FILTER(lang(?xl)="en") } '
                     "OPTIONAL { ?x wdt:P31 ?t } OPTIONAL { ?x wdt:P131 ?up } }")
            rows = wd.sparql(query)
            for x in b:
                pc.setdefault(x, {"label": None, "types": [], "up": []})
            for r in rows:
                x = q(r["x"]["value"])
                d = pc[x]
                if r.get("xl"):
                    d["label"] = r["xl"]["value"]
                if r.get("t") and q(r["t"]["value"]) not in d["types"]:
                    d["types"].append(q(r["t"]["value"]))
                if r.get("up") and q(r["up"]["value"]) not in d["up"]:
                    d["up"].append(q(r["up"]["value"]))
            jsave(PLACES, pc)
        frontier = {u for x in frontier if x in pc for u in pc[x]["up"]}
        if not frontier:
            break
    return pc


TEAMHQ = os.path.join(OUT, "team_hq.json")


def fetch_team_league(team_ids: set[str]):
    """League (P118) of each current team, plus its headquarters (P159), the latter kept
    aside in team_hq.json for the city card only (it is a fact about the team)."""
    tl = jload(TEAMLEAGUE, {})
    th = jload(TEAMHQ, {})
    want = sorted(x for x in team_ids if x not in tl or x not in th)
    for i in range(0, len(want), 150):
        b = want[i:i + 150]
        vals = " ".join("wd:" + x for x in b)
        query = ("SELECT ?t ?lg ?lgl ?hq ?hql WHERE { VALUES ?t { " + vals + " } "
                 "{ ?t wdt:P118 ?lg . OPTIONAL { ?lg rdfs:label ?lgl FILTER(lang(?lgl)=\"en\") } } UNION "
                 "{ ?t wdt:P159 ?hq . OPTIONAL { ?hq rdfs:label ?hql FILTER(lang(?hql)=\"en\") } } }")
        rows = wd.sparql(query)
        for x in b:
            tl[x] = []
            th[x] = []
        for r in rows:
            t = q(r["t"]["value"])
            if r.get("lg"):
                e = {"id": q(r["lg"]["value"]), "label": r.get("lgl", {}).get("value")}
                if e not in tl[t]:
                    tl[t].append(e)
            if r.get("hq"):
                e = {"id": q(r["hq"]["value"]), "label": r.get("hql", {}).get("value")}
                if e not in th[t]:
                    th[t].append(e)
        jsave(TEAMLEAGUE, tl)
        jsave(TEAMHQ, th)
    return tl


def fetch_cast_order(work_ids: list[str]):
    """Statement order of P161 on the item page (wbgetentities keeps page order)."""
    co = jload(CAST, {})
    want = [x for x in work_ids if x not in co]
    for i in range(0, len(want), 40):
        b = want[i:i + 40]
        params = urllib.parse.urlencode({"action": "wbgetentities", "ids": "|".join(b),
                                         "props": "claims", "format": "json"})

        def fetch():
            req = urllib.request.Request(f"{wd.API}?{params}", headers={"User-Agent": wd.UA})
            return wd._rate_limited_call(req, 120)

        data = wd._cached("wbgetentities_claims", params, fetch)
        for x in b:
            ent = data.get("entities", {}).get(x, {})
            order = []
            for st in ent.get("claims", {}).get("P161", []):
                if st.get("rank") == "deprecated":
                    continue
                dv = st.get("mainsnak", {}).get("datavalue", {}).get("value", {})
                if isinstance(dv, dict) and dv.get("id"):
                    order.append(dv["id"])
            co[x] = order
        jsave(CAST, co)
    return co


def _best(stmts):
    pref = [s for s in stmts if s["rank"] == "PreferredRank"]
    return pref or stmts


def _uniq(stmts, keep_rank=False):
    seen, out = set(), []
    for s in stmts:
        if s["v"] in seen:
            continue
        seen.add(s["v"])
        out.append(s)
    return out


def walk_city_state(start: str, pc: dict, clos: dict):
    city = state = None
    cur, hops, visited = start, 0, set()
    while cur and hops <= 5 and cur not in visited:
        visited.add(cur)
        d = pc.get(cur)
        if not d:
            break
        reached = set(d["types"])
        for t in d["types"]:
            reached.update(clos.get(t, []))
        city_like = bool({"Q486972", "Q15284", "Q515", "Q3957"} & reached)
        if city is None and city_like and "Q10864048" not in reached and "Q6256" not in reached:
            city = {"id": cur, "label": d["label"], "pid": "P131" if hops else "self"}
        if state is None and ("Q35657" in d["types"] or "Q10864048" in reached):
            state = {"id": cur, "label": d["label"], "pid": "P131" if hops else "self"}
            break
        cur = d["up"][0] if d["up"] else None
        hops += 1
    return city, state


def assemble(item: str, kind: str, raw: dict, pc: dict, tl: dict, co: dict, clos: dict) -> dict:
    by = {}
    for s in raw.get(item, []):
        by.setdefault(s["pid"], []).append(s)

    def vals(pid, best=True, cap=None):
        st = _uniq(_best(by.get(pid, [])) if best else by.get(pid, []))
        # "unknown value"/"no value" statements come back as blank-node URIs: not a value, skipped
        out = [{"pid": pid, "id": s["v"], "label": s["label"]} for s in st if str(s["v"]).startswith("Q")]
        return out[:cap] if cap else out

    f = {"type": vals("P31", best=False)}
    if kind == "person":
        f["country"] = vals("P27")
        bp = vals("P19")
        if bp:
            f["birthplace"] = bp[0]
            c, s = walk_city_state(bp[0]["id"], pc, clos)
            if c:
                f["birthplace_city"] = {**c, "via": "P19>P131"}
            if s:
                f["birthplace_state"] = {**s, "via": "P19>P131"}
        dob = [x for x in _best(by.get("P569", [])) if x["v"][:1].isdigit() or x["v"][:1] in "+-"]
        if dob:
            d0 = dob[0]
            prec = int(d0["prec"]) if d0["prec"] else None
            v = d0["v"].lstrip("+")
            v = v[:4] if prec == 9 else v[:7] if prec == 10 else v[:10]   # a year-only date stays a year
            f["date_of_birth"] = {"pid": "P569", "value": v, "precision": prec}
        h = [s for s in _best(by.get("P2048", [])) if s.get("hm")]
        if h:
            f["height_cm"] = {"pid": "P2048", "value": round(float(h[0]["hm"]) * 100, 1)}
        ed = vals("P69", best=False)
        if ed:
            f["educated_at"] = ed
        occ = vals("P106", best=False)
        if occ:
            f["occupation"] = occ
        teams = [s for s in by.get("P54", []) if not s.get("end") and str(s["v"]).startswith("Q")
                 and "national" not in (s.get("label") or "").lower()]
        if teams:
            teams.sort(key=lambda s: s.get("start") or "0000", reverse=True)
            tie = len(teams) > 1 and not teams[0].get("start") and not teams[1].get("start")
            if not tie:
                t0 = teams[0]
                f["current_team"] = {"pid": "P54", "id": t0["v"], "label": t0["label"], "start": t0.get("start")}
                lg = tl.get(t0["v"], [])
                if lg:
                    f["current_league"] = [{"pid": "P118", "via": "current_team", **x} for x in lg]
    else:
        f["country"] = vals("P17")
        hq = vals("P159")
        if hq:
            f["headquarters"] = hq
            c, s = walk_city_state(hq[0]["id"], pc, clos)
            if c:
                f["headquarters_city"] = {**c, "via": "P159>P131"}
            if s:
                f["headquarters_state"] = {**s, "via": "P159>P131"}
        if kind in ("team", "competition"):
            lg = vals("P118")
            if lg:
                f["league"] = lg
        if kind == "place":
            c, s = walk_city_state(item, pc, clos)
            if c and c["id"] != item:
                f["in_city"] = {**c, "via": "P131"}
            if s and s["id"] != item:
                f["in_state"] = {**s, "via": "P131"}
        if kind == "creative_work":
            pub = _best(by.get("P577", []))
            years = sorted({s["v"][:4] for s in pub if s.get("v") and s["v"][:4].isdigit()})
            if years:
                f["year"] = {"pid": "P577", "value": int(years[0])}
            creators = []
            for pid in ("P57", "P50", "P170", "P86", "P175", "P58"):
                creators += vals(pid, best=False)
            if creators:
                f["creators"] = creators[:12]
            order = co.get(item)
            labels = {s["v"]: s["label"] for s in by.get("P161", [])}
            if order:
                f["main_cast"] = [{"pid": "P161", "id": x, "label": labels.get(x)} for x in order[:8]]
    return {k: v for k, v in f.items() if v}


def main():
    links = [json.loads(ln) for ln in open(os.path.join(OUT, "links.jsonl"))]
    kinds = {}
    for ln in links:
        if ln.get("status") in ("sure", "unsure") and ln.get("qid"):
            kinds.setdefault(ln["qid"], ln["kind"])
    qids = sorted(kinds)
    print(f"linked items: {len(qids)}", flush=True)
    raw = fetch_facts(qids)
    starts = set()
    teams = set()
    for it in qids:
        for s in raw.get(it, []):
            if not str(s["v"]).startswith("Q"):
                continue   # an "unknown value" statement is a blank node, not an item to look up
            if s["pid"] in ("P19", "P159"):
                starts.add(s["v"])
            if s["pid"] == "P54" and not s.get("end"):
                teams.add(s["v"])
        if kinds[it] == "place":
            starts.add(it)
    pc = fetch_place_chain(starts)
    tl = fetch_team_league(teams)
    works = [it for it in qids if kinds[it] == "creative_work"]
    co = fetch_cast_order(works)
    clos = jload(CLOSURE, {})
    missing_types = {t for d in pc.values() for t in d["types"] if t not in clos}
    if missing_types:  # closure for place classes met only here
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import resolve
        fake = {"x": {"P31": sorted(missing_types), "P279": []}}
        clos = resolve.phase_types(fake)
    facts = {it: assemble(it, kinds[it], raw, pc, tl, co, clos) for it in qids}
    jsave(os.path.join(OUT, "facts.json"), facts)
    print(f"facts assembled for {len(facts)} items", flush=True)


if __name__ == "__main__":
    main()
