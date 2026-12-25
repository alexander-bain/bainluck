# #13903, step 3: links by rule, on the practice set only (Dec 24, 2026)

Research, not for merge. No network, no model, no database. The sealed set is not read: both
tools check the file's hash before a single row and refuse anything but `cu_dev_200_v1.json`.

## What is here

- `link.py`: the linker. Names are pulled by code from a market's title and **every** option
  (the Dec 8 run's extractor, one folder up). A name is tied to a catalog item only when the
  name is exactly one of the item's names, the market's own field gives positive evidence for
  the item from its stored facts, the catalog rates the item sure, and no other candidate fits
  the field too. Otherwise the name is left, with the reason.
- `measure.py`: the plain look-up count (how many names have a candidate at all).
- `lookup_queue_practice.jsonl`: the 661 distinct practice-set names with no candidate. This
  is the list to look up at the public source.

Run: `python3 -I link.py ../../../backend/data/evals/cu_dev_200_v1.json --sample 60`

## Practice set: 200 markets, 1,533 names

| Where a name ends | Names | Share |
|---|---|---|
| Linked by rule | 499 | 32.6% |
| Left: the catalog's item is itself unsure | 105 | 6.8% |
| Left: nothing in the field speaks for the candidate | 106 | 6.9% |
| Left: a team's short name ("Sharks"), one team fits | 63 | 4.1% |
| Left: the field rules the candidates out | 42 | 2.7% |
| Left: several candidates fit | 6 | 0.4% |
| Left: a piece of a longer name ("Angeles") | 5 | 0.3% |
| Left: a short name several teams share | 2 | 0.1% |
| No candidate: the Dec 8 run met the name and tied it to nothing | 211 | 13.8% |
| No candidate: never met | 494 | 32.2% |

122 of the 200 markets get at least one link; in 36 every name is linked.

| Part of the practice set | Names | Linked | Left for a model or a person | No candidate |
|---|---|---|---|---|
| The 100 readers see most | 818 | 293 · 35.8% | 209 · 25.6% | 316 · 38.6% |
| The 50 spread over the roster | 546 | 138 · 25.3% | 93 · 17.0% | 315 · 57.7% |
| The pilot's 50 | 169 | 68 · 40.2% | 27 · 16.0% | 74 · 43.8% |

## How right are the links

Nobody has keyed the practice set, so there is no grade. Two things stand in for one.

1. **Against the Dec 8 run's own ties on the same markets** (its check graded 194 of 200 sure
   ties right, 97.0%; see `../REPORT.md`). The run has 152 sure ties on practice
   markets. These rules link 141 of them to the same item, link none to a different item, and
   leave 9 unlinked (2 more are names the extractor does not give here). Of 156 links made on a
   name the run also tied on that market, all 156 are the same item; in 15 of them the run
   itself had rated the tie unsure.
2. **One author's read of new links** (343 links are on names the run never tied on that
   market, mostly options past the third). First draw of 70: 69 right, 1 wrong ("Angeles", a
   piece of "Los Angeles", tied to a city in the Philippines). A rule was added for that class
   and a fresh 60 drawn: 58 right, 2 I could not settle from the catalog's own description, none
   clearly wrong. This is the author reading his own output. It is not a grade and must not
   be quoted as accuracy.

## The catalog gap

The Dec 8 run built its catalog from `/api/futures/browse`, which serves at most three
options a market. On its 29,040 markets that is 64,337 of 163,235 option names (39.4%). The other
98,898 sit on 7,398 markets and were never read. A full read is one detail request for each
of those 7,398 markets, and then a look-up for each new name.

**Not closed by this work.** On the practice set every option is already in the frozen file,
so the linker here does read them all; but 705 of 1,533 names (46.0%) still have no catalog
item, and only a look-up at the public source can give them one. That source was not
reachable from the session that wrote this. The 661 distinct names are queued in
`lookup_queue_practice.jsonl`. By shape: 349 are two words, 183 three or more, 106 one word,
16 short codes, 7 carry a digit. A read of the list shows real people, teams, films and songs
beside things that are not names at all (series lengths, award categories, "Both Teams");
no code here filters those yet.

What code alone adds without a look-up: a team's short name inside its own sport (63 names
here), and a ticker written beside its company in a title. The rest needs the public source.
