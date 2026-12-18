#!/usr/bin/env python3
"""Append the round 2 section to REPORT.md (round 1's text above it is left exactly as it was)."""
from __future__ import annotations

import csv
import datetime as dt
import gzip
import json
import os
import sys

WORK = os.path.expanduser("~/.bainluck/cu-entity-seed-2026-12-08")
OUT = os.path.join(WORK, "out")
R1 = os.path.join(OUT, "r1_snapshot")
D1 = os.path.join(R1, "deliver")
D2 = os.path.join(OUT, "deliver_r2")
LOGS = os.path.join(WORK, "logs")
PT = dt.timezone(dt.timedelta(hours=-8))


def pct(x):
    return f"{100 * x:.1f}%"


def main(report_in, report_out):
    s1 = json.load(open(os.path.join(D1, "stats.json")))
    s2 = json.load(open(os.path.join(D2, "stats.json")))
    g1 = json.load(open(os.path.join(OUT, "grade_r1", "summary.json")))
    g2 = json.load(open(os.path.join(OUT, "grade_r2", "summary.json")))
    t2 = json.load(open(os.path.join(OUT, "timing_r2.json")))
    gap = json.load(open(os.path.join(OUT, "options_gap.json")))
    six = json.load(open(os.path.join(OUT, "six_recheck.json")))
    L = ["", "---", "", "# Round 2 (Wed Dec 9)", ""]
    L.append("Round 1's files and text above are unchanged. Round 2's files sit beside them with an `_r2` suffix "
             "(`entities_seed_r2.jsonl.gz`, `market_entities_r2.jsonl.gz`, `markets_r2.jsonl.gz`, `sample_300_r2.csv`, "
             "`check/round_2/`, `scripts_r2/`), plus the two Keep-or-Kill files, `connections.csv` and `rankings.csv`.\n")
    L.append("## What changed\n")
    L.append(f"1. **The fetch was finished** with the same fetcher, rate and stop rule. {t2['fetch_prose']}")
    L.append(f"2. **The names never searched in round 1 were searched**, together with the names in the newly fetched markets, at "
             f"the same Wikidata rate. {t2['search_prose']}")
    L.append("3. **The five rule fixes REPORT.md listed were applied, and nothing else:**\n"
             "   - **A — a place where the market means an event or a team.** A place gives way to an event when the title writes "
             "the name with a year after it or after \"during\" (\"rain during Coachella 2027\"); festivals and recurring events now "
             "count as events. A host *slot*, seed or berth means a team, not a location.\n"
             "   - **B — \"conference\" as a college word** now counts only when the title names no pro league or pro conference "
             "(\"Western Conference #6 Seed\" is the NBA).\n"
             "   - **C — a league as an option** is allowed when the market asks which league (\"Champions League: League of Champion\").\n"
             "   - **D — a one-word name matched without its accents** no longer counts as exact (\"Vance\" is not \"Vancé\"), and a "
             "place with fewer than 20 sitelinks is no evidence in politics.\n"
             "   - **E — a multi-sport program in a one-sport market** can be at most unsure (rule S9).\n")
    L.append("## The new numbers beside the old\n")
    L.append("| | Round 1 (Dec 8) | Round 2 (Dec 9) |")
    L.append("|---|---|---|")
    L.append(f"| Markets read (list route) | {s1['markets']:,} of 28,940 | {s2['markets']:,} (round 1's {s1['markets']:,} plus "
             f"{s2['markets'] - s1['markets']:,} read today) |")
    L.append(f"| Markets with an entity tied | {s1['markets_tied_any']:,} ({pct(s1['share_tied_any'])}) | "
             f"{s2['markets_tied_any']:,} ({pct(s2['share_tied_any'])}) |")
    L.append(f"| … with a sure link | {s1['markets_tied_sure']:,} ({pct(s1['share_tied_sure'])}) | "
             f"{s2['markets_tied_sure']:,} ({pct(s2['share_tied_sure'])}) |")
    L.append(f"| Tied, as a share of all 28,940 | {pct(s1['markets_tied_any'] / 28940)} | {pct(s2['markets_tied_any'] / 28940)} "
             f"(see note) |")
    L.append(f"| Wikidata items linked (sure) | {s1['entities_linked']:,} ({s1['entities_linked_sure']:,}) | "
             f"{s2['entities_linked']:,} ({s2['entities_linked_sure']:,}) |")
    L.append(f"| Candidate names / searched | {s1['distinct_candidate_names']:,} / {s1['names_searched']:,} | "
             f"{s2['distinct_candidate_names']:,} / {s2['names_searched']:,} |")
    L.append(f"| Unresolved (never searched) | {s1['entities_unresolved_candidates']:,} ({s1['unresolved_never_searched']:,}) | "
             f"{s2['entities_unresolved_candidates']:,} ({s2['unresolved_never_searched']:,}) |")
    L.append(f"| **Sure links correct** (200 drawn) | {pct(g1['sure']['precision_strict'])} ({g1['sure']['correct']}/200) | "
             f"**{pct(g2['sure']['precision_strict'])}** ({g2['sure']['correct']}/200) |")
    L.append(f"| Unsure links correct (100 drawn) | {pct(g1['unsure']['precision_strict'])} ({g1['unsure']['correct']}/100) | "
             f"{pct(g2['unsure']['precision_strict'])} ({g2['unsure']['correct']}/100) |")
    f1 = g1["facts_vs_page"]
    f2 = g2["facts_vs_page"]
    n1, c1 = sum(v["checked"] for v in f1.values()), sum(v["correct"] for v in f1.values())
    n2, c2 = sum(v["checked"] for v in f2.values()), sum(v["correct"] for v in f2.values())
    L.append(f"| Facts correct against the page | {c1:,} of {n1:,} | {c2:,} of {n2:,} |")
    L.append("")
    L.append(f"Weighted by markets, round 2's sure precision would read {pct(g2['sure']['market_weighted_precision_strict'])}. That "
             "is not a fair estimate. It counts every market carrying one sampled decision as wrong: \"United States\" in economics "
             "markets, which comes from the US acronym rule, sits on 469 markets, and its sampled example happened to be a "
             "\"USA 500\" stock-index market. Of those 469, 31 are \"USA 500\" index titles, where the link is wrong, and 401 are "
             "U.S. economy markets such as CPI and Treasury yields. The unweighted figure is the one to read.\n")
    L.append(f"Facts against the fresh page: round 2's 300 items carried {n2:,} checked facts, all correct but one. *Bully* "
             "(Q130702584) has two publication dates, 2025 and 2026. The seed keeps the 2026 date, which the page marks as "
             "preferred, and the checker takes the earliest, so it counts as a miss.\n")
    L.append("Round 2's 300 is a **new draw** (seed 20261209) made after the fixes, from links round 1 never sampled; round 1's "
             "sample was not reused. The grading was done the same way: three separate Claude agents, not people. Each saw only "
             "the market and the item's own page, read fresh under a new cache tag, in shuffled order and without the sure/unsure label.\n")
    L.append(f"**Note on the 28,940.** That was the list route's total on Dec 8. {t2['roster_note']}\n")
    L.append("## The six round-1 errors, checked again\n")
    L.append("| Round 1 error | Market | Round 1 link | Round 2 link | Now |")
    L.append("|---|---|---|---|---|")
    for x in six:
        L.append(f"| {x['name']} | {x['market_id']}: {x['market'][:60]} | {x['r1']} | {x['r2']} | {x['verdict']} |")
    L.append("")
    g2bad = [r for r in csv.DictReader(open(os.path.join(OUT, "grade_r2", "sample_300.csv")))
             if r["status"] == "sure" and r["link_grade"] != "correct"]
    L.append(f"**Round 2's sure links graded wrong or unclear ({len(g2bad)}):**\n")
    L.append("| Name in market | Linked to | Market | Grader's note |")
    L.append("|---|---|---|---|")
    for r in g2bad:
        L.append(f"| {r['name_in_market']} | {r['wikidata_label']} ({r['wikidata_id']}) | {r['market_name'][:70]} | {r['grade_note']} |")
    L.append("")
    L.append("## The options gap: what a full read would take\n")
    L.append(gap["prose"])
    L.append("")
    L.append("## The first things a person could see\n")
    L.append(t2["keep_kill_prose"])
    L.append("")
    L.append("## The four decisions, where this run changed what they cost\n")
    L.append(t2["decisions_prose"])
    L.append("")
    L.append("## How long round 2 took\n")
    L.append(t2["prose"])
    text = open(report_in).read().rstrip("\n") + "\n" + "\n".join(L) + "\n"
    open(report_out, "w").write(text)
    print(f"wrote {report_out}: {len(text):,} chars")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
