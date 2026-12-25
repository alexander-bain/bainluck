# The sealed 300: one measurement, taken once, by a lane that is not the author (#13903)

The sealed set (#13898) is 300 markets that no fix has seen. Its file holds inputs only
(title, category, every option, dates): it has no answer key. So the measurement is: run the
frozen linker over those 300 markets, and have a person or lane who did not write the rules
grade what it tied.

The author (Fable) wrote `sealed_300.py` and tested it on the practice set and on made-up rows
only. The author has not opened a sealed row, does not take the shot, does not grade it, and
does not read its rows afterwards.

## What it measures

The ties that would be **loaded** for these markets: a name tied to a public item (the plain
rule, the narrow fit, a ticker or alias in brackets dropped) and a name tied to an entity of
our own whose look-up has run. Names whose look-up is pending are counted and not graded:
they are not loaded in the first wave.

- **Precision, against the bar.** The sheet is every tie if there are 400 or fewer; else 400
  drawn at random, each tie equally likely. The bar is 98% of the sheet's rows shown right:
  with 400 rows, at most 8 not right. "Cannot tell" is not right.
- **Coverage, reported beside it and never mixed in.** Names counted, names tied, names left
  for a model, names with no item, markets with at least one tie.

The practice set gives the scale to expect (200 markets): 1,533 names, 814 ties that would be
loaded (706 by the plain rule, 19 by narrow fit, 89 to our own entities), 140 markets with a
tie.

One thing to know when reading the result: the catalog of public items was built on Dec 8 from
the whole roster, the sealed markets' names among them. The rules were written without the
sealed markets; the items those rules choose among were not.

## Before the shot (the author, once, after the second model-typed sheet is graded)

1. The rules stop changing. `python3 -I sealed_300.py freeze` writes `SEALED-300-FREEZE.json`:
   the hash of `link.py`, `filter_queue.py`, `mint_dry_run.py`, `sealed_300.py`, the
   extractor, the Dec 8 catalog, every look-up file and the list answers, with the sheet size,
   the bar and the seed.
2. The author commits that file and says so on #13903. After that, a change to any of those
   files makes the shot refuse.

## The shot (a lane that is not the author; needs no network and no key)

```
git fetch origin research/cu-13903-linker-20261224 && git checkout FETCH_HEAD
cd research/cu-entity-seed-2026-12-08/linker_13903
python3 -I sealed_300_selftest.py                 # made-up rows only; must end "32 of 32 checks hold"
python3 -I sealed_300.py rehearse ~/cu13903-rehearsal      # the practice set; must report 814 ties
python3 -I sealed_300.py sealed --runner "<your lane>" --i-am-not-the-author ~/cu13903-sealed
```

The last line is the shot. It refuses, before it opens the set, when: no runner is named; the
runner is the author; the freeze file is missing or any frozen file has changed; a receipt
already exists. It then checks the set against the hash in `cu_datasets_manifest.json`.

It writes rows only to the folder you name, which must be outside the repository:
`sheet.jsonl` (to grade), `ties.jsonl` (every tie), `summary.json`. Into this folder it writes
`SEALED-300-RECEIPT.json` and `SEALED-300-SUMMARY.json`: hashes and counts, no row.

**It is taken once.** If it fails halfway for a reason that is not the rules (a missing file,
a full disk), say so on the issue before deleting anything; do not re-run to get a different
draw. There is no second draw: the seed is frozen.

## Grading (the runner, or another lane that is not the author)

Each row of `sheet.jsonl` is one tie. Fill the empty fields with `yes`, `no` or `cannot tell`,
with a `note` for every `no`. Look things up as you need to. Do not read `link.py`,
`mint_dry_run.py` or `ties.jsonl` while grading.

- A row with `tie: a public item` asks `is_it_the_right_item`: is `item` (see `item_says`,
  `item_kind`, `public_id`) the thing this market means by `name`? The rules are those of
  `mint_dry_run/GRADING-plain-rule.md`: a namesake, the wrong side of the right thing, or a
  word that is not a name here is `no`.
- A row with `tie: our own entity` asks the three questions of
  `mint_dry_run/GRADING-model-typed-v2.md`: `is_it_one_real_thing`, `is_the_kind_right`,
  `is_the_scope_right`.

Write the answers to `answers.jsonl` in the same outside folder, one line per row: the row
number, the answers, the note. Then:

```
python3 -I sealed_300.py score ~/cu13903-sealed ~/cu13903-sealed/answers.jsonl
```

It prints rows right, wrong and not told, for both kinds of tie, and `passes`.

## What goes on the issue, and what does not

Post on #13903: the summary's counts, the score's counts, `passes`, and for the rows not right
only their **class and number** (namesake, wrong side, not a name; wrong kind; wrong scope).
Commit the receipt and the summary.

Do not post or commit a sealed market's title, its options, or the name on a wrong row, and
do not send them to the author. A miss on the sealed set is never used to change a rule: that
is what keeps the set sealed. If the result misses the bar, the rules go back to the practice
set and the graded sheets, the sealed set's quarterly refresh (#13898) draws new markets, and
the next shot is taken on those.

## What the result decides

Passing is one of the three things the production load waits for (with the independent grades
and the owner's line). It says nothing about names the linker left alone: coverage is the
other number, and it is reported, not gated.
