# Preview derived cards in the private inbox

Run from `backend` with the backend dependencies installed. Use a new output path outside the checkout.

```sh
python scripts/stage_derived_cu_candidates.py --synthetic --review-batch \
  --max-derived-per-run 30 --output /private/path/derived-review.json
```

The file is a private draft import for the owner's `/grade/label` inbox. It contains the review text, choices and opaque IDs. Answers, prices, formulas and citations stay out of the review. Only counts go to the terminal. The file is created once with mode `0600`.

The practice replay uses the verified catalog with invented contests, prices and market IDs. The 30-card run produced the following counts.

```json
{"Rodeo": 25, "Shared fact duel": 5}
```

## Verify a local inbox

Add `--local-inbox-socket /private/path/to/socket-directory` to the same command with a new output path. This optional step requires a preconfigured local PostgreSQL scratch database.

- The private socket directory must belong to the current user, with no group or public access. Use port 5432, Unix sockets only, peer authentication and an empty PostgreSQL `listen_addresses`.
- The database must be named `bainluck_review` and have the existing inbox schema and a local test owner. The command creates no tables or accounts. It accepts no remote database URL.
- It uses the existing private importer, then opens a fresh session and compares every ordered ID and displayed card. The rehearsal added `"reopened": 30` to the receipt. No grades are submitted.
- In a local app configured for that same scratch database, the designated owner can open **Rodeo and duel drafts** in `/grade/label`. An identical batch is idempotent. The existing inbox rejects reuse of a draft in a different batch.

For a self-contained test without PostgreSQL, run `python -m pytest -q tests/test_derived_cu_review_16813.py`. This exercises the actual import, list and detail endpoints with test authentication and isolated storage.

## Selection and release

Replace `--synthetic` with a private snapshot path to use the offline input format documented in the staging script. Retain `--review-batch`. The original snapshot export without that option is an evidence file containing answers and must stay private.

The review cap defaults to 30 and accepts 1–500. The selection rotates through the eligible kinds, skips repeat copy and reserves both markets in each duel. A short set stays short. The bank's separate generation limit remains zero by default.

Staging leaves the public bank untouched. Practice IDs are separate from real IDs. A private grade grants no release. Public Rodeo requires both `RODEO_DERIVED_CU_LIVE_ENABLED` (off by default) and an exact entry in the empty `OWNER_RELEASED_DERIVED_IDS` set. Any future release requires explicit owner clearance for the exact card. Duels stay in review only.
