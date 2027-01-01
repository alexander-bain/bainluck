# Issue #16979 — Call 381 Reader Counts & Synthetic Phone Evidence

Measured on `origin/master` (`50119b523b`) using tracked-file `git grep -n -F <symbol> -- <scope>` (`matches / files`). Using `git grep` excludes untracked `__pycache__/*.pyc` files (the source of the earlier 63 / 93 test-file discrepancy on `#16935`).

Zero app runtime code changes were made in this archive. All captures use strictly synthetic fixtures with personal results and league numeric values redacted.

## Measured Call 381 Tables (`50119b523b`)

### `#16935` (`5083e105d5`, merged `357114c1e9`)

| Symbol | Scope | Matches / Files | Notes |
| --- | --- | --- | --- |
| `event_registry` | `backend/app` | `57 / 29` | Tracked files via `git grep -n -F` |
| `event_registry` | `backend/tests` | `121 / 56` | Matches integration scan (`56` test files; prior `63` hit `.pyc`) |
| `espn_helpers` | `backend/app` | `57 / 25` | Tracked files via `git grep -n -F` |
| `espn_helpers` | `backend/tests` | `315 / 85` | Matches integration scan (`85` test files; prior `93` hit `.pyc`) |

### `#16962` (`4e9b790260`, merged `fc097b0c29`)

| Symbol | Scope | Matches / Files | Notes |
| --- | --- | --- | --- |
| `futuresBoard` | `frontend/` | `52 / 19` | Tracked web files |
| `futuresBoard` | `ios/` | `1 / 1` | Comment only |
| `futuresBoard.ts` | `backend/` | `4 / 1` | Tracked backend files |
| `futuresBoard.ts` | `frontend/` | `6 / 5` | Tracked web files |
| `futuresBoard.ts` | `ios/` | `1 / 1` | Comment only |
| `distribution_outcomes` | `backend/app` | `28 / 8` | Exact match to Coordinator count |
| `distribution_outcomes` | `backend/scripts` | `4 / 2` | Exact match to Coordinator count |
| `distribution_outcomes` | `backend/tests` | `146 / 25` | Exact match to Coordinator count |
| `distribution_outcomes` | `frontend/` | `342 / 68` | Exact match to Coordinator count |
| `distribution_outcomes` | `ios/` | `44 / 21` | Exact match to Coordinator count |

Coverage of the unserved row remains tracked in `#14071`.

### `#16942` (`965fd3069a`, merged `d16a17135c` — PR body 5-item order)

Search scope: `backend/`, `frontend/`, `ios/` (`git grep -n -F`).

| Symbol | Matches / Files | Notes |
| --- | --- | --- |
| `StartPageClient` | `48 / 25` | `frontend/` only |
| `guess_sync` | `40 / 11` | `backend/app 5/4`, `backend/tests 33/5`, `frontend/ 2/2` |
| `/api/guess/me` | `265 / 35` | Combined tracked files |
| `guess_calls_recap` | `3 / 3` | `backend/app 2/2`, `backend/tests 1/1` (`2` app files pre-test) |
| `YourCallsRecapStrip` | `17 / 3` | `frontend/` only |

Additional recap lookup keys: `callsRecap` (`frontend/ 3/2`), `calls-recap` (`backend/app 1/1`, `backend/tests 5/1`, `frontend/ 13/3`).

### Comment Follow-Ups (`#16941`, `#16982`, `#16970`, `#16975`)

| PR | Symbol / Metric | Scope | Matches / Files | Notes |
| --- | --- | --- | --- | --- |
| `#16941` | `research_trial_manifests` | `backend/app` | `7 / 4` | No web or native reader changed |
| `#16941` | `research_trial_manifests` | `backend/tests` | `20 / 2` | Tracked files via `git grep -n -F` |
| `#16941` | `seal_trial_manifest` | `backend/app` | `4 / 2` | Tracked files via `git grep -n -F` |
| `#16941` | `seal_trial_manifest` | `backend/tests` | `12 / 2` | Tracked files via `git grep -n -F` |
| `#16982` | `SCOREBOARD_UNREGISTERED_SHA` | `frontend/` | `4 / 2` | Matches Coordinator count |
| `#16982` | `unregisteredTruth` | `frontend/` | `5 / 3` | Matches Coordinator count |
| `#16982` | `scoreboard-unregistered` | `frontend/` | `3 / 3` | Matches Coordinator count |
| `#16970` | `league_futures` | `backend/tests/` | `251 / 107` | `250 / 106` Python `.py` test files + `1 / 1` allowlist entry |
| `#16975` | Diff & route union | `feed_prices\|outcome-prices\|price-cards` | `backend/ 30`, `frontend/ 17`, `ios/ 4` files | `2` files changed (`587` insertions / `3` deletions); no client layout edits |

## Synthetic Phone Captures

- `YourCallsRecapStrip` (`#16942`, real component SSR, long synthetic labels, visible action, personal results omitted):
  - [`16942-your-calls-moved-375x553.png`](16942-your-calls-moved-375x553.png) (`375 × 553`)
  - [`16942-your-calls-moved-390x844.png`](16942-your-calls-moved-390x844.png) (`390 × 844`)
- Synthetic League Hub view (`#16970`, numeric values redacted):
  - [`16970-league-redacted-375x553.png`](16970-league-redacted-375x553.png) (`375 × 553`)
  - [`16970-league-redacted-390x844.png`](16970-league-redacted-390x844.png) (`390 × 844`)
- Dated test library / nine-script citation (`#16982`, synthetic card):
  - [`16982-evals-citation-375x553.png`](16982-evals-citation-375x553.png) (`375 × 553`)
  - [`16982-evals-citation-390x844.png`](16982-evals-citation-390x844.png) (`390 × 844`)
