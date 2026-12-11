#!/usr/bin/env python3
"""PR body and the one #13897 comment, from the same numbers as REPORT.md."""
import json
import os
import sys

WORK = os.path.expanduser("~/.bainluck/cu-entity-seed-2026-12-08")
OUT = os.path.join(WORK, "out")
DEL = os.path.join(OUT, "deliver")
pr_url = sys.argv[1] if len(sys.argv) > 1 else "PR_URL"

st = json.load(open(os.path.join(DEL, "stats.json")))
tm = json.load(open(os.path.join(OUT, "timing.json")))
r = 1
while os.path.exists(os.path.join(OUT, f"grade_r{r + 1}", "summary.json")):
    r += 1
sm = json.load(open(os.path.join(OUT, f"grade_r{r}", "summary.json")))
s, u = sm["sure"], sm["unsure"]


def pct(x):
    return f"{100 * x:.1f}%"


facts = sm["facts_vs_page"]
fact_line = ", ".join(f"{k} {pct(v['precision'])} ({v['checked']})" for k, v in sorted(facts.items(), key=lambda kv: -kv[1]["checked"]))
met = "met" if s["precision_strict"] >= 0.95 else "missed"

body = f"""**Draft, research only: nobody merges this.** Pillar: MATCHING. Ship: B, "search finds any entity" (refs #13897).

One folder, `research/cu-entity-seed-2026-12-08/`, and nothing else: no change under `backend/app` or `frontend/app`, no migration, no database read or write. The sealed test set was not opened.

**What it is.** The open markets' names and options (public list route, at most 6 requests a minute) → candidate names by code → Wikidata search and a type check, choosing between namesakes by the market's field, league and year → a fixed list of public facts with property ids → each link marked sure or unsure by a written rule.

| | |
|---|---|
| Open markets (list route total) | {tm['api_total']:,}; **{st['markets']:,} fetched** before an error stopped the fetch |
| Markets with at least one entity tied | **{st['markets_tied_any']:,} ({pct(st['share_tied_any'])})**, with a sure link {pct(st['share_tied_sure'])} |
| Wikidata items linked | **{st['entities_linked']:,}** ({st['entities_linked_sure']:,} with a sure link) |
| Unresolved candidate names | {st['entities_unresolved_candidates']:,} ({st['unresolved_never_searched']:,} never searched within the bound) |
| Link precision, sure (200 drawn) | **{pct(s['precision_strict'])}**, target 95%: {met} |
| Link precision, unsure (100 drawn) | {pct(u['precision_strict'])} |
| Fact precision vs the page | {fact_line} |

Files: `entities_seed.jsonl.gz`, `market_entities.jsonl.gz`, `sample_300.csv`, `REPORT.md`, `examples.md`, `how_to_load.md`, `scripts/`. Loading anything into the entities tables is the founder's decision; `how_to_load.md` describes it and does not do it.
"""
open(os.path.join(OUT, "pr_body.md"), "w").write(body)

comment = f"""**CU entity seed: research run, Dec 8** (draft PR {pr_url}, not for merge)

- **Markets:** the list route reported {tm['api_total']:,} open. The fetch stopped on an error after {st['markets']:,} ({pct(st['markets'] / tm['api_total'])}); the rest of this comment is about those {st['markets']:,}.
- **Tied:** {st['markets_tied_any']:,} markets ({pct(st['share_tied_any'])}) have at least one entity linked to Wikidata; {pct(st['share_tied_sure'])} have a sure link.
- **Entities:** {st['entities_linked']:,} Wikidata items linked ({st['entities_linked_sure']:,} sure). {st['entities_unresolved_candidates']:,} candidate names unresolved, {st['unresolved_never_searched']:,} of them never searched before the time bound.
- **The check (300 drawn, graded against each item's own page):** sure **{pct(s['precision_strict'])}** ({s['correct']} of {s['n']}; target 95%, {met}); unsure {pct(u['precision_strict'])} ({u['correct']} of {u['n']}). Fact precision against the page: {fact_line}.
- **Took:** {tm['active_h']} of active time ({tm['wall_h']} on the clock; the run stopped for {tm['pause_h']}, from 6:44 PM to 8:53 PM PT). {tm['wd_requests']:,} Wikidata requests, {tm['api_requests']} requests to our public API.
- **Stopped by:** {tm['stop_short']}

Loading any of it is the founder's call: `how_to_load.md` in the PR lays out the four decisions (new kinds, where the Wikidata id lives, which facts, whether links are stored).
"""
open(os.path.join(OUT, "issue_comment.md"), "w").write(comment)
print(body)
print("-----")
print(comment)
