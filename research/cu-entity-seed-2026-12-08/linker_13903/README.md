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
| Stays in the look-up queue | 497 |
| Added to the queue as a part of a compound ("Aperture", by Harry Styles) | 22 |
| **Look-up queue** | **519** |
| Leaves: dropped with a reason, or a compound taken apart | 162 |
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

## After the look-ups and the export (Dec 24, late)

Another lane added two things to this folder: `practice_519_wd/` (the 519 queued practice
names looked up at the public source with the Dec 8 resolver: 304 found an item, 224 of them
rated sure; 213 found none) and `markets_all_options.jsonl.gz` (every option of the 7,300
non-sealed markets the Dec 8 run read in part, from a read-only database export: 121,942
option names).

**Practice set again, with the new items added** (`link.py ... --add-seed
practice_519_wd/entities_seed.jsonl.gz`):

| Where a name ends | Before | After |
|---|---|---|
| Linked by rule | 501 · 32.7% | 719 · 46.9% |
| Left for a model or a person (a candidate exists) | 329 · 21.5% | 407 · 26.5% |
| No catalog item | 703 · 45.9% | 407 · 26.5% |

Markets with at least one link: 122 to 134. Against the Dec 8 run nothing moved (141 of 152
sure ties the same item, none different). All 218 new links are the item the other lane's
resolver also chose on that market, and it rated every one of them sure; that is agreement
between two readers of the same look-up, not an independent check. The author read 156 of the
218 and found none wrong. Of the resolver's 77 unsure ties, these rules link none.

