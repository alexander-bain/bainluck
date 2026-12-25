# Grading the plain rule's links to public items (#13903)

Ruled Dec 24: the 98% bar is cleared by an **independent lane's** check. Not the author of the
linker, and not the owner's hand-grading.

On the full roster the tool ties 74,854 market-and-item pairs to a public item. 2,252 were
made by the narrow-fit rule and have been graded (96 of 96 in the first sheet). The other
72,602 were made by the plain rule, and nobody has graded those. This sheet does.

The sheet is `grade_sheet_plain_rule.jsonl`, 400 rows. Each row is one link: a name as a
market writes it (`name`), whether it sits in the market's title or is one of its options
(`name_sits_in`), the market, ten of the market's other options, and the public item the name
was tied to (`item`, what it says about itself in `item_says`, its `item_kind`, its
`public_id`). It leaves out why the rule made the link. Look things up as you need to. Do not
read `link.py`, `mint_dry_run.py` or any `*_decisions` file.

Fill `is_it_the_right_item` with `yes`, `no` or `cannot tell`, and say why in `note` for
every `no`:

- `yes`: the public item is the thing this market means by that name.
- `no`: it is a namesake (another person, club, place or work of the same name); or the
  wrong side of the right thing (the women's team for a men's market, the reserves, another
  season's edition, the city where the market means its team, the country where it means its
  national team); or the name is not a name here at all (a common word, a piece of a longer
  name).
- For a name in a **title**, judge what the title is about. "Will France declare martial
  law" means the country. "France to win the World Cup" means the team, and the country would
  be `no`.
- An item that is right but broader or narrower than ideal (a party where the market means
  its candidate list; a league where it means this season) is `yes` if a reader searching for
  that item would expect to find this market, and `no` if they would not. Say which in `note`.

Write your answers to `mint_dry_run/grade_sheet_plain_rule_answers.jsonl`, one line per row:
the row number, the answer and the note.

**The two parts, and how to report them.**

- **Part R, 300 rows: a random draw, every link equally likely.** The 98% bar is read from
  this part alone: at most 6 wrong of 300. A name that sits on hundreds of markets turns up
  more than once on purpose: it is weighed the way a reader would meet it. Grade each row on
  its own market.
- **Part S, 100 rows: one per item, spread evenly over kind and over title or option.** It
  shows where the rule is weakest. Report it apart, by `item_kind` and `name_sits_in`. It is
  not a fair estimate of the whole and does not count toward the bar.

For each part: rows right, rows wrong, rows you could not tell. For every wrong row say which
of the three kinds of wrong it is (namesake, wrong side, not a name).
