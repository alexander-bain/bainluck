# Dec 25 Open-Catalog & CU v2 Snapshot (`#16554` / `#16673`)

Read-only single-transaction (`REPEATABLE READ READ ONLY` + `ROLLBACK`) export from production `futures_markets` / `futures_outcomes` at **`2026-12-25T13:58:43.060334+00:00`**. Zero user, account, grade, assignment, or sealed-set rows included.

## Files & SHA-256 Pins

| File | Size | SHA-256 | Contents |
|---|---:|---|---|
| `open-catalog-2026-12-25.zip` | `6.33 MB` | `e443f514348b6db3107f845e02272ea8b8d7b24992ddf5e988db8247e9fcb67a` | `manifest.json` + `markets.jsonl` (`29,242` open non-event markets: `12,438` Kalshi, `16,804` Polymarket; `161,969` outcomes) |
| `cu_v2_profiles-2026-12-25.jsonl.gz` | `2.05 MB` | `ef0b82a66eb023110cc1c9479d2d7ba6f1f9b0fd6a65e42b21930c74b02332d7` | `15,609` paired `CU v2` (`writer_rev = 10`) profiles (`3,670` generated `<24h`, `9,468` single-subject; all marked `"verified": false`) |

## Schema Fidelity

- Live market bounds match `backend/app/routes/discover_comparisons.py`: `source IN ('kalshi', 'polymarket')`, `status = 'open'`, `event_id IS NULL`, `settled_at IS NULL`, `resolution_date > as_of`, `expiration_time IS NULL OR expiration_time > as_of`, `price_refresh_venue_settled_since IS NULL`, `price_refresh_book_refused_since IS NULL`.
- Unset `Scope` keys are omitted (matching `discover_comparison_inputs.markets`).
- Unsettled outcomes omit `is_winner` / `resolution_source` (since Postgres defaults `is_winner` to `False`); any leg with `is_winner IS TRUE` or `resolution_source IS NOT NULL` keeps those fields and sets `"resolved": true` on its parent.

## Offline Verification on `origin/master` (`a4eb40b419`)

### `audit.py`
- `markets`: **`29,242`** (up from `6,838` on Dec 23)
- `matrices` (podium): **`4`** (`12` fields, `24` contenders, `AI: 4`) — up from `1` (`3` fields, `6` contenders)
- `standard_fallbacks`: `23`
- `ladder_cards`: **`revenue: 5` (`24` subjects)**, **`rotten tomatoes score: 4` (`15` films)** — up from `4` (`15` subjects) and `2` (`9` films)
- `exclusive_box_office_parents`: **`6`** (up from `2`)

### All live `discover_comparisons` builders combined
- `podium`: `4` cards (`12` distinct markets)
- `rotten_tomatoes`: `4` cards (`15` distinct markets)
- `quarterly_revenue`: `5` cards (`24` distinct markets)
- `opening_weekends`: `1` card (`2` distinct markets)
- `awards`: `1` card (`6` distinct markets)
- `nba_nhl_seasons`: `1` card (`3` distinct markets)
- `youtube_views` / `nfl_wins` / `ncaamb_wins`: `0` cards
- **Total:** **`16` cards, `62` distinct markets**

### `cu_replay.py` & real `CU v2` (`writer_rev = 10`) profile findings
- Raw `verified: false` replay: `0` additional cards (`reserved_ladder_markets: 39`, `review_records_supplied: 15,609`).
- Simulated `verified: true` structural check on current `discover_cu_ladders.py`: **`0` incremental cards**, because:
  - All `56/56` `measure="revenue"` profiles have `subject_resolved=False` (`42` Polymarket, `14` Kalshi; `11` have `junk_flags=["ladder"]` and `0` subjects).
  - `measure="daily_views"` has `0` rows in `CU v2`.
- Top real `CU v2` measures present in this snapshot: `price_high` (`555`), `touchdowns` (`416`), `points` (`328`), `goals` (`203`), `nomination` (`171`), `market_cap` (`155`), `event_count` (`118`), `wins` (`97`), `ranking` (`65`), `revenue` (`56`), `bankruptcy_filing` (`48`), `price_low` (`36`).
