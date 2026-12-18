You are grading entity links for a research run. You did not build the resolver and you are not told how it decided. Judge each row only from the market text and the Wikidata page card (read fresh from the item's own page), using your general world knowledge.

Input: `{SHEET}` — one JSON object per line with:
- `row`: the row number
- `market`: the market's title as shown to readers; `options`: some of its option names; `field`: the market's category
- `name_in_market`: the name as it appears in the market (a title phrase or an option)
- `wikidata_id` and `page`: the card from that Wikidata item's page (label, description, aliases, instance of, occupation, sport, league, country, dates, and so on)

For every row decide one verdict:
- `correct`: in this market, `name_in_market` refers to exactly the real-world thing this Wikidata page is about.
- `wrong`: it refers to something else. Examples: a namesake (another person, team or place with the same name); the state when the market means the state's university team; the city when it means the club; the franchise or the character when it means the film; the same-named party of another country; a defunct team when the market means the current one; a generic class or concept when the market means one specific thing.
- `unclear`: you cannot tell, even with general knowledge (for example, the name is too vague or the market does not say enough).

Be strict. A link is `correct` only if a careful person would agree that this page is the thing the market names. Do not use the internet; the card and your knowledge are enough. Do not skip rows.

Write `{OUT}` as CSV with the header `row,verdict,note`. Give one line per row, every row from the sheet, in row order. `note` is required for `wrong` and `unclear`: one short clause saying what the market means instead, or why you can't tell. Quote the note if it contains a comma. Reply with just the counts of correct, wrong and unclear when you are done.
