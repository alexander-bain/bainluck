# Bringing the catalog and our own entities into the product (outline for the owner, Dec 25)

**PILLAR:** MATCHING. **SHIP:** search finds any entity (#13897): type a person, a team, a
show contestant or a new album and get every market that names them, as one thing. Instant
Answers and entity pages read the same rows.

An outline, not a build. Every step that stores data, adds a migration or runs in production
is the owner's line (Tier C). Nothing here has been run. The sealed 300 is still owed, by
someone other than the author, before any production run (the issue's own bar).

## What the product already has (read on master, Dec 25)

- `entities` and `entity_aliases` (`app/models/models.py`). `entities.kind` is a plain
  string column with no check on it; the registry knows four kinds (team, person,
  event_concept, competition). `entities.external_ref` is an indexed string, already used as
  the dedup anchor for seeded people (`person:<sport_key>:<name>`). `entity_metadata` is JSONB.
- `app/services/entity_registry.py`: `resolve_aliases` (one indexed query; a name that two
  entities share comes back **unresolved**, never a guess), `add_alias`, the person seeds,
  and `canonicalize_entities` (joins copies inside one sport family: names move first, then
  the empty copy goes).
- A market's entities are not a table. `app/tasks/enrich_markets.py::_resolve_entity_refs`
  resolves the names a market's profile mentions through `resolve_aliases` and writes
  `entity:<id>` refs into the profile JSON. It keeps a ref only when the entity's kind equals
  the mention's type, and those types are `team|person|org|place|work|event`.
- `app/tasks/entity_seed.py` already runs the registry's seeds as a task.

So no new table is needed. The work is new rows, three new kinds, one index, and one loader.

## The steps

**1. Kinds and names (code, small).** Add `organisation`, `place` and `creative_work` to the
registry's kind constants, and one map from them to the enrichment's mention types (`org`,
`place`, `work`) in `_resolve_entity_refs`, which today compares the two strings directly and
would drop every new-kind ref. List every reader that branches on kind
(`grammar_adapters.py`, `resolution_engine.py`, `prediction_market_matching.py`,
`routes/events.py`) and prove with a guard test that an unknown kind is skipped, not
mis-handled. Team matching reads `teams`, not these rows, and must not move.

**2. One migration (owner's line).** A unique index on `entities (kind, external_ref)` where
`external_ref` is not null, so the loader is safe to run twice. The table is small, so an
ordinary index inside Alembic is fine (the rule against concurrent indexes is about large
tables). Nothing else changes shape: the public id is `external_ref = "wikidata:Q…"`, our own
entity is `external_ref = "bl:<kind>:<scope>:<name>"`, and `entity_metadata` carries
`{"provisional": true, "scope", "typed_by", "group", "first_markets", "loaded_by"}`.
For an athlete the loader writes the registry's existing anchor (`person:<sport_key>:<name>`)
and first looks for a person the seeds already made, so no golfer is made twice.

**3. The loader (code + a data file).** `seed_from_catalog(session, path, dry_run)` in
`entity_registry.py`, run through `tasks/entity_seed.py`. Input: two files built by this
folder's tools and committed under `backend/data/`, each row carrying where it came from.
- *Public items*: only the 7,322 the linker actually tied to a market, with their names.
- *Our own entities*: only slices that cleared the independent 98% check. Today that is the
  code-typed slice, and only names whose look-up has run (875). The model-typed slice waits
  for its sheet. Names with a look-up pending (7,236) are not loaded.
Core `insert … on conflict do nothing` in batches, plain values only, a commit per batch,
and a loud result (`app/utils/task_verdict.py`): rows read, entities made, names made, names
skipped. A second run must make zero.

**4. The name-collision guard (the main risk).** `resolve_aliases` returns nothing for a
name two entities share. Loading a place called "Georgia" beside the team "Georgia" would turn
a name that resolves today into one that does not. So: a new name that an existing entity of
another kind already carries is **not loaded**; it is listed in the loader's result for a
person to rule. No surname-only name for our own entities outside sport. Our own entities get
a lower confidence than public items, so a public item wins a tie. The must-not list (first
entry: George Russell) is a guard test.

**5. Tying markets (no model, never inside `GET /api/feed`).** Two routes, both offline:
- the continuous enrichment (#11727, merged) picks the new names up through
  `_resolve_entity_refs` on its next pass over each market;
- a one-time backfill writes the refs this folder already exports
  (`full_market_entities.jsonl.gz`, 85,020 distinct market-and-entity links) straight into the
  profiles of the markets they name, so nothing waits on a model. Only links whose slice has
  been graded are written: narrow-fit links and looked-up mints have been; the links made by
  the plain rule have not, and need their own graded sample first.

**6. Promotion (code).** `promote(entity_id, public_id)`: when a later look-up finds the
public item that passes the narrow fit, the same row gets `external_ref = "wikidata:Q…"`, its
old ref goes into `entity_metadata.former_refs`, the public names are added, `provisional`
is cleared. The row's id does not change, so every market ref stays valid. If that public item
already has a row, the two are joined the way `canonicalize_entities` does it, and the
markets pointing at the emptied row are repointed with `app/utils/jsonb_containment.py`. A
periodic offline job re-looks-up our own entities and promotes; it adds a scheduled task, so
the schedule allowlist test changes with it.

**7. Undo.** Every row the loader makes carries `loaded_by = "cu13903:<batch>"` (entity) and
`source = "cu13903"` (name). One delete by that tag removes a batch; the backfilled refs are
removed by the same tag. The owner's line, like the load.

## Order and gates

1. Code for steps 1, 3, 4, 6 with guard tests, on one branch, PR by the usual tiers. No data.
2. The sealed-300 measurement by a non-author; the model-typed sheet graded; a graded sample
   of plain-rule links.
3. Owner's line: migration (step 2), then the loader in dry-run on production, its result
   posted, then the real run, then the backfill.
4. Search reads the refs: the reader-visible change, with 390 px pictures and a sealed search
   round, as the standing rulings require.
