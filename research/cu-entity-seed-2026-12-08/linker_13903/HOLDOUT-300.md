# #13903: the fresh 300-market holdout (after the sealed shot)

The sealed 300 were measured once by a lane that is not the author: 390 of 400 ties right
(97.50%), two short of the bar. All ten misses were plain-rule links to a public item; our own
entities were 17 of 17. The sealed set is spent for this version of the rules and nothing
about its rows was read or used afterwards.

The plain rule was then tightened from the eight rows graded wrong on the practice sheet
(`mint_dry_run/grade_sheet_plain_rule_answers.jsonl`, graded at `bcad8bdf59`). This holdout is
300 other markets, drawn after the rules were committed, for an independent lane to grade
before #16711 is merged or anything is loaded.

## What was drawn, and from where

`holdout_300.py draw` ran once, at commit `02039ab1cc`. A market could be drawn only if it is
not sealed, not one of the 200 practice markets, has no row on any graded sheet, does not name
one of four companies listed for #16673, and sits in the half of the roster the author did not
read while writing the Dec 25 rules (the halves are cut by a hash of the market id).

| | |
|---|---|
| markets it could draw from | 13,678 |
| drawn | 300: 200 at random, 100 spread over 28 categories |
| names in them | 1,864 |
| ties that would be loaded | 978 on 208 markets (857 plain rule, 12 narrow fit, 109 our own entity) |
| the sheet | 400 of those ties at random: 358 to a public item, 42 to our own entity |
| the bar | at least 392 of 400 right (98%); "cannot tell" is not right |

Files, all in this folder: `holdout_300/sheet.jsonl` (the blind sheet),
`holdout_300/market_ids.json`, `holdout_300/ties.jsonl.gz` (every tie, for the record),
`holdout_300/summary.json` (counts), `HOLDOUT-300-FREEZE.json` (hashes of 48 rule and input
files, the market list, the ties and the sheet).

The author drew the sheet without reading it and has not read a row of it. Two limits, said
plainly: before the half cut existed the author had read samples of roster names that have NO
catalog item (the minting work), so the 42 own-entity rows are less clean than the 358
public-item rows; and the Dec 8 catalog was built from the whole roster's names.

## Grading (a lane that is not the author; no network key needed)

```
git fetch origin research/cu-13903-linker-20261224 && git checkout FETCH_HEAD
cd research/cu-entity-seed-2026-12-08/linker_13903
python3 -I holdout_300.py check        # must print "The freeze holds"; if it refuses, stop and say so
```

Each row of `holdout_300/sheet.jsonl` is one tie. Fill its empty fields with `yes`, `no` or
`cannot tell`, with a `note` for every `no`. Look things up as needed. Do not read `link.py`,
`mint_dry_run.py`, `holdout_300/ties.jsonl.gz` or this round's README section while grading.

- `tie: a public item` asks `is_it_the_right_item`: is `item` (see `item_says`, `item_kind`,
  `public_id`) the thing this market means by `name`? Rules as in
  `mint_dry_run/GRADING-plain-rule.md`: a namesake, the wrong side of the right thing (the
  men's team for the women's, a professional side for a college one), or a word that is not a
  name here is `no`.
- `tie: our own entity` asks the three questions of `mint_dry_run/GRADING-model-typed-v2.md`:
  `is_it_one_real_thing`, `is_the_kind_right`, `is_the_scope_right`.

Write `holdout_300/answers.jsonl`, one line per row: the row number, the answers, the note, e.g.
`{"row": 1, "is_it_the_right_item": "yes", "note": ""}`. Then:

```
python3 -I sealed_300.py score holdout_300 holdout_300/answers.jsonl
```

It prints the counts and writes `holdout_300/score.json`; `passes` is true at 392 or more
right with every row answered. Commit `answers.jsonl` and `score.json` to this branch and post
the counts on #13903. If it fails, post the counts and the classes of the misses only: the
author reads the rows after that, and this holdout is then spent too.
