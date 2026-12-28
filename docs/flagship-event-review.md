# Review four event collections offline

Run these commands from `backend`. The first prints counts only. The second also creates a private import file at a new path.

```sh
python scripts/stage_flagship_event_hubs.py --synthetic
python scripts/stage_flagship_event_hubs.py --synthetic --output /private/path/hub-drafts.json
```

The synthetic replay uses invented markets. Its measured output is

```json
{"editions": 4, "drafts": 4, "markets": 20, "published": 0}
```

| Collection | Markets | Review cards |
| --- | ---: | ---: |
| Super Bowl | 5 | 1 |
| Oscars | 5 | 1 |
| NFL Playoffs | 5 | 1 |
| PGA opener | 5 | 1 |

Each row shows the market, the selected outcome and its rendered percentage. A collection with over 12 markets takes multiple cards. Each part shows the range being reviewed.

## Replay a private snapshot

```sh
python scripts/stage_flagship_event_hubs.py --snapshot /private/path/offline.json --output /private/path/review.json
```

Use a single JSON object. The `synthetic_snapshot()` function in the script provides a complete working example. All fields are required.

| Field | Contents |
| --- | --- |
| `captured_at` | ISO timestamp with a UTC offset. The worker verifies freshness and settlement at this instant. The inbox displays Pacific time. |
| `origin` | `snapshot` or `synthetic`. Synthetic cards are visibly marked. |
| `complete` | Boolean confirming the markets, coverage and withdrawal checks came from a complete pass. Incomplete snapshots fail. |
| `markets` | Normalized, enriched worker records with unique positive integer IDs, names, open status, source, event or series identity and edition, and priced outcomes with IDs, names and timestamps. Include known deadlines, settlement fields, entity links and frames. |
| `covered_ids` | List of market IDs already covered. |
| `excluded` | List of excluded keys, titles, fingerprints or slugs. |
| `killed_slugs` | List of withdrawn slugs. |
| `killed_member_sets` | Map of withdrawn grouping keys to lists of market IDs. |

The event selector forms each edition from identities. An exact, case-insensitive title then picks the review slots. The Oscars slot also accepts Academy Awards. The golf slot also accepts PGA Tour opener. The postseason slot accepts CFP, College Football Playoff, NFL Playoffs or CFP/NFL Playoffs. Two competing editions for one slot fail the run. A missing, ineligible or shortened edition also fails the whole run.

## Check the inbox

The output is an owner-only private draft import body for the existing `/grade/label` Discover drafts list. Store it outside the repository. Creation uses mode `0600` and refuses to overwrite any file. The CLI sends nothing. Repeating identical input produces identical keys. A different page fingerprint, membership or review wording creates a separate immutable batch.

Run `python -m pytest -q tests/test_flagship_event_review_12288.py` to exercise local import, list, detail, grading and reopen with an in-process test client. The test also verifies non-owner exclusion. A grade cannot publish a collection. This workflow leaves the public index, automatic publication switch and licence untouched.
