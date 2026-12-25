# #13903 after Wave 1: the plan for Wave 1b, and the Wave 2 package

Research and dry runs only. Nothing here writes to production. Every count below comes from
the product's own planners (`plan_catalog_load`, `plan_link_backfill`) run over the files, or
from the load report on the issue. Reproduce with:

```
python3 wave1b_plan.py offline --backend <a checkout of backend at master>
python3 wave1b_plan.py wave2   --backend <same>
```

## What Wave 1 held back

Wave 1 (`cu13903:wave1-20261225`) read 7,844 entities and 76,334 ties. It made 6,474 entities
and wrote 56,240 ties. 1,370 rows were skipped by the name guard, and with them 20,094 ties.

| why the row was skipped | rows | ties | how known |
|---|---|---|---|
| two rows of the FILE share the name | 163 | 1,509 | offline, exact |
| a registry row of the same kind already holds the name | 867 | 18,585 together | load report; the split by class needs one read |
| a registry row of another kind already holds the name | 340 | (in the 18,585) | same |

So 18,585 of the 20,094 ties sit behind existing registry rows, and 1,509 behind the file's
own shared names. The 163 split as: 22 rows / 663 ties where a state or country's name is also
a team row's second name (Indiana, Washington, Oregon, France); 25 rows / 198 ties where teams
of one school share one short name; 116 rows / 648 ties where two public items have the same
name and kind.

## Wave 1b

### Step 0: one read (the owner's line)

`wave1b/holders_query.sql` is one SELECT over `entity_aliases` joined to `entities`, for the
8,805 names in the two catalog files. It returns, per name, each registry row that holds it:
id, kind, canonical name, ref, sport key, team source id, the batch that loaded it, and its
former refs. It changes nothing.

```
psql "$READ_ONLY_URL" --csv -q -v ON_ERROR_STOP=1 -f wave1b/holders_query.sql -o wave1b/holders.csv
```

Checked on a private database: the planner fed from that CSV decides exactly what the
product's own dry run decides on the same data (same skip counts by reason).

### Step 1: sort every skipped row (offline)

`python3 wave1b_plan.py plan wave1b/holders.csv --backend …` sorts each skipped row into one
class, counts its ties, and writes the lists and a blind sheet under `wave1b/`.

### Track A: anchor to the existing id (same kind, same real thing)

A row is an anchor candidate when exactly one registry row of the same kind holds its name,
that row carries no public id yet, and that row's sport agrees with the public item's own
description (a tennis-seed "Max Holloway" is not the fighter).

1. An independent lane grades a blind sheet of up to 300 candidates on one question: is the
   registry row the same real thing as the public item? Bar: 98%.
2. `promote(entity_id, public_id, batch="wave1b-…")`, dry run first, then real, on the owner's
   line. The existing row keeps its id; its ref becomes the public id; the old ref is kept so
   the seeds still recognise it. No entity is made.
3. The Wave 1 links file is run again under the Wave 1 links tag. The helper writes only the
   markets whose set of ties grew; every other market reports `already_written`.

Checked on a private database with the product's own code: after `promote`, the links file's
ref resolves to the same existing id, 0 entities are made, name look-up returns what it did
before, the Wave 1 file planned again makes 0, and `remove_catalog_batch` puts the row back.

`promote` refuses a row that still has same-name copies in its sport family; those are listed,
not forced.

### Track B: a different thing of another kind holds the name

"France" the country and a team named "France" are two things. The existing id is the wrong
one to tie to, so these are never anchored.

- B1, the item's own full label is free: file the row under that label. The guard drops the
  contested short name by itself. No code change.
- B2, the contested name is the item's only name (France, Germany, Canada, California): the
  entity can only be made with NO alias for that name. Ties go by id; name look-up is
  untouched. This needs a small option in the loader (a Tier B change). It is a decision.

The 22 in-file places (663 ties) are B2 cases too.

### Track C: left as they are, listed with their ties

Same kind but another sport (a namesake); several registry rows hold the name; no sport to
compare; the holder already carries another public id; teams of one school under one short
name; two public items with one name. Each needs a distinct name or a ruling, not a guess.

### What every 1b dry run must show before a real run

- Track A makes 0 entities.
- For every name the registry held before, the set of rows holding it is unchanged. (Market
  enrichment looks names up without a kind and treats a name with two holders as unresolved,
  so a second holder would silently break a look-up that works today.)
- No market loses a tie.
- No two rows of one kind end with the same canonical name in one sport family (the same-name
  cleanup pass would fold them).

## Wave 2 (entities from lists the model typed)

Graded 295 of 300 by an independent lane (`grade_sheet_model_typed_v2`).

### Manifest (`wave2/cu13903_wave2_manifest.json`)

| file | sha256 | rows |
|---|---|---|
| `cu13903_catalog_wave2.jsonl.gz` | `bf147ee6b6e8…` | 252 entities, all our own: 155 teams, 85 people, 6 works, 6 organisations |
| `cu13903_links_wave2.jsonl.gz` | `0d5ac1695ab5…` | 683 ties on 212 markets (all option names) |
| `cu13903_links_wave1_plus_wave2.jsonl.gz` | `be2856c60810…` | 77,017: Wave 1's file followed by Wave 2's |

The export's 317 entities include 65 that the Wave 1 catalog already carries. They are left
out of the Wave 2 catalog: production either loaded them (their Wave 2 ties find them by ref)
or held them back for a shared name, and a second file must not load what the first held.

### Offline dry run (registry = what the Wave 1 file loads; production will block more)

| | |
|---|---|
| catalog rows read | 252 |
| entities to make | 182 (86 teams, 84 people, 6 works, 6 organisations), 185 names |
| skipped: a Wave 1 entity of the same kind holds the name | 32 |
| skipped: two rows of the file share the name | 38 |
| ties that find an entity | 522 of 683 (161 wait with the skipped rows) |

Production holds team rows this offline run cannot see, and 155 of the 252 rows are teams
(mostly colleges by short name), so the production dry run will skip more. Those skips are
safe; their ties then belong in Track A.

### One finding that changes how Wave 2's ties are written

146 of Wave 2's 212 markets already carry Wave 1 ties, and the helper never overwrites a market
another batch wrote.

| how the ties are run | markets written | ties added | refused |
|---|---|---|---|
| Wave 2's file under its own tag | 68 | 293 | 103 markets, 229 ties (`written_by_another_batch`) |
| one file with Wave 1, under the Wave 1 links tag | 171 | 522 | none; no market loses a tie |

### The production dry runs (reads only; the owner's line)

```
seed_catalog_impl("cu13903_catalog_wave2.jsonl.gz", batch="wave2-20261225", dry_run=True, write_marker=False)
backfill_entity_links_impl("cu13903_links_wave1_plus_wave2.jsonl.gz", batch="wave1-20261225", dry_run=True, write_marker=False)
```

`write_marker=False` matters: without it a dry run writes one result-marker row.
