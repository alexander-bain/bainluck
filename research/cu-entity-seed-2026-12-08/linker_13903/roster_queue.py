"""#13903: from the all-options export, the names across the roster still worth a look-up.

Research only. No network, no model, no database. Reads `markets_all_options.jsonl.gz`
(7,300 markets, every option), runs the same linker rules and the same queue filter as on the
practice set, and writes the look-up queue for the roster.

The sealed set stays untouched: before a row is used, the export's market ids are checked
against the sealed ids (ids only, through read_all_options.ids_to_leave_out) and the tool
refuses to go on if a single one is there.

Usage: python3 -I roster_queue.py [--add-seed FILE ...] [--out DIR]
Writes lookup_queue_roster.jsonl.gz, lookup_queue_roster_dropped.jsonl.gz and
lookup_mentions_roster.jsonl.gz (rows scripts_r2/resolve.py reads).
"""
import collections, gzip, importlib.util, json, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))


def load(name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, name + ".py"))
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    return mod


fq = load("filter_queue")
lk = fq.lk
reader = load("read_all_options")


def main():
    out_dir = sys.argv[sys.argv.index("--out") + 1] if "--out" in sys.argv else HERE
    for i, a in enumerate(sys.argv):
        if a == "--add-seed":
            lk.ADDED.append(sys.argv[i + 1])
    rows = [json.loads(l) for l in gzip.open(os.path.join(HERE, "markets_all_options.jsonl.gz"), "rt") if l.strip()]
    sealed = reader.ids_to_leave_out()
    if any(int(r["market_id"]) in sealed for r in rows):
        sys.exit("REFUSED: the export holds a market from the sealed set.")
    del sealed
    markets = [{"market_id": r["market_id"], "title": r.get("name") or "", "category": r.get("category"),
                "llm_sport_category": None, "source": r.get("source"),
                "resolution_date": r.get("resolution_date"), "outcome_names": r.get("options") or []} for r in rows]
    alias, info, untied, short, _ = lk.load_catalog()
    keep, dropped, known, mentions, tally = fq.sort_names(markets, alias, info, untied, short)
    os.makedirs(out_dir, exist_ok=True)
    with gzip.open(os.path.join(out_dir, "lookup_queue_roster.jsonl.gz"), "wt") as f:
        for n, row in sorted(keep.items(), key=lambda x: (-len(x[1]["markets"]), x[1]["name"].lower())):
            f.write(json.dumps(fq.plain(row, cap=5), ensure_ascii=False) + "\n")
    with gzip.open(os.path.join(out_dir, "lookup_queue_roster_dropped.jsonl.gz"), "wt") as f:
        for n, row in sorted(dropped.items(), key=lambda x: (x[1]["reason"], x[1]["name"].lower())):
            f.write(json.dumps(fq.plain(row, cap=5), ensure_ascii=False) + "\n")
    with gzip.open(os.path.join(out_dir, "lookup_mentions_roster.jsonl.gz"), "wt") as f:
        for r in mentions:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    fq.report(keep, dropped, known, tally)
    by_field = collections.Counter()
    for row in keep.values():
        for fld in row["fields"]:
            by_field[fld] += 1
    print("names to look up, by field:", dict(by_field.most_common(14)))
    words = collections.Counter(min(len(r["name"].split()), 4) for r in keep.values())
    print("names to look up, by length in words (4 = four or more):", dict(sorted(words.items())))
    once = sum(1 for r in keep.values() if len(r["markets"]) == 1)
    print(f"{once:7d}  of the names to look up sit on one market only")


if __name__ == "__main__":
    main()
