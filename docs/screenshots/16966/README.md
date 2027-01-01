# Issue #16966 — Synthetic Mobile-Web Search Order Evidence (`#16946`)

Measured on `origin/master` (`50119b523b`) using tracked-file `git grep -n -F <symbol> -- <scope>` (`matches / files`).

Zero app runtime code changes were made in this archive. All captures use the invented synthetic `Harbor Cup` fixture.

- `795` remains sealed.
- Checker's three other loose checks identified in `#16946#issuecomment-8206102538` remain separate from these three revised cases (`current`, `stale`, `season rollover`).

## Measured Call 381 Table (`#16946`, `cf887168a0`)

| Symbol | Scope | Matches / Files | Notes |
| --- | --- | --- | --- |
| `search_winner_first` | `backend/app` | `7 / 5` | `0` web / iOS |
| `search_winner_first` | `backend/tests` | `2 / 2` | Tracked files via `git grep -n -F` |
| `search_instant_page` | `backend/app` | `7 / 7` | `0` web / iOS |
| `search_instant_page` | `backend/tests` | `6 / 5` | Tracked files via `git grep -n -F` |
| `flow_sentinel` | `backend/app` | `44 / 12` | Tracked files via `git grep -n -F` |
| `flow_sentinel` | `backend/tests` | `137 / 39` | Tracked files via `git grep -n -F` |
| `flow_sentinel` | `frontend/` | `12 / 5` | `0` iOS |

## Synthetic Mobile-Web Search Captures

- Current edition (reviewed board leads):
  - [`16946-search-current-375x553.png`](16946-search-current-375x553.png) (`375 × 553`)
  - [`16946-search-current-390x844.png`](16946-search-current-390x844.png) (`390 × 844`)
- Stale board control (demoted behind fresh active markets):
  - [`16946-search-stale-375x553.png`](16946-search-stale-375x553.png) (`375 × 553`)
  - [`16946-search-stale-390x844.png`](16946-search-stale-390x844.png) (`390 × 844`)
- Season rollover control (next edition leads after prior settlement):
  - [`16946-search-rollover-375x553.png`](16946-search-rollover-375x553.png) (`375 × 553`)
  - [`16946-search-rollover-390x844.png`](16946-search-rollover-390x844.png) (`390 × 844`)
