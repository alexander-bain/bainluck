# January 2027 private practice replay

From `backend`, run the count-only check or add a new private file path to save the owner preview.

```sh
python scripts/stage_january_derived_cu.py
python scripts/stage_january_derived_cu.py --output /private/path/january-preview.json
```

The second command prints the same JSON report. To retain it, redirect stdout to a separate private file. The preview is a `/grade/label` draft import body, created with mode `0600` after the checks pass. Keep it outside the repository. Existing files are refused. There is no database connection, upload, grade submission or publication step in either command.

## What the replay tests

The January set pairs 15 shared-fact duels with 15 group cards. The 45 simulated markets cover the NFL Playoffs, Super Bowl, PGA opener, Oscars and AI or technology milestones. A duel uses two different contests from different catalog domains. Each person appears in at most one duel.

Contest rules and prices are invented. The existing cited catalog supplies the identities and shared facts. The technology races use archived performances as test cases for fictional prototypes. They imply no real product claim, appearance, nomination or endorsement. A three-person group card names its entire field in alphabetical order. Only the private generator uses the membership and price data to evaluate the group.

| Check | January result |
| --- | --- |
| Final wording | 30 checked, zero spoiler, banned-language or off-brand findings |
| Shared facts | 17 school, 5 birthplace and 8 country comparisons or groups |
| Duel spreads | 7–12 percentage points across 15 pairs |
| Group coverage | Zero unknown mass across 15 groups |
| Novelty | 45 distinct claims, 30 distinct participant sets, 14 distinct duel hooks |
| First rehearsal | Zero repeated claims or matched sets against its 30 selected drafts |
| Reopening | 30 January and 30 earlier cards matched after serialization |

The first rehearsal is pinned to the ordered practice batch from #16858. Comparing individual claims ignores punctuation, case and event years. Comparing unordered seed IDs catches swapped pairs and rewritten claims about the same matched group. The generic question and reusable hooks are separate from the claims. The report measures these specific repeats and copy checks. It cannot judge delight or replace an owner's review.

The replay runs the private importer parser, round-trips both batches together through the durable snapshot format in memory, then checks the owner detail payload against each original. The test suite also uses an isolated app client to exercise import, list, two fresh opens and rejection of a second admin. No hosted inbox is involved.

Exit 0 means the requested operation succeeded. Exit 1 indicates content or novelty faults, reported by reason code. Exit 2 indicates a fixture, replay or output error. No failed quality or parity check creates a preview.

```sh
python -m pytest -q tests/test_january_derived_cu_16813.py tests/test_derived_cu_parity_16813.py
```

Practice IDs have a separate namespace. The serving switch, release list, automatic publication and licence stay off. Do not use this practice set for release or as a held-out evaluation.
