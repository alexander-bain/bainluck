# Search rows by entity: the route change, ready to apply (#14073)

Not a pull request. `backend/app/routes/events.py` is held by open pull requests, so this
waits as a patch. It was cut against master `5187e0d165` (the commit that merged #16736).

```sh
git apply --check research/cu-entity-seed-2026-12-08/search_14073/search-entity-rows-14073.patch
git apply research/cu-entity-seed-2026-12-08/search_14073/search-entity-rows-14073.patch
```

## What it changes

- `backend/app/routes/events.py` (+86): one helper, `_fill_search_page_by_entity`, and one call.
- `backend/tests/integration/test_search_recall_contract.py` (+290): 15 route tests on a database.
- `backend/tests/test_search_entity_rows_14073.py` (new, 150): 10 tests of the helper alone.

When a search page has free slots, they go to open markets tied to the thing the search names.
The call sits after every step that ranks, folds, withdraws or hoists, so nothing a reader sees
today moves. Each new market is asked what those steps ask before it takes a slot:

| Refused | Why |
|---|---|
| the winner market of a game the page already shows | #8734 |
| a card with no price, or with every price refused | #6327, #8661 |
| the ladder of a date already shown, or a date of a ladder already shown | #14658 |
| the other market of a reviewed pair already shown | 514: A |
| a second copy, a paraphrase from another venue, another rung of a shown ladder | #8378, #8843, #8628 |
| a venue's whole-game container | #8375 |
| the same question from another venue | #8851 |

A page that shows a spelling correction is left alone: one market on it would withdraw the
correction and its games (#8750). A search out of time does not start the read. The read's own
bound is 15 ms; cut off, the page is what it was.

## It needs the index first

Without it the read is a scan of every open market, always hits its bound and adds nothing.
By hand, never in a migration (gotcha 31). The owner's line:

```sql
CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_fm_open_cu_entity_links ON futures_markets USING gin ((market_metadata -> 'cu_entity_links') jsonb_path_ops) WITH (fastupdate = off) WHERE status = 'open' AND (market_metadata -> 'cu_entity_links') IS NOT NULL;
```

## Measured (Dec 25, private Postgres 17.7, Wave 1 links, the real route, 491 searches)

Each search was run twice through `GET /api/events/search`, with the read off and on, and the
two whole answers were compared. Sealed and held-out markets are not in the database (0 of 600).

| | Names only an option list holds (264) | A name and one title word (200) | Gold probes (27) |
|---|---|---|---|
| finds the right market | 237 → 254 | 150 → 192 | 15 → 15 |
| right market first | 216 → 232 | 135 → 167 | 5 → 5 |
| empty page | 21 → 5 | 46 → 8 | 2 → 2 |
| old page is the front of the new one, card for card | 264 | 200 | 27 |
| any other part of the answer changed | 0 | 0 | 0 |

176 markets were added on 67 pages. None twice, no page over ten, no row replaced. Prices and
volumes in the snapshot are invented, so the order inside the added rows means nothing here.

Checks: the Search recall gate with the change, 162 passed (137 as before and 25 new);
21 deliberate breaks of the new code, all caught. The route change applies without conflict
on the heads of six of the eight open pull requests that hold the file (#16492, #15769,
#15745, #15518, #15515, #14852). The other two (#11769, #11629) are October branches.

## Order

1. `events.py` is free. 2. This patch as a pull request. 3. A sealed Search round (795).
4. The index, on the owner's line. Join the 112 doubled entities first (see
`../linker_13903/RUNBOOK-wave1b-wave2.md`): until then older names such as the league's short
name reach none of their tied markets.
