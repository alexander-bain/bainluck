"""Offline measurement for #13903 on the frozen CU sets. No network, no model, no database.

For every market in a frozen set: pull the names it carries by code (the research
run's own extractor), then look each name up, exactly, in the alias table of the
research entity seed (Dec 8-9, Wikidata items). A name has one candidate, several,
or none. Where the research run also linked that market, compare.

Usage: python3 -I measure.py cu_dev_200_v1.json [--detail]
"""
import collections, gzip, hashlib, importlib.util, json, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
R = os.path.join(HERE, "..")
spec = importlib.util.spec_from_file_location("extract_r2", os.path.join(R, "scripts_r2", "extract.py"))
ex = importlib.util.module_from_spec(spec); spec.loader.exec_module(ex)


def rows(p):
    with gzip.open(p, "rt") as f:
        for line in f:
            if line.strip():
                yield json.loads(line)


def load():
    alias = collections.defaultdict(set)      # normalized name -> linked entity ids
    info = {}
    unresolved = set()                         # names the run met but tied to nothing
    for e in rows(os.path.join(R, "entities_seed_r2.jsonl.gz")):
        names = list(e.get("surfaces") or []) + [x for x in (e.get("label"), e.get("surface")) if x]
        if e["status"] == "linked":
            info[e["wikidata_id"]] = e
            for n in names:
                if ex.norm(n):
                    alias[ex.norm(n)].add(e["wikidata_id"])
        else:
            for n in names:
                if ex.norm(n):
                    unresolved.add(ex.norm(n))
    links = collections.defaultdict(list)
    for l in rows(os.path.join(R, "market_entities_r2.jsonl.gz")):
        links[l["market_id"]].append(l)
    return alias, info, unresolved, links


def as_market(m):
    return {
        "market_id": m["market_id"], "name": m.get("title") or "", "category": m.get("llm_sport_category") or m.get("category"),
        "source": m.get("source"), "resolution_date": m.get("resolution_date"),
        "options": list(m.get("outcome_names") or []), "options_complete": True,
        "outcome_count": len(m.get("outcome_names") or []), "year_hint": None,
    }


PRACTICE_SHA = "31495cc0e36de1705bc8bc093336f67db794fb29a5e35322d9abc426a56cec6b"


def main():
    path = sys.argv[1]; detail = "--detail" in sys.argv
    raw = open(path, "rb").read()
    if hashlib.sha256(raw).hexdigest() != PRACTICE_SHA:  # checked before a single row is read
        sys.exit("REFUSED: this tool reads the practice set only (cu_dev_200_v1.json, by name and by hash).")
    data = json.loads(raw)
    # Ruled Dec 24: the sealed rows are not touched or inspected. This reads the practice set only.
    if data.get("dataset") != "development" or hashlib.sha256(raw).hexdigest() != PRACTICE_SHA:
        sys.exit("REFUSED: this tool reads the practice set only (cu_dev_200_v1.json, by name and by hash).")
    alias, info, unresolved, links = load()
    markets = data["markets"]
    out = collections.Counter(); by_bucket = collections.defaultdict(collections.Counter)
    per_market = []; kinds = collections.Counter(); amb = collections.Counter(); newn = collections.Counter()
    agree = collections.Counter()
    for m in markets:
        mm = as_market(m)
        try:
            mentions = ex.mentions_for(mm)
        except Exception as exc:  # the extractor met a shape it does not know
            out["markets the extractor failed on"] += 1; mentions = []
        seen = {}
        for men in mentions:
            s = men.get("surface") or men.get("name") or ""
            n = ex.norm(s)
            if n and n not in seen:
                seen[n] = (s, men.get("role") or men.get("rule"))
        states = collections.Counter()
        for n, (s, role) in seen.items():
            c = alias.get(n, set())
            if len(c) == 1:
                # "sure" is the research run's own verdict on that item (exact name, field
                # evidence, alive, no rival namesake a quarter its size). It was reached on
                # other markets, so here it says the NAME is safe, not that this market is.
                st = "one candidate" if info[next(iter(c))].get("link_confidence") == "sure" else "one candidate, itself unsure"
            else:
                st = "several candidates" if len(c) > 1 else "met before, tied to nothing" if n in unresolved else "never met"
            states[st] += 1; out["names: " + st] += 1; by_bucket[m.get("draw_bucket")]["names: " + st] += 1
            if st.startswith("one candidate"): kinds[info[next(iter(c))]["kind"]] += 1
            if st == "several candidates": amb[s] += 1
            if st == "never met": newn[s] += 1
        out["names"] += len(seen); out["markets"] += 1
        b = by_bucket[m.get("draw_bucket")]; b["markets"] += 1; b["names"] += len(seen)
        key = "markets with no name" if not seen else "markets with a name"
        out[key] += 1; b[key] += 1
        if states["one candidate"]:
            out["markets with at least one single-candidate name"] += 1; b["markets with at least one single-candidate name"] += 1
        if seen and states["one candidate"] == len(seen):
            out["markets where every name has one candidate"] += 1
        if states["several candidates"] or states["one candidate, itself unsure"]:
            out["markets with a name a model would have to settle"] += 1; b["markets with a name a model would have to settle"] += 1
        if seen and not (states["one candidate"] or states["several candidates"] or states["one candidate, itself unsure"]):
            out["markets with names but no candidate at all"] += 1; b["markets with names but no candidate at all"] += 1
        # where the research run linked this very market, do the two agree?
        rl = links.get(m["market_id"])
        if rl is not None:
            out["markets the research run also linked"] += 1
            sure = {l["wikidata_id"] for l in rl if l["status"] == "sure"}
            anyl = {l["wikidata_id"] for l in rl}
            mine = {next(iter(alias[n])) for n in seen if len(alias.get(n, ())) == 1 and info[next(iter(alias[n]))].get("link_confidence") == "sure"}
            agree["single-candidate picks"] += len(mine)
            agree["...that the run tied to this market as sure"] += len(mine & sure)
            agree["...that the run tied as unsure"] += len((mine & anyl) - sure)
            agree["...that the run did not tie to this market"] += len(mine - anyl)
            agree["sure ties of the run"] += len(sure)
            agree["...found by a single-candidate name"] += len(sure & mine)
        per_market.append((m["market_id"], m.get("title"), dict(states), [seen[n][0] for n in seen]))
    for k in sorted(out): print(f"{out[k]:6d}  {k}")
    print("by draw bucket:")
    for bk, c in by_bucket.items():
        print("  ", bk, {k: v for k, v in sorted(c.items())})
    print("single-candidate names by kind:", dict(kinds.most_common()))
    print("against the research run's own ties, on the markets both saw:")
    for k, v in agree.items(): print(f"{v:6d}  {k}")
    if detail:
        print("names with several candidates:", amb.most_common(25))
        print("names never met:", newn.most_common(40))
        for row in per_market[:25]: print("  ", row)

if __name__ == "__main__":
    main()
