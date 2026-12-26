# #13903 after Wave 1: Wave 1b and Wave 2, ready to dry-run

Research and rehearsal only. Nothing here writes to production. Every count comes from the
product's own code (`plan_catalog_load`, `promote`, `seed_from_catalog`,
`backfill_entity_links`) run over the real registry rows in `wave1b/holders.csv`.

## What Wave 1 held back, sorted

Wave 1 held back 1,370 rows and their 20,094 ties. All of them are in one of four tracks.

| track | rows | ties | what happens |
|---|---|---|---|
| A. The registry already has this one thing | 652 | 6,631 | the existing row gets the public id; no entity, no name added |
| B1. Another kind holds the name, and a fuller name is free | 21 | 323 | filed as "Chicago, IL", "Tokyo, Japan"; loads with today's loader |
| B2. Another kind holds its only name | 171 | 8,407 | made with no name at all (California, France, Germany, Canada); needs the `no_alias` option |
| C. Left alone | 526 | 4,733 | listed below |

A, B1 and B2 together unlock 844 rows and 15,361 ties, 76% of what was held back.

### Track A

A row qualifies only if exactly one registry row of its kind holds the name, that row carries no
public id, and all of these agree with the public item: the row's own name (not just a second
name recorded on it), the sport, men's or women's side, college or not, and the league's country
when both are known. 415 people, 232 teams, 5 competitions.

146 of the 652 are fighters and tennis players whose name a `team` row holds as well (the teams
table stores individual competitors as teams). Wave 1 counted them as "another kind". Making a
new entity for them would have made a second copy of a person the registry already has, so they
are anchored, not filed under B2.

`wave1b/track_a_promote.jsonl` is the list. `wave1b/grade_sheet_track_a_promote.jsonl` is the
blind sheet (300 of the 652), `wave1b/GRADING-track-a.md` how to grade it. Bar: 294 of 300.

### Track C, left untouched

| why | rows | ties |
|---|---|---|
| several registry rows of its kind hold the name | 208 | 2,772 |
| two rows of the file share the name and the kind (schools with several teams, namesakes) | 141 | 846 |
| our own entity: it has no public id to give the row | 125 | 635 |
| the row is another sport's | 13 | 126 |
| the row still has same-name copies in its sport, so `promote` would refuse | 3 | 95 |
| one is the women's side and one the men's | 4 | 89 |
| the tie itself is wrong or mixed (held out by reading; reasons in the file) | 11 | 74 |
| the row's own name is another | 14 | 64 |
| the row sits in another country's league | 3 | 16 |
| the same tournament is already filed under a sister kind | 3 | 15 |
| the item's record names no sport | 1 | 1 |

`wave1b/track_c_left_alone.jsonl` has every row with its reason. Of the 208 names that several
rows hold, 112 (1,125 ties) have exactly one holder that passes every Track A test; the others
hold the name only because the team-name table recorded it on the wrong team. That is the next
batch to take, on its own grade.

### One defect in what Wave 1 already loaded

112 of the entities Wave 1 made sit beside an older registry row for the same thing: "Manchester
City F.C." beside "Manchester City", "National Football League" beside "NFL", and most Premier
League clubs. They carry 3,863 ties. The loader's guard compared main names only. The second name
was dropped because the older row held it, and the entity was made all the same.

Nothing reads these ties by name yet, so no reader sees it. Before anything does, the two rows
should be joined: the older row takes the public id, the Wave 1 row goes, and the same links file
moves the ties. `promote` refuses that today because another row holds the id. The list is
`wave1b/wave_1_entities_beside_an_older_row.jsonl`. The rehearsed plan is in the runbook.

## The rehearsal

`wave1b_rehearsal.py` rebuilds the registry slice on a private Postgres (same entity ids, names,
refs), writes Wave 1's ties and gets production's own report back exactly: 6,474 entities, 18,474
markets, 56,240 ties. Then it runs each step with product code.

| step | entities made | names added | ties added | markets that gained |
|---|---|---|---|---|
| the one links file, as is | 0 | 0 | 47 | 28 |
| Track A | 0 | 0 | 6,631 | 1,881 |
| B1 | 21 | 21 | 323 | 146 |
| B2, with the loader of #16729 | 171 | 0 | 8,407 | 7,568 |
| Wave 2 | 168 | 171 | 416 | 118 |
| after all of it | | | 72,064 ties in all | 20,854 markets with ties |

At every step: no name that was held changed hands, no market lost a tie, and no new pair of
people or teams with one name in one sport. Undo puts back every entity, ref and name.

Today's loader on master, which has no `no_alias` option, refuses 170 of the 171 B2 rows: the
safe failure. The other one, Indianapolis, is free today; the new loader still gives it no name.

## Wave 2 against the real registry

168 entities are made, not the 182 of the offline estimate, and 463 of the 683 ties land (47 on
entities Wave 1 made, 416 on Wave 2's own), not 522: production holds college teams the estimate
could not see. The other 220 ties wait with 84 skipped rows, and no market loses a tie.

| skipped | rows |
|---|---|
| a row of the same kind holds the name | 43 |
| two rows of the file share the name | 38 |
| another kind holds the name | 3 |

## Order of the production steps (each a dry run first; each real run on the owner's line)

**Use `RUNBOOK-wave1b-wave2.md` and `wave1b_run.py`.** They run these same steps, in this order,
with every check built in. The runbook also has the plan for the 112 doubles.

1. Track A, after the grade: `promote(session, entity_id, public_ref, batch="wave1b-20261225")`
   for each row of `track_a_promote.jsonl`, less any row graded other than `yes`.
2. B1: `seed_catalog_impl("cu13903_catalog_wave1b_b1.jsonl.gz", batch="wave1b-20261225")`
3. B2, once #16729 (`no_alias`) is on master: `seed_catalog_impl("cu13903_catalog_wave1b_b2_no_alias.jsonl.gz", batch="wave1b-20261225")`
4. Wave 2: `seed_catalog_impl("cu13903_catalog_wave2.jsonl.gz", batch="wave2-20261225")`
5. The ties, once, last: `backfill_entity_links_impl("cu13903_links_wave1_plus_wave2.jsonl.gz", batch="wave1-20261225")`

`promote` and both tasks default to a dry run. Pass `write_marker=False` for one that writes
nothing at all. After step 5 has run, always use that one links file: running Wave 1's file alone
again would write the smaller set back.

`wave1b/manifest.json` pins every file by SHA-256; `python3 wave1b_plan.py check` confirms it.
