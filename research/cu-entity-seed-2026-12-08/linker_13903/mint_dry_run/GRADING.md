# Grading the on-paper entities (#13903, plan C)

Ruled Dec 24: the 98% bar is cleared by an **independent lane's** check. Not the author of
the dry run, and not the owner's hand-grading.

The sheet is `grade_sheet.jsonl`, 300 rows. Each row has what you need to judge it: the
name, the market it came from, ten of that market's other options, and for a link the public
item and what it says about itself. It leaves out the tool's reasons on purpose. Look things
up as you need to. Fill the empty fields with `yes`, `no` or `cannot tell`, and say why in
`note` for every `no`.

**Part A: minted (73 rows).** These names were looked up, nothing fitting was found, and the
tool would make our own entity.
- `is_it_one_real_thing`: is the name one real person, act, team or work, and not a piece of
  a name, a label or two things at once?
- `is_the_kind_right`: is `stated_kind` what it is? An act of several people counts as an
  organisation (ruled Dec 24).
- `is_the_scope_right`: `kept_apart_by` is what stops two namesakes being joined. Would
  everything the product files under this name and this scope be the same thing?

**Part A: linked (13 rows).** `is_it_the_right_item`: is the public item the thing this
market means, and not a namesake?

**Part B: typing only (214 rows).** These names have not been looked up yet, and most of the
well-known ones will end up tied to a public item instead of minted. Judge only the kind and
the scope the list gave them.

**Reporting.** For each part: rows right, rows wrong, rows you could not tell. A minted row is
right only when all three answers are `yes`. Part A is small (86 rows): one wrong row is
already 98.8%, two is 97.7%. It will be drawn again, larger, when the look-ups for the names
on five or more markets are in.
