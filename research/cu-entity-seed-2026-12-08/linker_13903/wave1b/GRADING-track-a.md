# Grading the Track A sheet (#13903, Wave 1b)

For a lane that is not the author. It needs no key and no production access.

Track A gives an existing registry row the public (Wikidata) id of the item Wave 1 wanted to add
under the same name. The row keeps its own id. If the two are not the same real thing, that row
would carry a stranger's id, so the sheet asks one question per row.

`grade_sheet_track_a_promote.jsonl` holds 300 rows drawn at random from the 652 Track A rows.

| field | meaning |
|---|---|
| `public_id`, `item`, `item_says`, `kind` | the public item: its Wikidata id, name and description |
| `registry_name` | the name of the row in our registry |
| `registry_sport` | the sports feed that row came from (`soccer_uefa_europa_league`, `golf`, ...). It names a competition the row was seen in, not the only one it plays |
| `registry_place` | the place the feed gave, often empty and sometimes wrong. On its own it is no reason for a "no" |

## The question

`is_it_the_same_real_thing`: is the registry row the same person, club or competition as the
public item? Write `yes`, `no` or `cannot tell`, with a `note` for every `no` or `cannot tell`.
Look things up as you need to.

It is `no` when they are:

- two people or clubs that share a name
- the women's side and the men's side, or a reserve or youth side and the first team
- two sports of one club or school (its basketball side and its football side)
- a college side and a professional side
- a national team and a club

A different spelling, an accent, or a club word such as FC is not a difference.

Do not read `wave1b_plan.py`, `track_a_promote.jsonl` or the "Track A" part of
`WAVE-1B-AND-2.md` while grading.

## Steps

```
git fetch origin research/cu-13903-linker-20261224 && git checkout FETCH_HEAD
cd research/cu-entity-seed-2026-12-08/linker_13903
python3 wave1b_plan.py check
```

It must print "The package holds". If it refuses, stop and post what it said.

Write `wave1b/grade_sheet_track_a_promote_answers.jsonl`, one line per row:

```
{"row": 1, "is_it_the_same_real_thing": "yes", "note": ""}
```

Then:

```
python3 wave1b_plan.py score
```

It passes at 294 or more `yes` of 300 with every row answered; `cannot tell` is not `yes`.
Commit the answers and the score file to the branch and post the counts on #13903, with the row
numbers and notes of every row that is not `yes`. Those rows leave Track A whatever the result.
