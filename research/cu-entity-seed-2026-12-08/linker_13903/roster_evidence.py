"""#13903, plan C groundwork: what a market's own option list says about a name with no item.

Research only. No network, no model, no database. Export only (sealed ids checked absent).

A golf field with 150 options tied to golfers says the other 54 options are golfers too.
This measures how often a name with no catalog item sits in such a list, and tests the idea
on names whose answer is known: hide one linked option, ask the rest of its list what kind it
is, and compare.

Usage: python3 -I roster_evidence.py [--add-seed FILE ...]
"""
import collections, gzip, json, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import importlib.util


def load(name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, name + ".py"))
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    return mod


fq = load("filter_queue"); lk = fq.lk; ex = lk.ex
reader = load("read_all_options")
STRONG_N, STRONG_SHARE = 5, 0.8


def main():
    for i, a in enumerate(sys.argv):
        if a == "--add-seed":
            lk.ADDED.append(sys.argv[i + 1])
    rows = [json.loads(l) for l in gzip.open(os.path.join(HERE, "markets_all_options.jsonl.gz"), "rt") if l.strip()]
    sealed = reader.ids_to_leave_out()
    if any(int(r["market_id"]) in sealed for r in rows):
        sys.exit("REFUSED: the export holds a market from the sealed set.")
    del sealed
    alias, info, untied, short, _ = lk.load_catalog()
    tier_names = collections.Counter(); tier_distinct = {}
    kind_of_strong = collections.Counter(); field_of_strong = collections.Counter()
    loo = collections.Counter(); title_names = 0
    order = {"strong list": 0, "weak list": 1, "no list evidence": 2, "title name": 3}
    for r in rows:
        m = {"market_id": r["market_id"], "title": r.get("name") or "", "category": r.get("category"),
             "llm_sport_category": None, "outcome_names": r.get("options") or []}
        tick = lk.tickers_in(m["title"], alias, info)
        linked_kinds, open_names = [], []
        seen = set()
        for men in ex.mentions_for(lk.as_market(m)):
            if men["norm"] in seen:
                continue
            seen.add(men["norm"])
            outcome, q, _ = lk.decide(men["surface"], men.get("role") or "title", m, alias, info, untied, short, tick)
            is_option = men.get("rule") == "option"
            if outcome == "linked" and is_option:
                linked_kinds.append(info[q]["kind"])
            elif outcome.startswith("no candidate"):
                if fq.verdict(men["surface"], men, m, None)[0] != "keep":
                    continue
                open_names.append((men["norm"], is_option))
        counts = collections.Counter(linked_kinds)
        top, top_n = (counts.most_common(1)[0] if counts else (None, 0))
        n = len(linked_kinds)
        if n >= STRONG_N and top_n / n >= STRONG_SHARE:
            tier = "strong list"
        elif n >= 2 and top_n / n >= STRONG_SHARE:
            tier = "weak list"
        else:
            tier = "no list evidence"
        for norm, is_option in open_names:
            t = tier if is_option else "title name"
            tier_names[t] += 1
            key = (norm, lk.field_of(m)[1])
            if key not in tier_distinct or order[t] < order[tier_distinct[key]]:
                tier_distinct[key] = t
            if t == "strong list":
                kind_of_strong[top] += 1; field_of_strong[lk.field_of(m)[1]] += 1
        # the test on known answers: hide each linked option in turn
        if n >= STRONG_N + 1:
            for k in linked_kinds:
                rest = counts.copy(); rest[k] -= 1
                rtop, rn = rest.most_common(1)[0]
                if rn / (n - 1) >= STRONG_SHARE:
                    loo["asked"] += 1
                    loo["right" if rtop == k else "wrong: said " + rtop + ", was " + k] += 1
    total = sum(tier_names.values())
    print(f"{total:7d}  names with no item, worth a look-up (counted once a market)")
    for t in order:
        print(f"{tier_names[t]:7d}  {t}  ({100*tier_names[t]/total:.1f}%)")
    dist = collections.Counter(tier_distinct.values())
    print(f"{len(tier_distinct):7d}  distinct (name, field) pairs; best evidence each:", dict(dist))
    print("strong lists say the name is a:", dict(kind_of_strong.most_common()))
    print("strong-list names by field:", dict(field_of_strong.most_common(12)))
    print(f"test on known answers: asked {loo['asked']}, right {loo['right']} ({100*loo['right']/max(1,loo['asked']):.2f}%)")
    for k, v in loo.most_common():
        if k.startswith("wrong"):
            print(f"        {v:6d}  {k}")


if __name__ == "__main__":
    main()
