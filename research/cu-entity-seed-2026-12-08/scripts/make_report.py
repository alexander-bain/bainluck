#!/usr/bin/env python3
"""REPORT.md from stats.json, the check's summaries, namesakes.json and timing.json."""
from __future__ import annotations

import json
import os
import sys

WORK = os.path.expanduser("~/.bainluck/cu-entity-seed-2026-12-08")
OUT = os.path.join(WORK, "out")
DEL = os.path.join(OUT, "deliver")


def pct(x):
    return f"{100 * x:.1f}%"


def main():
    st = json.load(open(os.path.join(DEL, "stats.json")))
    tm = json.load(open(os.path.join(OUT, "timing.json")))
    rounds = []
    r = 1
    while os.path.exists(os.path.join(OUT, f"grade_r{r}", "summary.json")):
        rounds.append((r, json.load(open(os.path.join(OUT, f"grade_r{r}", "summary.json")))))
        r += 1
    ns = json.load(open(os.path.join(OUT, "namesakes.json")))
    final_r, final = rounds[-1] if rounds else (None, None)
    L = []
    L.append("# CU entity seed: research run, Dec 8 2026\n")
    L.append("**Pillar: MATCHING. Ship: B, \"search finds any entity\" (#13897).** A one-off research run: open markets → "
             "the people, teams, organisations, places and creative works they name → Wikidata items with a fixed list of "
             "public facts, or marked unresolved. Draft PR, not for merge. Nothing was written to production; no production "
             "database was read.\n")
    L.append("## The numbers\n")
    L.append(f"- **Open markets:** the list route reported **{tm['api_total']:,}**. The fetch stopped on an error after "
             f"{tm['api_pages']} of {tm['api_pages_planned']} pages (see *What stopped it*), so this run covers "
             f"**{st['markets']:,} markets ({pct(st['markets'] / tm['api_total'])} of the open roster)**.")
    L.append(f"- **Markets with at least one entity tied:** **{st['markets_tied_any']:,} of {st['markets']:,} "
             f"({pct(st['share_tied_any'])})**; with a *sure* link: {st['markets_tied_sure']:,} ({pct(st['share_tied_sure'])}). "
             f"Against the whole roster of {tm['api_total']:,}: {pct(st['markets_tied_any'] / tm['api_total'])}.")
    L.append(f"- **Entities linked to a Wikidata item:** **{st['entities_linked']:,}** "
             f"({st['entities_linked_sure']:,} with at least one sure link). By kind: " +
             ", ".join(f"{k} {v:,}" for k, v in sorted(st["kinds_linked"].items(), key=lambda kv: -kv[1])) + ".")
    L.append(f"- **Candidate names:** {st['distinct_candidate_names']:,} distinct names pulled by code; "
             f"{st['names_searched']:,} searched on Wikidata before the time bound; "
             f"**{st['entities_unresolved_candidates']:,} unresolved** "
             f"({st['unresolved_never_searched']:,} of them never searched because of the bound). Unresolved rows are "
             "candidates, not confirmed entities: many are phrases like \"Clean Sheets\" that are not names at all.")
    L.append(f"- **Market-entity links:** {st['market_entity_links']:,} ({st['market_entity_links_sure']:,} sure).\n")
    if final:
        s, u = final["sure"], final["unsure"]
        L.append("## The check\n")
        L.append(f"300 links drawn at random from the distinct links (one link = one name, in one field, tied to one item; "
                 f"each shown with one random market that carries it): 200 sure and 100 unsure. Each was graded against "
                 f"the Wikidata item's own page, read fresh at grading time (`Special:EntityData`), never from the "
                 f"resolver's search or query caches. Link verdicts came from three graders, each a separate Claude agent and "
                 f"not a person, who saw only the market and the page, 100 rows each in shuffled order, without the sure/unsure "
                 f"label or the rule that made it, and were told to be strict. The draw's seed was 20261208; the drawn rows, the "
                 f"graders' verdict files and the page-based fact checks are in `check/round_1/`. Facts were checked by code "
                 f"against the same fresh page, following P131 up the page chain for city and state. Two bugs in that checking "
                 f"code were fixed before the numbers below: it read Wikidata's explicit \"no end date\" on a team stint as ended, "
                 f"and it compared year-only birth dates as full dates. A year-only birth date is now also stored as just the "
                 f"year. The links, the draw and the grades were not touched.\n")
        L.append("| | n | correct | wrong | unclear | precision (unclear = wrong) | precision (unclear dropped) | weighted by markets |")
        L.append("|---|---|---|---|---|---|---|---|")
        for name, x in (("**sure**", s), ("unsure", u)):
            L.append(f"| {name} | {x['n']} | {x['correct']} | {x['wrong']} | {x['unclear']} | **{pct(x['precision_strict'])}** | "
                     f"{pct(x['precision_excl_unclear'])} | {pct(x['market_weighted_precision_strict'])} |")
        verdict = "met" if s["precision_strict"] >= 0.95 else "missed"
        L.append(f"\n**Target 95% on sure: {verdict}** (round {final_r} of {len(rounds)}).")
        if len(rounds) > 1:
            L.append("Earlier rounds (each a fresh draw, earlier samples excluded; never re-graded):")
            for rr, sm in rounds[:-1]:
                L.append(f"- round {rr}: sure {pct(sm['sure']['precision_strict'])}, unsure {pct(sm['unsure']['precision_strict'])}"
                         f" → the rule was tightened (see *Rule changes between rounds*).")
        L.append("\n**Fact precision.** *Against the page*: is each stored fact on the item's fresh page (all 300 sampled items). "
                 "*On sure links*: the fact is on the page **and** the link was graded correct, over the 200 sure links only, which "
                 "is what a reader of the sure seed would get.\n")
        L.append("| Fact | property | checked | correct vs page | on sure links (checked) |")
        L.append("|---|---|---|---|---|")
        PID = {"type": "P31", "country": "P17 / P27", "birthplace": "P19", "birthplace_city": "P19→P131",
               "birthplace_state": "P19→P131", "date_of_birth": "P569", "height_cm": "P2048", "educated_at": "P69",
               "current_team": "P54", "current_league": "P54→P118", "headquarters": "P159",
               "headquarters_city": "P159→P131", "headquarters_state": "P159→P131", "occupation": "P106",
               "league": "P118", "in_city": "P131", "in_state": "P131", "year": "P577",
               "creators": "P57/P50/P170/P86/P175/P58", "main_cast": "P161"}
        fv, fe = final["facts_vs_page"], final["facts_end_to_end_sure"]
        for k in sorted(fv, key=lambda k: -fv[k]["checked"]):
            e2e = f"{pct(fe[k]['precision'])} ({fe[k]['checked']})" if k in fe else "n/a"
            L.append(f"| {k} | {PID.get(k, '')} | {fv[k]['checked']} | {pct(fv[k]['precision'])} | {e2e} |")
        L.append("")
    L.append("## Method\n")
    L.append("1. **Markets** (`api_fetch.py`). `GET /api/futures/browse?sort=soonest&limit=200`, the only list route in "
             "`backend/app/routes/futures.py` that pages through every open market (`GET /api/futures` stops at 500). One "
             "request at a time, at least 10.5 s apart (under 6 a minute). Pages were read from the last one backwards with a "
             "10-row overlap, so a market that closes mid-sweep shifts rows into pages already read rather than past them. Every "
             "raw page is on disk. The route leaves out markets tied to a game (`event_id` set) and names with \" vs \", and shows "
             "each market's top three options only.")
    L.append("2. **Candidate names, by code** (`extract.py`). Option names that look like names: not yes/no, numbers, dates, "
             "thresholds, buckets or placeholders, with party tags stripped and \"A or B\" split only when the whole option "
             "fails. From titles: the subject before a colon (\"Steph Curry: Retirement\"); U.S. state names and district codes, "
             "but only when not part of a longer name (\"Kansas City\", \"Texas Instruments\" and \"Indiana Jones\" are not "
             "states) and never in sports, where \"Texas\" is a team; common acronyms expanded (US, UK, EU, Fed, GOP, UCL…); "
             "and runs of capitalised words, minus question words, months, market words and generic acronyms (AI, IPO, CPI, CEO, MVP, "
             "QB…). One-word phrases in titles that name a district (\"3rd Essex District\") or are market words (\"Qualifying\", \"Playoffs\") are dropped, and a quoted title is taken whole (\"The Odyssey\", not \"Odyssey\"). Trailing \"St.\" becomes \"State\" "
             "in sports. **No model was asked anything**: code found at least one candidate in all but "
             f"{tm.get('markets_no_candidate', 'a few')} markets, and the bottleneck was Wikidata's one-request-a-second limit, not "
             "extraction.")
    L.append("3. **Resolution** (`resolve.py`, `wd.py`). Names were searched most-shared first, then names in markets with "
             "nothing tied yet. Requests went one at a time, at least 1.05 s apart start to start, so under one a second, with "
             "a descriptive User-Agent. Each response is cached by request hash. Kinds come from P31 walked up P279 with the "
             "query service; namesakes are chosen by the rule below.")
    L.append("4. **Facts** (`facts.py`). One query-service read per 60 items, for exactly the brief's list, with the property id on "
             "every value: type P31; country P17 (or P27 for people); birthplace P19, plus its city and state walked up P131; "
             "date of birth P569 with its precision; height P2048 in cm; educated at P69; current team P54 (no end date, latest "
             "start, national teams skipped) and its league P118; headquarters P159 with its city and state; occupation P106; "
             "and for a work its year P577, creators (P57, P50, P170, P86, P175, P58) and the first 8 cast members P161 in the "
             "page's own order. No health, religion, ethnicity, family or address property is queried.")
    L.append("5. **The check** (`grade.py`): described above. The draw is seeded and recorded; a missed target means tighten the "
             "rule and draw a fresh 300, never re-grade or edit a drawn sample.\n")
    if final:
        import csv as _csv
        rows = list(_csv.DictReader(open(os.path.join(OUT, f"grade_r{final_r}", "sample_300.csv"))))
        bad_s = [r for r in rows if r["status"] == "sure" and r["link_grade"] != "correct"]
        bad_u = [r for r in rows if r["status"] == "unsure" and r["link_grade"] != "correct"]
        L.append("## What the check found\n")
        L.append(f"**The {len(bad_s)} sure links graded wrong**, with the grader's note:\n")
        L.append("| Name in market | Linked to | Market | Grader's note |")
        L.append("|---|---|---|---|")
        for r in bad_s:
            L.append(f"| {r['name_in_market']} | {r['wikidata_label']} ({r['wikidata_id']}) | {r['market_name'][:70]} | {r['grade_note']} |")
        L.append("\nWhat they have in common, and the rule change each points to. **None of these was applied after the check**, so the "
                 "numbers above describe exactly the shipped seed:\n"
                 "- a city or country where the market means a team or event: *Coachella* (the festival), *Scotland* (the host nation's team). "
                 "Fix: an event or national team named in the title outranks the place; a host slot is a team.\n"
                 "- a college marker that is too broad: *Portland* in an NBA \"Western Conference #6 Seed\" market passed the college rule because "
                 "\"conference\" counts as a college word. Fix: drop \"conference\" from the college markers when the title names a pro league "
                 "or a pro conference.\n"
                 "- a nickname alias beating a league: *La Liga* resolved to Costa Rica's Alajuelense (nickname \"La Liga\"), because a league "
                 "as an option was ruled out. Fix: allow a league as an option when the market asks which league.\n"
                 "- an accent-blind one-word match: *Vance* matched the French commune *Vancé*. Fix: a one-word name must match accents "
                 "too, and a small place (under 20 sitelinks) is no evidence in politics.\n"
                 "- a multi-sport program for a one-sport market: *Georgia Bulldogs* (the athletics program, not the football team). Fix: a "
                 "multi-sport club cannot be sure in a one-sport market.\n")
        L.append(f"**Unsure links graded wrong: {len(bad_u)} of {sum(1 for r in rows if r['status'] == 'unsure')}.** The usual shapes: a "
                 "city or region standing for a team (\"New England: Stage of Elimination\", \"Tampa Bay\"); a country for its national "
                 "team; a market word read as a name (\"Four\", \"Visual Media\", \"Class of Heisman\", \"JST\" the time zone); a "
                 "product or venue sharing a person's or place's name (Nvidia's *Vera Rubin*, *O'Hare* the airport); and the one "
                 "Wikidata gap (Nolan's *The Odyssey* has no English label, so only The Asylum's same-titled 2026 film can be found). "
                 "That is what unsure is for: it goes to the confirm-once queue (#13904), not into the tables.\n")
    L.append("## The rule that marks a link sure\n")
    L.append(open(os.path.join(WORK, "scripts", "RULES.md")).read())
    L.append("\n## The 30 worst namesake cases\n")
    L.append("A namesake case is a decision where two or more Wikidata items carry the market's name exactly and are of a "
             "kind we keep. Ranked by markets affected × how close the strongest rival is in sitelinks; any the check "
             "graded wrong come first.\n")
    L.append("| # | Name | Field | Markets | Chosen | Status | Rivals and why they lost |")
    L.append("|---|---|---|---|---|---|---|")
    for i, r0 in enumerate(ns[:30], 1):
        chosen = f"{r0['chosen_label']} ({r0['chosen']}, {r0['chosen_desc']})" if r0["chosen"] else "none"
        flag = " **graded wrong**" if r0["graded_wrong"] else ""
        L.append(f"| {i} | {r0['name']} | {r0['field']} | {r0['markets']} | {chosen}{flag} | {r0['status']} | "
                 f"{'<br>'.join(r0['rivals'][:2])} |")
    L.append("\n## How long it took\n")
    L.append(tm["prose"])
    L.append("\n## What stopped it, and what is missing\n")
    L.append(tm["stops"])
    L.append("\n## Files\n")
    L.append("- `entities_seed.jsonl.gz`: one row per linked Wikidata item (kind, label, link confidence, the names markets use, "
             "facts with property ids), then one row per unresolved candidate name with its reason.\n"
             "- `market_entities.jsonl.gz`: one row per market and linked item, with the rule(s) that pulled the name "
             "(`option`, `title_span`, `title_colon`, `title_quoted`, `title_state`, `title_acronym`, `option_split`), sure or unsure, and "
             "the rules a non-sure link failed.\n"
             "- `sample_300.csv`: the graded draw (one round was needed); `check/round_1/` holds its raw pieces.\n"
             "- `markets.jsonl.gz`: the 20,020 fetched markets with the options the list route showed.\n"
             "- `examples.md`, `how_to_load.md`.\n"
             "- `scripts/`: the code that produced all of it (stdlib Python; Wikidata responses cached on disk by request hash).")
    open(os.path.join(DEL, "REPORT.md"), "w").write("\n".join(L) + "\n")
    print("\n".join(L)[:3000])


if __name__ == "__main__":
    main()
