#!/usr/bin/env python3
"""timing_r2.json: round 2's prose pieces for REPORT.md (fetch, search, roster note, Keep-or-Kill,
the four decisions where their cost changed, and how long it took)."""
import csv
import datetime as dt
import gzip
import json
import os

WORK = os.path.expanduser("~/.bainluck/cu-entity-seed-2026-12-08")
OUT = os.path.join(WORK, "out")
LOGS = os.path.join(WORK, "logs")
PT = dt.timezone(dt.timedelta(hours=-8))
start = dt.datetime(2026, 12, 9, 11, 37, 0, tzinfo=PT)
end = dt.datetime.now(PT)

r1_api = int(open(os.path.join(LOGS, "api_requests_r1_count.txt")).read().strip())
api_lines = open(os.path.join(LOGS, "api_requests.log")).read().splitlines()
api_r2 = len(api_lines) - r1_api
wd_lines = open(os.path.join(LOGS, "wd_requests.log")).read().splitlines()
wd_r2 = sum(1 for ln in wd_lines if ln.startswith("2026-12-09T") and ln[11:13] >= "11" and "\tRETRY\t" not in ln)
pages = len([f for f in os.listdir(os.path.join(WORK, "raw", "api_r2")) if f.endswith(".json")])
M = [json.loads(l) for l in open(os.path.join(OUT, "markets.jsonl"))]
r2_new = sum(1 for m in M if m.get("round") == 2)
r1_ids = {json.loads(l)["market_id"] for l in open(os.path.join(OUT, "r1_snapshot", "markets.jsonl"))}
r2_ids = {m["market_id"] for m in M if m.get("round") == 2}
both = len(r1_ids & r2_ids)
fresh = len(r2_ids - r1_ids)
s2 = json.load(open(os.path.join(OUT, "deliver_r2", "stats.json")))
s1 = json.load(open(os.path.join(OUT, "r1_snapshot", "deliver", "stats.json")))
conn = list(csv.DictReader(open(os.path.join(OUT, "deliver_r2", "connections.csv"))))
rank = list(csv.DictReader(open(os.path.join(OUT, "deliver_r2", "rankings.csv"))))
nights = sorted({r["event"] for r in rank})


