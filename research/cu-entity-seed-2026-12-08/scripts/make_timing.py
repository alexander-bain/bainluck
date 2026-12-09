#!/usr/bin/env python3
"""timing.json: wall clock, sleep gap, active time, request counts, and where the fetch stopped."""
import datetime as dt
import glob
import json
import os
import sys

WORK = os.path.expanduser("~/.bainluck/cu-entity-seed-2026-12-08")
OUT = os.path.join(WORK, "out")
LOGS = os.path.join(WORK, "logs")
PT = dt.timezone(dt.timedelta(hours=-8))

start = dt.datetime(2026, 12, 8, 18, 3, 21, tzinfo=PT)          # first `date` of the run
sleep_from = dt.datetime(2026, 12, 8, 18, 44, 55, tzinfo=PT)     # pmset: Clamshell Sleep
sleep_to = dt.datetime(2026, 12, 8, 20, 53, 48, tzinfo=PT)       # pmset: DarkWake to FullWake (AC)
end = dt.datetime.now(PT) if len(sys.argv) < 2 else dt.datetime.fromisoformat(sys.argv[1])
wall = end - start
slept = sleep_to - sleep_from
active = wall - slept


def h(td):
    m = int(td.total_seconds() // 60)
    return f"{m // 60} h {m % 60:02d} min"


api_ok = sum(1 for _ in open(os.path.join(LOGS, "api_requests.log")))
wd_n = sum(1 for _ in open(os.path.join(LOGS, "wd_requests.log")))
wd_retry = sum(1 for ln in open(os.path.join(LOGS, "wd_requests.log")) if "\tRETRY\t" in ln)
pages = len(glob.glob(os.path.join(WORK, "raw", "api", "browse_soonest_o*.json")))
markets = sum(1 for _ in open(os.path.join(OUT, "markets.jsonl")))
nocand = markets - len({json.loads(l)["market_id"] for l in open(os.path.join(OUT, "mentions.jsonl"))})
stop_line = open(os.path.join(LOGS, "api_stop.txt")).read().strip().splitlines()[0]

t = {
    "start_pt": start.strftime("%a %b %d %I:%M %p PT"), "end_pt": end.strftime("%a %b %d %I:%M %p PT"),
    "wall_h": h(wall), "sleep_h": h(slept), "active_h": h(active),
    "api_requests": api_ok + 1, "api_pages": pages, "api_pages_planned": 152 + 1, "api_total": 28940,
    "wd_requests": wd_n - wd_retry, "wd_retries": wd_retry, "markets_no_candidate": nocand,
}
t["prose"] = (
    f"- Started {t['start_pt']}; finished {t['end_pt']}: **{t['wall_h']} on the clock, {t['active_h']} of active time**. "
    f"The Mac slept with its lid shut from 6:44 PM to 8:53 PM PT ({t['sleep_h']}, from `pmset -g log`), so active time is the "
    "clock minus that gap. The brief's six-hour bound was counted on active time.\n"
    f"- Bain Luck public API: {t['api_requests']} requests (one failed), one at a time, at least 10.5 s apart.\n"
    f"- Wikidata: {t['wd_requests']:,} requests, at least 1.05 s apart start to start, {t['wd_retries']} retried once after a "
    "connection reset. That covers the search API, full-text search, query service and, for the check, fresh page reads.\n"
    "- The name search was stopped at 12:25 AM PT by a timer, to leave time for the check (see below).")
t["stop_short"] = ("the market fetch, on its first error (a connection reset on the sweep's 106th of 152 pages, offset 8,930, 9:58 PM PT); "
                   "per the brief it was not retried. The name search was stopped at 12:25 AM PT to keep time for the check.")
t["stops"] = (
    f"1. **The market fetch stopped on its first error, as the brief says to.** `{stop_line}` That was the 106th of the "
    "reverse sweep's 152 pages. Wikidata reset the same way within the same minute, so it was most likely the Mac's network, not "
    "our API, but the rule is stop on any error, so the fetch was not retried and no other request was made to our API "
    f"after it. **Covered:** offsets 0–199 and 9,120–28,940 of the soonest-first order, {markets:,} markets. **Never "
    "fetched:** offsets 200–8,929, the roughly 8,900 markets that close soonest after the first 200. To resume, run "
    "`python3 scripts/api_fetch.py browse` again: pages already on disk are skipped, so it costs only the 47 missing pages "
    "and the final re-read of the first page.\n"
    "2. **The list route shows only each market's top three options.** 4,741 fetched markets hide 64,306 option names below "
    "their third. The plan was one detail read each for the award, championship and candidate fields; the fetch stop ruled "
    "that out. So an award's or a championship's full field is in the seed only where it shows in some title or top three.\n"
    "3. **Markets tied to a game** (`event_id` set) and names with \" vs \" are not on the list route at all, so game markets "
    "are not in this seed.\n"
    "4. **The name search stopped before every name was searched** (12:25 AM PT, to keep time for the check). Names were taken "
    "most-shared first, then names in markets with nothing tied, so the unsearched remainder is mostly names in single "
    "markets that already have an entity. Each such name is in `entities_seed.jsonl.gz` as unresolved, \"not searched before "
    "the run's time bound\".\n"
    "5. **No model was asked anything.** Code found a candidate name in all but "
    f"{nocand} markets; the limit was Wikidata's request rate, not extraction.")
json.dump(t, open(os.path.join(OUT, "timing.json"), "w"), indent=1)
print(json.dumps({k: v for k, v in t.items() if k not in ("prose", "stops")}, indent=1))
