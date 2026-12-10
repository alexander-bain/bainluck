# How this seed would go into the entities tables

**Not done, and not to be done without the founder.** Nothing from this run was written to any database. Every step below that stores something new is the founder's own decision under rule 5 on #13897: anything new the server stores, a migration, and what a reader is shown about a real person. This page describes the load so the decision can be made with the shape in front of it.

## What exists today (read on `origin/master`, Dec 8)

- `entities` (`backend/app/models/models.py`, `class Entity`): `kind` (String(20): `team`, `person`, `event_concept`, `competition`), `canonical_name`, `slug`, `sport_id`, `sport_key`, `source_team_id`, `date_window_start/end`, `external_ref` (String(200)), `entity_metadata` (JSONB), `confidence` (Numeric(3,2)).
- `entity_aliases`: `entity_id`, `alias`, `alias_norm` (always written through `entity_registry.normalize_alias`), `alias_type` (`canonical`, `common_name`, `abbreviation`, `source_name`, `ticker_token`), `source`, `confidence`. Unique on `(entity_id, alias_norm, alias_type, source)`.
- Seeds in `backend/app/services/entity_registry.py`: teams from `teams`, competitions from `sports`, people from individual-sport events and from golf and motorsport fields. People use `external_ref = person:<sport_key>:<norm>` as their dedupe anchor.
- The CU writer grounds its `subjects` through `resolve_aliases` (`backend/app/utils/cu_frame.py`), so any alias added to the registry improves grounding without touching the writer.

## Mapping, field by field

| Seed field (`entities_seed.jsonl.gz`) | Goes to | What it costs |
|---|---|---|
| `kind` = `team`, `person`, `competition`, `event_concept` | `entities.kind` | nothing new: existing values |
| `kind` = `organisation`, `place`, `creative_work` | `entities.kind` | **new kind values.** The column is String(20), so no migration, but `ENTITY_KINDS` in `entity_registry.py` would gain three names. That is a code change and a product decision, because every reader of `kind` has to know what to do with them |
| `label` | `entities.canonical_name` | none |
| `wikidata_id` | **no column today** | either `entity_metadata["wikidata_id"]` (no migration, still a new stored field) or a new indexed `wikidata_id` column (a migration). **Not `external_ref`:** people already use it as their dedupe anchor, and reusing it would break `_existing_person_refs` and the person seed's idempotency |
| `link_confidence` (`sure` or `unsure`) | `entities.confidence` | for example 0.95 and 0.60; the alias rows carry the same number |
| `facts` (each value has its Wikidata property id) | `entity_metadata["wikidata_facts"]` | **a new stored field, and facts about real people.** Height and birthplace for a person are exactly the line the epic parks for the founder ("facts about real people beyond identity and affiliation") |
| `surfaces` (the names as markets write them) | `entity_aliases`, `alias_type = source_name`, `source = cu_seed_20261208` | none: aliases are what the registry is for |
| Wikidata English label | `entity_aliases`, `alias_type = canonical`, `source = wikidata` | none |

`market_entities.jsonl.gz` (which market names which entity, by which rule) has **no home today.** Two choices:

1. Do not store links. Load only entities and aliases, and let the CU writer re-ground `subjects` through `resolve_aliases` on its next pass. No new table; the seed's rules are then re-applied by the writer's own grounding, not trusted from this file.
2. A `market_entities` table (`market_id`, `entity_id`, `rule`, `confidence`, `created_at`). That is a migration, and it would queue behind the two the epic already names (#13691, #13865).

## Matching onto rows that already exist (never duplicate)

Run in this order, all reads first, as a dry run:

1. **Teams.** An existing `team` entity matches when one of its aliases equals (by `alias_norm`) the seed's label or one of its surfaces **and** its `sport_key` family matches the seed row's field. Attach the Wikidata id and add the new aliases; never create a second team. If two existing team rows match (the per-competition copies Fable noted on #13897 on Nov 28: Notre Dame football and basketball, Arsenal 133 and 6314), attach to neither and send the pair to the confirm-once queue (#13904). One Wikidata id per club is the natural key for the "one identity per club" fix that note asks for.
2. **People.** Existing `person` rows (`person:<sport_key>:<norm>`) match on `alias_norm` plus sport family, with the same two-match rule.
3. **Competitions and event concepts.** Match on `alias_norm` ("NFL", "UEFA Champions League").
4. **Everything else** is created, and only when the seed link is `sure`.

## Screen the reviewed Round 2 links offline

From this directory, run `python3 scripts_r2/screen_entity_links.py` for the reviewed snapshot receipt.
The [fix list](check/round_2/entity_link_screen_rules.json) pins the compressed archives and the two Checker comments.
It matches 13 exact spelling and item pairs and nine title prefixes within their own pairs.
The prefixes preserve the number in each named index.
Each title group checks its archived size and middle market ID.

`screen_links` returns the market-link rows with the affected sure links demoted to unsure.
The saved [dry-run receipt](check/round_2/entity_link_screen_receipt.json) reports both screens, their overlap and unique-market coverage.
Any later load uses the screened sure links and their eligible aliases. The load waits for 1.1 and the owner's line.

## The load itself, if approved

- One script, `backend/scripts/load_cu_entity_seed.py`, `--dry-run` by default, run as a one-off and never inside a web request. It reads the two `.gz` files, writes aliases with `add_alias` (`ON CONFLICT DO NOTHING`, the same `normalize_alias`), commits per batch, and prints matched, created, aliases added and skipped-as-ambiguous. It leaves a marker row the way `seed_entity_registry.py` does, because one-off stdout is not reachable from the sandbox.
- `sure` links first. `unsure` links and every `unresolved` name go to the confirm-once queue (#13904) instead of the tables: that queue is exactly "the most-seen unmatched names".
- Facts are refreshed from Wikidata on a slow schedule (current team and league change; dates of birth do not). Wikidata's data is CC0, so reusing the facts needs no licence step.

## What the founder is asked to decide

- A. Whether the three new kinds (`organisation`, `place`, `creative_work`) enter the registry.
- B. Where the Wikidata id lives: metadata key (no migration) or column (migration).
- C. Whether facts are stored, and which: identity and affiliation only (type, country, team, league, headquarters, occupation), or also the personal ones (date of birth, birthplace, height).
- D. Whether market links are stored (a table) or re-derived by the CU writer (no table).
