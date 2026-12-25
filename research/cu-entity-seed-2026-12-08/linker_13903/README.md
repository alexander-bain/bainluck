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
- `filter_queue.py`: the second pass over names with no catalog item. It keeps what is worth
  a look-up, drops what is obviously not a name (reason kept), and takes compounds apart.
- `lookup_queue_practice.jsonl`: the 519 distinct practice-set names to look up, each with
  its markets, fields and any hint ("by Bruno Mars"). `lookup_queue_practice_dropped.jsonl`:
  the 163 dropped, each with its reason. `lookup_mentions_practice.jsonl`: the same names as
  rows `scripts_r2/resolve.py` reads.
- `read_all_options.py`: reads every option of the 7,398 markets the Dec 8 run saw in part,
  from the public API, skipping the sealed set's markets. `plan` needs no network.

Run: `python3 -I link.py ../../../backend/data/evals/cu_dev_200_v1.json --sample 60`

## Practice set: 200 markets, 1,533 names

| Where a name ends | Names | Share |
|---|---|---|
| Linked by rule | 501 | 32.7% |
| Left: the catalog's item is itself unsure | 105 | 6.8% |
| Left: nothing in the field speaks for the candidate | 106 | 6.9% |
| Left: a team's short name ("Sharks"), one team fits | 63 | 4.1% |
| Left: the field rules the candidates out | 42 | 2.7% |
| Left: several candidates fit | 6 | 0.4% |
| Left: a piece of a longer name ("Angeles") | 5 | 0.3% |
| Left: a short name several teams share | 2 | 0.1% |
| No candidate: the Dec 8 run met the name and tied it to nothing | 209 | 13.6% |
| No candidate: never met | 494 | 32.2% |

122 of the 200 markets get at least one link; in 36 every name is linked. (499 before the
ticker rule was corrected to drop a sentence's opening word: "Will Micron Technology, Inc. (MU)".)

| Part of the practice set | Names | Linked | Left for a model or a person | No candidate |
|---|---|---|---|---|
| The 100 readers see most | 818 | 295 · 36.1% | 209 · 25.6% | 314 · 38.4% |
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
so the linker here does read them all; but 703 of 1,533 names (45.9%) still have no catalog
item, and only a look-up at the public source can give them one. That source was not
reachable from the session that wrote this. `filter_queue.py` then sorts the
names with no item (661 distinct before it ran):

| What happens to a name | Distinct names |
|---|---|
| Stays in the look-up queue | 492 |
| Added to the queue as a part of a compound ("Aperture", by Harry Styles) | 27 |
| **Look-up queue** | **519** |
| Leaves: dropped with a reason, or a compound taken apart | 167 |
| Leaves: now linked by the corrected ticker rule (MU, COIN) | 2 |

Dropped by rule, most first: a word the market uses about itself ("Both Teams", "Spread",
"Hairstyling") 45; "work - artist" options taken apart 26; coalition codes ("S + MP + C") 18;
match-ups taken apart 11; a city with a team's initial ("New York Y") 9; a name with a market
word after it ("Pisa SC Exact Score") 9; award category headers ("Best Rap Song") 8; rank
ranges 7; stand-in options ("Fighter B") 6; and smaller classes. Yes/No, Other, Field and
plain number or date thresholds never reach this stage: the Dec 8 extractor already removes
them. The filter errs toward keeping. Still in the queue and doubtful: single surnames from
pairs ("Stevens"), nationality words ("French"), title pieces ("Billboard Hot"), office
titles ("Press Secretary").

**The full read.** `python3 -I read_all_options.py plan` reports 7,398 markets read in part,
98 left out as sealed, 7,300 to read: about 21.3 hours at the Dec 8 run's 6 requests a
minute. A trial of 6 markets returned every option the page reported (1,860 names). A lane
with database access can do the same in one query; this script is for when there is none.

What code alone adds without a look-up: a team's short name inside its own sport (63 names
here), and a ticker written beside its company in a title. The rest needs the public source.
