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

### What a real snapshot must pass

The export without `--review-batch` carries a count for each refusal reason in `rejected_markets`, so a dropped market says why.

- **Title.** `contest_title` reads the title as one contest with one winner and returns the words a card may say, such as "wins the 2099 Harbor Cup". The ways to say "winner", the nouns that end a contest and the award categories are closed lists. Every other word is refused: `multi_winner_market`, `not_a_win_title`, `head_to_head_title`, `superlative_or_state_title`, `measure_or_count_title`, `interrogative_title`, `betting_jargon_title`, `title_not_contest` or `unsafe_title`. A contest's own name is open-ended, so the owner's review still decides.
- **Rows.** Any row with no bid, a withheld price, a result or a stale percent refuses the whole field. "Other" and "No winner" rows keep their share and are never named. A field that may have no winner gets no "someone other than" card.
- **Percents.** The whole field shares 100 points once, by largest remainder. A field that is more than rounding dust above one is refused (`over_round_field`). A one-cent floor row shows as zero, unless the snapshot carries bid flags. Then one cent is a real price, as on the site. When the site could show another percent for the same price, only a supplied percent settles it. A field with such a row at 5% or more is refused (`ambiguous_percents`), and a smaller row stays out of every answer.
- **Shared facts.** A join needs the exact name, an official citation and two different worlds. Loose name matching is used only to refuse. Conference and division labels never join two leagues, and birthplaces also need the same place ID.
- **Variety.** No event family fills more than 15% of a wave (`MAX_SERIES_SHARE`), and both sides of a duel count. In football, basketball, baseball and hockey, a title that names no league spends its main league's share. A short wave gets a smaller limit. A family missing from the list in `derived_cu_review.py` can still appear under two names.

The practice sets keep their pinned wording and IDs through `practice=True`. The command line has no way to turn that on for a snapshot.

Staging leaves the public bank untouched. Practice IDs are separate from real IDs. A private grade grants no release. Public Rodeo requires both `RODEO_DERIVED_CU_LIVE_ENABLED` (off by default) and an exact entry in the empty `OWNER_RELEASED_DERIVED_IDS` set. Any future release requires explicit owner clearance for the exact card. Duels stay in review only.
