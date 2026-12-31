#!/usr/bin/env python3
"""Build entities_seed.jsonl.gz, market_entities.jsonl.gz and stats.json."""
from __future__ import annotations

import gzip
import json
import os
import sys
from collections import Counter, defaultdict

WORK = os.path.expanduser("~/.bainluck/cu-entity-seed-2026-12-08")
OUT = os.path.join(WORK, "out")
DEST = sys.argv[1] if len(sys.argv) > 1 else os.path.join(OUT, "deliver")

REGISTRY_KIND = {  # our kind -> entities.kind (existing names reused; new ones flagged)
    "team": ("team", False), "person": ("person", False),
    "competition": ("competition", False), "event_concept": ("event_concept", False),
    "organisation": ("organisation", True), "place": ("place", True),
    "creative_work": ("creative_work", True),
}
RANK = {"sure": 0, "unsure": 1, "unresolved": 2}


def main():
    os.makedirs(DEST, exist_ok=True)
    markets = {}
    for ln in open(os.path.join(OUT, "markets.jsonl")):
        m = json.loads(ln)
        markets[m["market_id"]] = m
    links = [json.loads(ln) for ln in open(os.path.join(OUT, "links.jsonl"))]
    mentions = [json.loads(ln) for ln in open(os.path.join(OUT, "mentions.jsonl"))]
    facts = json.load(open(os.path.join(OUT, "facts.json"))) if os.path.exists(os.path.join(OUT, "facts.json")) else {}
    searched = json.load(open(os.path.join(OUT, "searched.json")))

    # ---- market x entity (dedupe per market+qid; keep best status, merge rules)
    me = {}
    unresolved_by_norm = defaultdict(lambda: {"markets": set(), "rules": Counter(), "surface": Counter(), "reason": None})
    linked_norms = set()
    for ln in links:
        if ln["status"] in ("sure", "unsure"):
            k = (ln["market_id"], ln["qid"])
            cur = me.get(k)
            if cur is None or RANK[ln["status"]] < RANK[cur["status"]]:
                me[k] = {"market_id": ln["market_id"], "wikidata_id": ln["qid"], "label": ln["label"],
                         "kind": ln["kind"], "status": ln["status"], "rules": sorted({ln["rule"]} | set(cur["rules"] if cur else [])),
                         "surfaces": sorted({ln["surface"]} | set(cur["surfaces"] if cur else [])),
                         "role": ln["role"], "why_not_sure": ln.get("reasons") or []}
            else:
                cur["rules"] = sorted(set(cur["rules"]) | {ln["rule"]})
                cur["surfaces"] = sorted(set(cur["surfaces"]) | {ln["surface"]})
            linked_norms.add(ln["norm"])
    for ln in links:
        if ln["status"] == "unresolved" and ln["norm"] not in linked_norms:
            u = unresolved_by_norm[ln["norm"]]
            u["markets"].add(ln["market_id"])
            u["rules"][ln["rule"]] += 1
            u["surface"][ln["surface"]] += 1
            u["reason"] = "searched: no Wikidata candidate of an allowed kind fits the market"
    for mn in mentions:   # never searched (time bound) -> unresolved, said so
        if mn["norm"] not in searched and mn["norm"] not in linked_norms:
            u = unresolved_by_norm[mn["norm"]]
            u["markets"].add(mn["market_id"])
            u["rules"][mn["rule"]] += 1
            u["surface"][mn["surface"]] += 1
            u["reason"] = u["reason"] or "not searched before the run's time bound"

    with gzip.open(os.path.join(DEST, "market_entities.jsonl.gz"), "wt") as f:
        for row in sorted(me.values(), key=lambda r: (r["market_id"], RANK[r["status"]], r["wikidata_id"])):
            m = markets.get(row["market_id"], {})
            f.write(json.dumps({**row, "market_name": m.get("name"), "category": m.get("category"),
                                "source": m.get("source")}, ensure_ascii=False) + "\n")

    # ---- entities
    by_q = defaultdict(lambda: {"markets": set(), "sure": 0, "unsure": 0, "surfaces": Counter(), "kind": None, "label": None})
    for row in me.values():
        e = by_q[row["wikidata_id"]]
        e["markets"].add(row["market_id"])
        e[row["status"]] += 1
        for s in row["surfaces"]:
            e["surfaces"][s] += 1
        e["kind"], e["label"] = row["kind"], row["label"]
    desc = {}
    for ln in links:
        if ln.get("qid") and ln.get("description"):
            desc[ln["qid"]] = ln["description"]
    n_linked = 0
    with gzip.open(os.path.join(DEST, "entities_seed.jsonl.gz"), "wt") as f:
        for q, e in sorted(by_q.items(), key=lambda kv: -len(kv[1]["markets"])):
            rk, new_kind = REGISTRY_KIND.get(e["kind"], (e["kind"], True))
            f.write(json.dumps({
                "entity_key": f"wikidata:{q}", "status": "linked", "wikidata_id": q,
                "wikidata_url": f"https://www.wikidata.org/wiki/{q}",
                "label": e["label"], "description": desc.get(q), "kind": rk,
                "kind_is_new_to_registry": new_kind,
                "link_confidence": "sure" if e["sure"] else "unsure",
                "market_links_sure": e["sure"], "market_links_unsure": e["unsure"],
                "markets": len(e["markets"]), "surfaces": [s for s, _ in e["surfaces"].most_common(8)],
                "facts": facts.get(q, {}),
            }, ensure_ascii=False) + "\n")
            n_linked += 1
        for n, u in sorted(unresolved_by_norm.items(), key=lambda kv: -len(kv[1]["markets"])):
            f.write(json.dumps({
                "entity_key": f"unresolved:{n}", "status": "unresolved", "wikidata_id": None,
                "surface": u["surface"].most_common(1)[0][0], "markets": len(u["markets"]),
                "rules": dict(u["rules"]), "reason": u["reason"],
                "note": "a candidate name pulled from the market by code; not confirmed to be an entity",
            }, ensure_ascii=False) + "\n")

    tied = {r["market_id"] for r in me.values()}
    tied_sure = {r["market_id"] for r in me.values() if r["status"] == "sure"}
    kinds = Counter(e["kind"] for e in by_q.values())
    kinds_sure = Counter(e["kind"] for e in by_q.values() if e["sure"])
    stats = {
        "markets": len(markets), "markets_tied_any": len(tied), "markets_tied_sure": len(tied_sure),
        "share_tied_any": round(len(tied) / max(len(markets), 1), 4),
        "share_tied_sure": round(len(tied_sure) / max(len(markets), 1), 4),
        "entities_linked": n_linked, "entities_linked_sure": sum(1 for e in by_q.values() if e["sure"]),
        "entities_unresolved_candidates": len(unresolved_by_norm),
        "unresolved_never_searched": sum(1 for u in unresolved_by_norm.values() if u["reason"].startswith("not searched")),
        "distinct_candidate_names": len({mn["norm"] for mn in mentions}),
        "names_searched": len(searched),
        "kinds_linked": dict(kinds), "kinds_linked_sure": dict(kinds_sure),
        "market_entity_links": len(me), "market_entity_links_sure": sum(1 for r in me.values() if r["status"] == "sure"),
        "by_category": {},
    }
    cat_tot, cat_tied = Counter(), Counter()
    for mid, m in markets.items():
        cat_tot[m.get("category") or "none"] += 1
        if mid in tied:
            cat_tied[m.get("category") or "none"] += 1
    stats["by_category"] = {c: {"markets": n, "tied": cat_tied[c], "share": round(cat_tied[c] / n, 3)}
                            for c, n in cat_tot.most_common()}
    json.dump(stats, open(os.path.join(DEST, "stats.json"), "w"), indent=1)
    print(json.dumps({k: v for k, v in stats.items() if k != "by_category"}, indent=1))


if __name__ == "__main__":
    main()
