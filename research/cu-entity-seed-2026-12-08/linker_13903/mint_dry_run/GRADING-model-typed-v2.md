# Grading the entities minted from lists the model typed, second sheet (#13903, plan C)

Ruled Dec 24: the 98% bar is cleared by an **independent lane's** check. Not the author of the
dry run, not the lane that ran the list question, and not the owner's hand-grading.

The sheet is `grade_sheet_model_typed_v2.jsonl`, 300 rows. Every row is a name the tool would
make our own entity for, in a market whose option list the tool could not type by code, so a
model was asked once what kind of thing the list holds.

**Why a second sheet.** The first one (`grade_sheet_model_typed.jsonl`) was graded 268 of 300
on Dec 25, and the rules were changed from its 32 misses. This sheet holds nothing those rules
were written from: no entity that shares a market or a name with the first sheet, and no
entity on a market from the half of the markets the author read while writing the rules (the
halves are cut by a hash of the market id; `grade_sample_model_typed_v2.py` has the cut).
Grade it without the first sheet or its answers open.

Each row has the name, the kind the list was given (`stated_kind`), what keeps the name apart
from a namesake (`kept_apart_by`), the market, and ten of the market's other options. It
leaves out how the list was typed and what the model replied. Look things up as you need to.
Do not read `mint_dry_run.py`, `type_lists.py`, the `*_decisions` files or the
`list_answers*` files.

Fill the three empty fields with `yes`, `no` or `cannot tell`, and say why in `note` for
every `no`:

- `is_it_one_real_thing`: is the name one real person, act, team, organisation or work, and
  not a piece of a name, a label, a stand-in or two things at once?
- `is_the_kind_right`: is `stated_kind` what it is? An act of several people (a duo, a band)
  counts as an organisation (ruled Dec 24).
- `is_the_scope_right`: would everything the product files under this name and this scope be
  the same thing? The scope is a sport for an athlete or a team (with "women" for the women's
  side), a show and its season for a contestant, a medium for a work (film, recording, series,
  game), and a domain (politics, entertainment, business) for anyone else. Say `no` when the
  scope would join two different things, and also when it is so narrow that the same thing
  would be filed twice.

`look_up_has_run` tells you whether the name was already looked up at the public source and
nothing fitting was found (`true`), or not yet (`false`). Grade both the same way. A
well-known name with `false` is still right if the kind and scope are right: it will be tied
to its public item when its look-up runs.

Write your answers to `mint_dry_run/grade_sheet_model_typed_v2_answers.jsonl`, one line per
row: the row number, the three answers and the note.

**Reporting.** Rows right, rows wrong, rows you could not tell, for all 300. A row is right
only when all three answers are `yes`. The bar is 98%: at most 6 wrong of 300. Report apart
how many rows failed each of the three questions, and the rows by `stated_kind` (109 people
and 109 teams with the look-up pending, 44 organisations, 25 works, 7 people and 6 teams
already looked up). Only 13 rows have `look_up_has_run` true this time: a name on several
markets was nearly always on a market the draw had to leave out.

**What this sheet cannot show.** It measures the names the tool still mints. The changed
rules also stopped minting some names (stand-ins, acts in a festival list, brands, characters
in a film, a ticker in brackets); that lost coverage is counted in the README and is not a
precision figure.
