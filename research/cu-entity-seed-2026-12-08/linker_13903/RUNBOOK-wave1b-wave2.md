# #13903: loading Wave 1b and Wave 2 (from 56,240 ties to 72,064)

One script does it: `wave1b_run.py`. It only reads unless it is told to write, and every real
step is the owner's line. `wave1b_run_selftest.py` typed the same commands on a private Postgres
17 that holds what production held after Wave 1; results in `wave1b/run_selftest.json`.

## Before the first command

- Code: a checkout of master at or after `beecf28260` (#16729).
- This folder, at the commit named in the issue comment.
- The database connection Wave 1 was loaded with. It is never typed into a file or a comment.

```sh
export PYTHONPATH=<master checkout>/backend
export DATABASE_URL=<the Wave 1 connection>
cd research/cu-entity-seed-2026-12-08/linker_13903
```

## 1. The dry run (reads only)

```sh
python3 wave1b_run.py plan
```

The database itself refuses a write in this mode. This is what it must say:

```
done so far: Track A 0 of 652, Wave 1b catalogs 0 of 192, Wave 2 catalog 0 of 168
track-a  to do  652 | done    0 | names to add    0 | as rehearsed
b1       to do   21 | done    0 | names to add   21 | as rehearsed
b2       to do  171 | done    0 | names to add    0 | as rehearsed
wave-2   to do  168 | done    0 | names to add  171 | as rehearsed
links    now 56,240 ties on 18,474 markets | after every step 72,064 on 20,854 | 9,683 markets to write | as rehearsed
```

Exit 0: as rehearsed. Exit 3 and `STOP`: the registry has changed since Dec 25. It names the rows.
Post the output and load nothing.

## 2. The load (owner's line; one command at a time, in this order)

```sh
python3 wave1b_run.py load track-a --write
python3 wave1b_run.py load b1 --write
python3 wave1b_run.py load b2 --write
python3 wave1b_run.py load wave-2 --write
python3 wave1b_run.py load links --write
```

| step | what it does | last line but one |
|---|---|---|
| `track-a` | 652 existing rows take their public id. No new row, no new name | `read back: 652 of 652 done` |
| `b1` | 21 new entities under a fuller name ("Chicago, IL") | `read back: 21 of 21 done` |
| `b2` | 171 new entities with no name of their own (France, California) | `read back: 171 of 171 done` |
| `wave-2` | 168 new entities; 84 rows of the file stay out | `read back: 168 of 168 done` |
| `links` | the ties, once, last | `read back: 72,064 ties on 20,854 markets, 0 left to write` |

Each command repeats its own dry run and stops, with nothing written, unless it finds exactly the
rehearsed numbers and the step before it done. If one is cut off (a lock wait is limited to 5
seconds), run the same command again: finished rows count as done. `updated_at` never moves.

After this, never run Wave 1's links file on its own again.

## Taking it back

```sh
python3 wave1b_run.py undo            # counts only
python3 wave1b_run.py undo --write    # owner's line
```

Ends exactly where Wave 1 did: every entity, ref, name and tie, compared one by one in the
rehearsal. Running Wave 1's links file again is NOT an undo: 2,380 markets are tied only by this
load, that file has nothing for them, and they would keep the ids of entities that are gone.

## The 112 doubles from Wave 1 (a plan; nothing is built in the product yet)

Wave 1 made "Manchester City F.C." beside the older "Manchester City", and "National Football
League" beside "NFL". The new row has the public id and the ties. The older row has the name
people type. So those ties cannot be reached by that name: 3,863 of them.

**What to do.** The older row stays, with its id. It takes the public id and the copy's names, the
copy goes, and `load links --write` once more moves the ties. In the product this is one small
function: check the pair, delete the copy, call the existing `promote()`, in one transaction.

`wave1c_join_rehearsal.py` did this on top of the finished load:

| | |
|---|---|
| pairs joined | 111 of 112 |
| ties, before and after | 72,064, the same markets |
| ties that moved to the older row | 3,848, on 2,783 markets |
| markets the typed name "NFL" leads to | 0, then 2,117 |
| "Manchester City", "Liverpool", "Chelsea" | 0, then 94, 77 and 53 |
| older names that led to no tied market | 108, then 1 |
| the undo | every ref, name and tie back |

The one that waits is North Alabama Lions (15 ties): the registry still has two rows of that name
in basketball, and the clean-up pass has to join those first.

**Order.** (1) An independent blind grade of all 112 pairs, same rules as Track A, bar 110. Every
pair already passes Track A's automatic checks, but their names differ, so Track A's 300 of 300
does not speak for them. (2) A small pull request with the function, its guards and its undo. (3) On
production a dry run, then the join, then `load links --write`: the owner's line each.

**When.** After the load above and before Search reads the ties (#14073).
