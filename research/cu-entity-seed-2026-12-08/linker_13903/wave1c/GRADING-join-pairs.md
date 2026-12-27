# Grading the join pairs (#13903, the 112 Wave 1 doubles)

For a lane that is not the author. It needs no key, no production access and no database.

Wave 1 added catalog entities under a public (Wikidata) id. For 112 of them the registry already
had an older row that the author judged to be the same real thing under another name ("NFL" and
"National Football League"). The join moves the newer copy's names and market ties onto the older
row and deletes the copy. If the two are not the same real thing, one team's markets end up on
another's page, so each pair is graded here before any dry run or join.

`grade_sheet_join_pairs.jsonl` holds 127 rows: the 112 pairs and 15 control rows, shuffled
together. A control is a pair that is known not to be the same real thing. Nothing on the sheet
says which rows are controls. Grade every row the same way.

| field | meaning |
|---|---|
| `public_id`, `item`, `item_says`, `kind` | the public item: its Wikidata id, name and description |
| `registry_name` | the name of the older row in our registry |
| `registry_sport` | the sports feed that row came from (`soccer_epl`, `golf`, `basketball_ncaab`, ...). It names a competition the row was seen in, not the only one it plays |
| `registry_place` | the place the feed gave, often empty and sometimes wrong. On its own it is no reason for a "no" |

## The question

`is_it_the_same_real_thing`: is the registry row the same person, club or competition as the
public item? Write `yes`, `no` or `cannot tell`, with a `note` for every `no` or `cannot tell`.
Look things up as you need to: `https://www.wikidata.org/wiki/<public_id>` is the item.

It is `no` when they are:

- two people or clubs that share a name
- the women's side and the men's side, or a reserve or youth side and the first team
- two sports of one club, school or country (its basketball side and its football side)
- a college side and a professional side
- a national team and a club
- two competitions that share a name (two countries' "Serie B", a league and its cup)

A different spelling, an accent, a name order (family name first or last), a short name or
initials for the same thing ("MLB"), or a club word such as FC is not a difference.

Do not read these while grading: `grade_sheet_join_pairs_key.jsonl`, `wave1c_grade_sheet.py`,
`wave1b/track_c_left_alone.jsonl`, `wave1b/join_pairs_wave1c.jsonl`,
`wave1b/wave_1_entities_beside_an_older_row.jsonl`, `wave1b/join_product_rehearsal.json`, and the
part of `WAVE-1B-AND-2.md` about the doubles. They say which rows are pairs or what the author
decided.

## Steps

```
git fetch origin research/cu-13903-linker-20261224 && git checkout FETCH_HEAD
cd research/cu-entity-seed-2026-12-08/linker_13903
python3 wave1c_grade_sheet.py check
```

It must print "The package holds". If it refuses, stop and post what it said.

Write `wave1c/grade_sheet_join_pairs_answers.jsonl`, one line per row, all 127 rows:

```
{"row": 1, "is_it_the_same_real_thing": "yes", "note": ""}
```

Then:

```
python3 wave1c_grade_sheet.py score
```

## What the score says

- The grade stands when every row is answered, every `no` and `cannot tell` has a note, and at
  most 1 control row was called the same. If it does not stand, nothing may join on it: post what
  the score printed, and the sheet is graded again.
- When it stands, the score writes `wave1c/join_pairs_graded.jsonl`: the pairs answered `yes`.
  Only those go to the dry run. A pair answered `no` or `cannot tell` leaves the join whatever
  the totals are. There is no pass mark that carries a doubted pair along.
- Commit the answers, the score file and the graded pair file to the branch, and post on #13903:
  the counts, and the row number and note of every pair that is not `yes` and every control that
  was called the same.

The dry run, the join and the link file after it are each the owner's line. This grading makes
no production read and no production write.