This is not a forecast for unseen markets: the look-ups were made for exactly these names.
What it shows is the ceiling the public source gives. 213 of 519 names found nothing: show
contestants, club professionals in a golf field, songs and albums too new to have a page,
and college teams where the resolver saw candidates (10 each for "Georgia Tech", "Kennesaw
State") but none fit by its rule. Those last are for a model to settle; the rest need an item
of our own.

**The roster** (`roster_queue.py`, same rules, export only, sealed ids checked absent):

| 7,300 markets, 95,955 names | Names | Share |
|---|---|---|
| Linked by rule | 32,233 | 33.6% |
| Left for a model or a person (a candidate exists) | 22,565 | 23.5% |
| No catalog item | 41,157 | 42.9% |

The names with no item come to **16,196 distinct names to look up** (`lookup_queue_roster.jsonl.gz`;
as resolver rows, 35,036, in `lookup_mentions_roster.jsonl.gz`) and 3,827 dropped with a
reason. 10,942 of the 16,196 sit on one market only; 1,265 sit on five or more.

The roster showed classes the practice set does not have, and the filter gained rules for
them: "Houston beats San Francisco" (taken apart like a match-up), a player with a prop line
("Lamar Jackson 20.0+"), a team's defence ("Bears D/ST"), an actor with the role, a state with
a party word ("Nevada Republican"), currency pairs, and stat words ("Receiving Yards"). With
those rules the practice queue would be 518, one fewer ("South Carolina Republican"); the
practice files here are left as they were looked up. The roster queue has had one read of
its most frequent names and one random draw, not a full review: expect more non-names in it.

## The on-paper minting run (Dec 24, night)

`mint_dry_run.py` applies `PLAN-provisional-entities.md` and stores nothing. Outputs are in
`mint_dry_run/`: the would-be entities, their groups, every decision, the unknown lists for
the model's one question, and `grade_sheet.jsonl` with `GRADING.md` for an independent lane.

**Practice set, end to end** (every name here was looked up). 237 names with no item reached
a decision:

| Decision | Names |
|---|---|
| Title name: never minted by code | 91 |
| Mint (73 distinct entities: 48 people, 21 works, 3 teams, 1 act) | 81 |
| Its list is unknown: one model question for the list (10 lists) | 26 |
| Candidates remain: the model picks one or none | 20 |
| Link by narrow fit | 13 |
| The maker named beside a work, or a word someone might say | 6 |

The 73 entities are: a show's 20 contestants and one duo, a golf field's 26 entrants, 18
nominated recordings of one ceremony, 3 films of another, 3 clubs, 2 candidates in an
election. Eight sit on two markets and are one entity each.

The author's read, not a grade. The 13 links look right, the Højgaard brothers and
"Sergio Garcia" among them, which an exact-name rule alone would miss. Among the mints, some
are things the public source does have and the look-up missed: three well-known clubs under
their short names, and golfers written with initials. Each is still one real thing of the
stated kind, and is marked to be looked up again under the other spellings.

**Roster export.** 7,157 entities on paper and 707 groups, but only 102 of those names have
been looked up. The figure is a ceiling: most well-known names will be tied to a public item
once their look-up runs. 1,085 list families (9,852 names on 1,337 markets) are unknown and
wait for the model's one question; none has been asked.

Not done: any model call; any stored data; the grading; the sealed set.

## After the look-ups for the names on five or more markets (Dec 24, late night)

`roster_5plus_1265_wd/` (another lane): 1,265 names looked up, 703 found an item (604 rated
sure), 567 found none.

**Roster linker with them added:** linked 36,777 of 95,955 names (38.3%, from 33.6%); left
for a model or a person 24,676; no catalog item 34,502 (36.0%, from 42.9%). The practice set
does not move (719 of 1,533): its names were already looked up.

**On-paper minting, roster** (`mint_dry_run.py roster --lookups practice_519_wd --lookups
roster_5plus_1265_wd`): 1,551 names linked by narrow fit (97 distinct name-and-item pairs,
mostly a club or college team under its short name); 1,463 names minted after a look-up (227
distinct entities); 655 where candidates remain for the model; 8,339 still waiting for a
look-up; 9,415 names in 1,034 unknown list families waiting for the model's one question.

**What the larger run caught, now fixed in the tool.** A short name was tied to the women's
side or the reserves when that was the only team of the right sport the look-up saw: the
side must now match the market. A contestant was minted twice when two markets worded the
same show differently: the scope is now the show and its season, read from either wording.
One film was minted once per ceremony: a work is now kept apart by its medium, with its year
and maker as facts, and flagged when years lie far apart or makers differ.

**Known and not fixed.** On the roster 298 people and 31 works still appear under more than
one scope. For people it is the same person across sibling markets worded differently ("...
election" and "... election first round winner"): the export has no market-family id, which
the product has. For works it is a list with no category header beside one with. Neither
joins two different things; both file one thing twice.

`type_lists.py` is the capped list question for a lane that holds the model key (ruled Dec
24). `mint_dry_run/grade_sheet.jsonl` is redrawn: 400 rows.

## The list question, first pass (Dec 25, early)

A lane with the model key ran `type_lists.py` on 1,043 lists (`mint_dry_run/list_answers.jsonl`,
its record, left as pushed). 830 replies were a sure answer. Two faults, both in the script as
first written, not in the lane's run:

- **193 replies never reached their answer.** The model explained itself first and the
  60-token allowance ran out, or the reply came back empty. The script recorded these as
  "not sure", which they are not.
- **59 lists were several different markets under one title head.** "MLS" held a list of
  players and a list of clubs; one answer cannot serve both.

`mint_dry_run/list_answers_by_title.jsonl` carries over the 791 answers that are sound (one
market title each, a parsed answer). The script now asks per market title, allows 150 tokens,
tells the model to answer first and not explain, reads the last JSON object in a reply, and
asks a list at most twice in all. 456 lists (2,615 names) are left for a second pass.

**Dry run with the 791 answers** (roster): 11,093 entities on paper, 5,181 of them typed by
the model's answer; 392 names in lists the model says hold no names; 2,972 names still in
unknown lists. Most of the 11,093 have not been looked up, so the figure is still a ceiling.
`grade_sheet.jsonl` is untouched: it has no row typed by the model, so its grading stands
whatever the second pass returns. The model's answers need their own check.

## Everything folded in (Dec 25, morning)

Landed overnight from other lanes: the list question's second pass (1,246 lists answered in
all, 1,140 sure), three look-up folders (`roster_5plus_1265_wd`, `roster_3to4_1400_wd`,
`roster_2_2582_wd`: every name on two or more markets), and an independent blind grade of the
400-row sheet: **part A 297 of 300 (99.0%)**, 96 of 96 links and 201 of 204 mints; part B 58
of 100.

**The three misses, and part B, fixed by rule.** Two mints were kept apart by one market's
title, so the same person in a second market would be filed twice: outside sport and shows
the scope is now the domain (politics, entertainment, business). One was a product in a list
of people: a person minted by code must be written like a person's name. Part B's 42 misses
were the same scope fault plus a work with no medium, "Name - Role" read as a song and its
singer, a capital "X" read as "and", and a tournament's "Season 30" read as a show. 38 of the
42 are now decided differently; every one of the 58 right rows and of the 297 right part-A
rows is decided exactly as graded (`check_against_grades.py`, same inputs as the sheet).

**Full roster** (`mint_dry_run.py roster --full …`: 28,830 markets, the sealed ones left out;
7,300 from the export and 21,530 the Dec 8 run read whole). 144,745 names: 73,652 linked by
rule, 32,479 left for a model or a person, 38,614 with no catalog item.

| Distinct market-and-entity links exported (`full_market_entities.jsonl.gz`) | Links | Markets | Entities |
|---|---|---|---|
| To a public item (72,602 by rule, 2,252 by narrow fit) | 74,854 | 21,271 | 7,322 |
| To our own entity, its look-up run | 2,930 | 828 | 875 |
| To our own entity, its look-up pending (names on one market) | 7,236 | 1,088 | 7,236 |
| **All** | **85,020** | **21,437 of 28,830** | **15,433** |

**What is still open.** 11,349 names only in a title (never minted by code); 7,266 names on
one market that have never been looked up; 1,353 where candidates remain for a model; 32,479
names with a candidate the plain rule will not take (the model's pick-or-abstain); 597 names
in 234 lists not yet asked and 542 where the model would not say; 7,393 markets with no link.
The plain rule's links have agreement with the Dec 8 run behind them but no independent
grade. The look-up misses things the public source has (a well-known series was minted
because the search never returned it): our own entity for such a name is one real thing of
the right kind, and is promoted when a later look-up finds the item. The sealed 300 has not
been measured.

`grade_sample_model_typed.py` draws `mint_dry_run/grade_sheet_model_typed.jsonl` (300 rows)
with `mint_dry_run/GRADING-model-typed.md`. `PRODUCTION-OUTLINE.md` is the outline of the
step into the product.

## Dec 25, second round: the model-typed sheet's misses

An independent lane graded `grade_sheet_model_typed.jsonl` at **268 of 300 (89.3%)**, below
the 98% bar: 9 rows were not one real thing (all stand-ins such as "Placeholder R"), 2 had the
wrong kind, 21 only the wrong scope. `mint_dry_run.py` was changed for each class:

| Miss | Rows | Rule now |
|---|---|---|
| A stand-in ("Placeholder R", "placeholder H"; also "Company Q") | 9 | never minted; a catch-all ("None of these", "Any team", "Position abolished"), two people joined by "or" and two names joined by " / " go the same way |
| A solo musician in a festival's list the model called organisations (Jack White) | 1 | an act in a headliner, line-up or festival list is not minted by code: a person or a band is the model's question |
| A product in a list of brands (ChatGPT) | 1 | a list of brands or products is not minted by code, unless the title calls its members companies |
| A company filed under the market's subject (politics, tennis) | 7 | an organisation is `business` when the title calls the list companies, stocks or brands, or is about a deal, a stake or a job; `politics` when it is about an election or parties; its sport only when neither |
| A party filed under soccer ("Barcelona City Council Election") | 1 | a council, mayoral or parliamentary election is politics whatever field the market carries |
| A contestant without the show ("The Voice S30: Winner?") | 3 | "S30" beside a show-list word is read as "Season 30", the same scope as the long form |
| A season, film or game under the wrong medium | 10 | the word for the medium comes before a platform's name ("Most viewed movie on Netflix" is films); an option that says "Season 23" is a series; "#1 Searched Game" is games; "Best Adaptation" at a game award is a film or a series, never the game, and is left to the model when the name does not say which |

Found while reading, not on the sheet: a list of people in a business or entertainment market
takes the trade its title names (an actor in a search-trends market is `entertainment`, a
chief executive in a magazine's award is `business`; a politics market keeps its people in
politics); "Best Performance" outside a music award is a performer, not a recording
(11 names were minted as recordings); a character in a film ("Who will die in …") is not
minted as a person; and a name with an alias or a ticker in brackets ("NVIDIA (NVDA)",
"Nuevas Ideas (NI)") is the name before the brackets: the plain rule gets that name first, so
a company the catalog has is tied to its public item and never minted beside it.

**No regression.** `check_against_grades.py`: all 297 right rows of the first sheet's part A
are decided exactly as graded (96 linked, 201 minted). `check_against_model_typed_grades.py`
(new): of the 268 right rows 264 are decided as graded and 4 are no longer minted (a ticker in
brackets: one is now tied to its public item, three have a candidate the plain rule will not
take); none is minted under another kind or scope. All 32 wrong rows are decided differently.

**Coverage, apart from precision** (full roster, 28,830 markets, sealed ones left out):

| | Before | Now |
|---|---|---|
| Distinct market-and-entity links | 85,020 | 84,855 |
| To a public item | 74,854 | 74,878 (24 more: brackets dropped) |
| To our own entity, looked up | 2,930 links, 875 entities | 2,865 links, 804 entities |
| To our own entity, look-up pending | 7,236 links | 7,112 links |
| Entities on paper | 8,111 | 7,915 |
| Markets with at least one link | 21,437 | 21,432 |

189 names are no longer minted: 117 stand-ins, 21 characters, 17 acts, 14 brands, 5
catch-alls, 4 joined by "or", 1 of unknown medium, and the bracketed names now tied or left
to the model. 124 names changed kind or scope. The plain rule (`link.py`) is not touched: its
72,602 links are being graded from the sheet drawn before this round.

**Anthropic, NVIDIA, AMD, CoreWeave (#16673).** Every written form goes to one public item
and none is minted: Anthropic 227 of the 233 markets that name it, NVIDIA 235 of 265
("NVIDIA", "Nvidia" and "NVIDIA (NVDA)"), AMD 23 of 23 ("AMD" and "Advanced Micro Devices"),
CoreWeave 32 of 32. The 36 untied markets are the plain rule's: a company named in a title
of a politics or entertainment market with no evidence for it there, or a longer phrase taken
as the name ("Another NVIDIA", "NVIDIA Chair Harvey Jones"). Tying those is a new kind of link
that would need its own grade, and the plain rule is held still while its sheet is graded.

**The second sheet.** `grade_sample_model_typed_v2.py` draws
`mint_dry_run/grade_sheet_model_typed_v2.jsonl` (300 rows) with
`mint_dry_run/GRADING-model-typed-v2.md`. Of 3,628 model-typed entities it leaves out 1,793
that share a market or a name with the first sheet and 938 on a market the author read while
writing these rules (a hash of the market id cut the markets in two before the rules were
written; the author read only one half). The pool is 897: the draw is 116 people, 115 teams,
44 organisations and 25 works. The author has not read its rows.

## Dec 25, third round: the two packages that wait for the gates

**The sealed 300 (`SEALED-300.md`, `sealed_300.py`, `sealed_300_selftest.py`).** The sealed
set has inputs and no answer key, so the measurement is the frozen linker run once over its
300 markets by a lane that is not the author, and its ties graded blind. The runner refuses
the shot unless a freeze file matches the hash of every rule file and input, no receipt exists,
the set is the one the manifest names and the runner is not the author; rows are written only
outside the repository. Tested on made-up rows (`sealed_300_selftest.py`, 32 checks, the
sealed command included, against a made-up set and manifest) and rehearsed on the practice
set (814 ties, the same as the dry run). The author has opened no sealed row.

`SEALED-300-FREEZE.json` was written once the second model-typed sheet came back graded
(295 of 300 right by the grading lane's answers file; the Checker's own count is theirs to
post). It pins the 44 rule and input files as they stood for that sheet. The author has not
read the five rows that missed and changes no rule from them: a change to any frozen file
means a new freeze and a third sheet before the shot.

**The export (`export_catalog.py`, `export_catalog_selftest.py`, `export/`).** It writes the
two files a production load reads, in the loader's own shapes, and loads nothing.

| | Wave 1 | Held for wave 2 (model-typed) |
|---|---|---|
| Entities | 7,874 (7,322 public items, 552 of our own with a look-up run, typed by code) | 317 of our own |
| Market-and-entity ties | 77,036 on 21,286 markets | 683 on 212 markets |

`--include-model-typed` moves wave 2 into wave 1 once the second sheet clears the bar: 8,126
entities and 77,719 ties, of which the loader's planner would take 7,852 and 75,585 against an
empty registry (more of the model-typed teams share a name with another row). The 24
ties made by dropping a ticker or alias in brackets are ungraded and left out unless
`--include-bracket-ties`; the 7,112 ties whose look-up is pending are in neither wave; the
sealed 300 are in neither (the dry run leaves them out). The same inputs give the same bytes,
and the manifest pins both hashes.

**What the loader would take of wave 1** (the product's own planner, against an empty
registry, so an upper bound): 7,710 of the 7,874 entities and 75,520 of the 77,036 ties. 164
entities are skipped because two rows of the file share their main name (the same school in
two sports, a work and its namesake), and 1,516 ties point at one of those. That is the
loader's rule doing what it was built for: a name two entities share resolves to neither.
Production already holds the seeded teams and athletes, so the real number is lower, and only
the attended dry run on production can give it: a public item whose name a seeded row of the
same kind already carries is skipped until that row is promoted to the public id.

`export/` holds a preview made from this commit's dry run. It is not the file to load: the
rules are not frozen. The files for `backend/data/entities/` are generated again from the
frozen commit.


## Round 4 (Dec 25): the plain rule tightened from the practice sheet, and a fresh holdout

The sealed shot came back 390 of 400 (97.50%), short by two; all ten misses were plain-rule
links to a public item. No sealed row was read. `link.py` was tightened from the eight rows
graded wrong on the practice sheet (`grade_sheet_plain_rule`, graded at `bcad8bdf59`).

Most of those misses come from a surface the Dec 8 resolver learned wrongly ("NG" as a
country, from natural-gas markets), so backing from the same field cannot tell them apart.
`refuse()` therefore declines whole classes after the plain rule has found its one item:

| the graded miss | the refusal | links it removes, full roster |
|---|---|---|
| NG, PRI | 2 to 3 capitals tied to a place, bar a short list (US, UK, EU, ...) | 128 |
| (same class) | a title name the title itself writes in brackets as a code | 35 |
| Rain | one ordinary word, lower-case in 3+ roster titles, tied to a place | 45 |
| Charlotte | a professional side in a college market | 281 |
| (same class) | the men's side in a women's market or the reverse | 96 |
| Justin McBride | an athlete whose own years end 8+ years before the market | 7 |
| (same class) | by birth year: over 26 in a college market, over 27 in a draft or rookie market, 45+ in six playing sports; never where the title or the item speaks of coaching | 65 |
| Best Production Design | an award whose own name carries a word the title lacks | 18 |
| J.M.W. Turner, Billie Eilish | an unquoted title name written like a person's, tied to a work | 17 |
| (same class) | a work of another medium than the one the title names | 10 |

The eight rows named the classes. The wording of each refusal was checked for over-reach
against the half of the non-sealed roster that the new holdout does NOT draw from; two
refusals (draft or rookie age; another medium) extend a graded class to cases seen there.
A refusal for a place in another state than the title names was tried and taken back out: it
was not a graded class and it over-reached.

Regressions, all four graded sheets replayed (`check_against_grades.py`,
`check_against_model_typed_grades.py` with and without `--v2`,
`check_against_plain_rule_grades.py`): no right row changed. Plain-rule sheet: all 392 right
rows tied to the same item, all 8 wrong rows now left alone. First sheet: 96 linked and 201
minted unchanged. Model-typed sheets: 264 and 295 as graded.

Coverage, reported apart from precision: distinct links 84,855 -> 84,153 (702 fewer, all
plain rule; 132 markets lose their only link); names linked by rule 72,242 of 144,745;
markets with a link 21,300 of 28,830. A refused name is left for a model or a person, not
tied to something else. The refused team or athlete still counts as a known member when a
list is typed, so narrow fit (2,252) and our own entities (2,865 looked up) are unchanged.

`export/` is regenerated from these rules: wave 1 is 7,844 entities and 76,334 links; against
an empty registry the product planner takes 7,681 entities and 74,825 links.

The holdout: `HOLDOUT-300.md`. 300 markets, 978 ties, a blind sheet of 400, frozen in
`HOLDOUT-300-FREEZE.json`. `SEALED-300-FREEZE.json` is history: it pins the rules the sealed
shot measured.
