# Grading the entities minted from lists the model typed (#13903, plan C)

Ruled Dec 24: the 98% bar is cleared by an **independent lane's** check. Not the author of the
dry run, not the lane that ran the list question, and not the owner's hand-grading.

The sheet is `grade_sheet_model_typed.jsonl`, 300 rows. Every row is a name the tool would
make our own entity for, in a market whose option list the tool could not type by code, so a
model was asked once what kind of thing the list holds. The first sheet had no such row.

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

Write your answers to `mint_dry_run/grade_sheet_model_typed_answers.jsonl`, one line per row:
the row number, the three answers and the note.

**Reporting.** Rows right, rows wrong, rows you could not tell: for all 300, and apart for
`look_up_has_run` true (112 rows) and false (188 rows). A row is right only when all three
answers are `yes`. The bar is 98%: at most 6 wrong of 300. Also report, by itself, how many
rows had the kind wrong: that is the model's own error, apart from the scope rules.
