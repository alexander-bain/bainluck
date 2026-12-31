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

## What a real snapshot must carry

A served percentage says nothing about how good its price is. Outside `--synthetic`, every market needs the fields below, or it is refused as `missing_evidence`.

| Field | On | Meaning |
|---|---|---|
| `raw_mass` | market | Sum of the prices before scaling to 100. Missing share is charged to a fact group's 1-point budget. |
| `unpriced_options` | market | Listed options with no price. Any of these refuses the market. Count an option the export dropped. |
| `unpriced_catchall` | market, optional | `true` when the site's own field lists an option with no price that this snapshot leaves out, such as the venue's "Other" slot. It is counted, not refused. The site rounds such a field by its own rules, and the script follows them, so leave this out when the site does not list the slot. |
| `outcome_prices_are_independent` | market, required beside `unpriced_catchall` | The market page's own word on the field. It is `true` when the page gave the field no whole percentages, and `true` refuses the market. The omitted option may have a book nobody bids on, or no book at all, and only this tells the two apart. |
| `bid`, `ask` | option | The book, before scaling. `null` means nobody is bidding. |
| `kalshi_no_bid` | option, where the source records it | Keep the key, even when it is `false`. It is how the site tells a one-cent price from the one-cent floor. |
| `quote_age_hours` | option | Hours since the price moved or was confirmed. Refused above 24. |
| `shared_win` | market | How the market's own rules settle a win that two contenders share. `"first_alphabetically"`: for the tied name that comes first in the alphabet. `null`: the market has no such rule and follows the official result. Any other rule is refused as `unread_tie_rule`. |

The receipt on the terminal counts each refusal reason: `range_field`, `placeholder_option`, `catchall_option`, `unread_title`, `off_limits_subject`, `unsafe_title`, `unsafe_outcome`, `missing_bid`, `wide_quote`, `price_outside_quote`, `old_quote`, `unread_tie_rule`, `independent_prices`, `thin_field`, `overround_field`, `unpriced_option`, `missing_evidence` and the older reasons.

The script also works out for itself whether the page would allot whole percentages over the field. Where the page would allot none, it calls the prices independent, and the market is refused as `independent_prices` whatever the snapshot says.

Every card from a market with `"first_alphabetically"` ends its second line with "A shared win counts for the name that is first alphabetically." A duel with one such side names that side's contest in the line. Practice cards never carry it.

No event series fills more than 15% of a delivered batch, though each may have one card. A conference title, a player award and the championship are one series. A duel counts for both of its series.

Staging leaves the public bank untouched. Practice IDs are separate from real IDs. A private grade grants no release. Public Rodeo requires both `RODEO_DERIVED_CU_LIVE_ENABLED` (off by default) and an exact entry in the empty `OWNER_RELEASED_DERIVED_IDS` set. Any future release requires explicit owner clearance for the exact card. Duels stay in review only.