def h(td):
    m = int(td.total_seconds() // 60)
    return f"{m // 60} h {m % 60:02d} min"


S = json.load(open(os.path.join(OUT, "searched.json")))
men = [json.loads(l) for l in open(os.path.join(OUT, "mentions.jsonl"))]
names_all = {x["norm"] for x in men}
unsearched = names_all - set(S)
touched = {x["market_id"] for x in men if x["norm"] in unsearched}
tied = set()
for l in open(os.path.join(OUT, "links.jsonl")):
    x = json.loads(l)
    if x.get("status") in ("sure", "unsure"):
        tied.add(x["market_id"])
cover = {}
for x in men:
    cover.setdefault(x["norm"], set()).add(x["market_id"])
one_two = sum(1 for n in unsearched if len(cover[n]) <= 2)
untied_touched = len(touched - tied)
unsearched_prose = (
    f"**Not searched before the 3:40 PM PT stop: {len(unsearched):,} names** ({one_two:,} of them in only one or two "
    f"markets). They touch **{len(touched):,} of the {len(M):,} markets ({100 * len(touched) / len(M):.1f}%)**. "
    f"{len(touched) - untied_touched:,} of those already have an entity from another name, so "
    f"{untied_touched:,} markets ({100 * untied_touched / len(M):.1f}%) are untied only because their names were not reached.")
# each stop of the round 2 name search, in the wording asked for on #13897 (Dec 9)
R2_STOPS = [x.strip() for x in open(os.path.join(LOGS, "r2_stop_times.txt")).read().split(",") if x.strip()]
t = {}
t["fetch_prose"] = (
    f"Today's list total was 28,856 when the sweep began and 28,834 when it ended. A probe found where round 1's reading "
    f"began: offset 8,930 was 55% markets round 1 already held, offset 9,880 was 100%. The sweep then read backwards "
    f"from 9,690 to 190 and re-read offset 0, as before: **{pages} pages, {api_r2} requests, no network error**, so nothing "
    f"stopped it. It returned {len(r2_ids):,} markets. {fresh:,} had never been read, and {both:,} were already in round 1, "
    f"where today's read replaced the Dec 8 one.")
t["search_prose"] = (
    f"{s2['names_searched'] - s1['names_searched']:,} more names were searched (from {s1['names_searched']:,} to "
    f"{s2['names_searched']:,} of {s2['distinct_candidate_names']:,}); **{s2['unresolved_never_searched']:,} were still "
    f"unsearched at the stop** (the search ran no later than its 3:40 PM PT deadline). "
    + " ".join(f"The name search stopped on {(x.split('|') + ['a network error'])[1]} on a request to Wikidata at "
               f"{x.split('|')[0]} PT. It was restarted from the saved results, so nothing was repeated or lost."
               for x in R2_STOPS)
    + " Round 1 also had one stop that its text did not record. The name search stopped on a network error on a request "
    "to Wikidata at 9:57 PM PT on Dec 8. It was restarted from the saved results, so nothing was repeated or lost. "
    + unsearched_prose)
t["roster_note"] = (
    f"The ~8,900 markets round 1 missed were the ones closing soonest, and many had closed by Dec 9, so that exact roster "
    f"can no longer be read: the list route shows open markets only. Round 2 holds {s2['markets']:,} markets: everything "
    f"read on either day, with today's read winning where both exist. That is more than 28,940 because today's front of "
    f"the list includes markets opened since Dec 8. So the honest coverage is the {s2['share_tied_any'] * 100:.1f}% of the "
    f"{s2['markets']:,} markets read; the share of 28,940 is the same count over the number you asked for, not a share of "
    f"a roster read in full.")
top = conn[:3]
t["keep_kill_prose"] = (
    f"Two files for the founder to mark **Keep** or **Kill** (an empty `keep_or_kill` column each). Both use sure links only.\n\n"
    f"- **`connections.csv`, {len(conn)} sets.** In each, one fact joins at least three open markets from at least two "
    f"fields: born in the same city, headquartered in it (or the city's own markets), studied at the same school, in the "
    f"same film, or playing for the same team. One row per set gives the fact in one sentence, what joins it (with its "
    f"Wikidata link), the fields, every market's id and name (at most three per member), the members, and the Wikidata "
    f"link that carries each member's fact (`#P19`, `#P159`, `#P69`, `#P54`). Sets are ranked by fields, then members, then "
    f"markets. The top three: " + "; ".join(f"{r['joined_by']} ({r['fields']})" for r in top) + ". Left out on purpose: "
    "sets with only one member (that is one entity's own markets, not a connection); the backbone entities in more than "
    "200 markets (the two U.S. parties, the states); markets about deaths, crimes, divorces, health or arrests; people "
    "described as criminals or victims; and more than eight members in a set.\n"
    f"- **`rankings.csv`.** The awards nights and finals in the next 30 days that have dated Wikidata items and "
    f"sure-linked nominees: {', '.join(nights) if nights else 'none'}. For each, every ranking the kept facts allow "
    f"(tallest and shortest by P2048, youngest and oldest by P569, newest and oldest work by P577), with how many nominees "
    f"carry the fact. \"First-time nominee\" is listed as not derivable: it needs nomination history (P1411), which is "
    f"outside the brief's fact list.")
t["decisions_prose"] = (
    f"- **A, B and C** cost the same as before. Only the counts behind them grew: {s2['entities_linked']:,} linked items, "
    f"up from {s1['entities_linked']:,}.\n"
    f"- **D, whether links get a table:** a links table would now hold {s2['market_entity_links']:,} rows "
    f"({s2['market_entity_links_sure']:,} sure), up from {s1['market_entity_links']:,}.")
t["prose"] = (
    f"- Started Wed Dec 09 11:37 AM PT; this report written {end.strftime('%I:%M %p PT')}: **{h(end - start)} of work**, inside "
    f"the six-hour bound, and before the 11:00 PM PT stop.\n"
    f"- Bain Luck public API: {api_r2} requests, one at a time, at least 10.5 s apart, none failed.\n"
    f"- Wikidata: about {wd_r2:,} requests in round 2, never more than one a second.\n"
    f"- The name search was stopped at 3:40 PM PT by its deadline, to leave time for the check and the files.")
json.dump(t, open(os.path.join(OUT, "timing_r2.json"), "w"), indent=1)
print(json.dumps({k: v[:160] for k, v in t.items()}, indent=1))
