# Grading the on-paper entities (#13903, plan C)

Ruled Dec 24: the 98% bar is cleared by an **independent lane's** check. Not the author of
the dry run, and not the owner's hand-grading.

The sheet is `grade_sheet.jsonl`, 400 rows, redrawn after the look-ups for the names on five
or more markets came in. Each row has what you need to judge it: the
name, the market it came from, ten of that market's other options, and for a link the public
item and what it says about itself. It leaves out the tool's reasons on purpose. Look things
up as you need to. Fill the empty fields with `yes`, `no` or `cannot tell`, and say why in
`note` for every `no`.

**Part A: minted (204 rows).** These names were looked up, nothing fitting was found, and the
tool would make our own entity. All 73 from the practice set, and 131 drawn from the roster.
- `is_it_one_real_thing`: is the name one real person, act, team or work, and not a piece of
  a name, a label or two things at once?
- `is_the_kind_right`: is `stated_kind` what it is? An act of several people counts as an
  organisation (ruled Dec 24).
- `is_the_scope_right`: `kept_apart_by` is what stops two namesakes being joined: a sport for
  an athlete or a team, a show and its season for a contestant, a medium for a work (film,
  recording, series, game). Would everything the product files under this name and this scope
  be the same thing? Say `no` too when the scope is so narrow that the same thing would be
  filed twice.

**Part A: linked (96 rows).** `is_it_the_right_item`: is the public item the thing this
market means, and not a namesake, the women's side, the reserves or another season's team?

**Part B: typing only (100 rows).** These names have not been looked up yet, and most of the
well-known ones will end up tied to a public item instead of minted. Judge only the kind and
the scope the list gave them.

**Reporting.** For each part: rows right, rows wrong, rows you could not tell. A minted row is
right only when all three answers are `yes`. In part A, 98% of 300 rows means at most 6 wrong.
Report the two halves of part A (minted, linked) apart as well as together.
