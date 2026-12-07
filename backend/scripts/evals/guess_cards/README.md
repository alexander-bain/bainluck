# Card quality in Oddly Fun

`app.utils.guess_card_quality.score_day` reads the nightly writer's
`step_cards` and a judge supplied by its caller. Pass the intended Pacific day,
the timestamp and market details from that day's captured snapshot, and any
dated facts to support the lines on the cards. For the repeat check, pass the
fingerprints from days earlier than the day being scored. An optional candidate
outcome list lets the scorer replay the writer's candidate boundaries.

The judge receives one card, its resolved answer, its market details, and the
questions for the judge. Its `judge(prompt, payload)` method returns the
decoded JSON object described by `card_quality_judge_prompt.txt`. The writer's door,
statement form, slider bounds and repeated subjects are checked in code.
The `unique_subject` fixed check detects repeated exact proper names of two
or more words. A shared single word or venue series label is allowed by this
check. The writer's set-level judge handles wider subject and league overlap.

The set number is the percentage of all fifteen cards that pass the fixed
checks and every trusted judge question. The writer's door is a separate yield
report with its refusal reasons. Each result lists the counted questions
and the pass rate, yes count and answer count for every question, including
ones that still need calibration. With an empty counted list the number covers
the fixed checks. When a counted answer or a market snapshot is missing, the
other cards still get their results and the set has no number. Use
`render_score` to print the set number and the full breakdown.

## Reference sets and agreement

- `gold.json` pins 105 hand-written cards by day and by a digest of the primary
  cards. `load_hand_written_days` reads those entries from the schedule.
  If a past entry is edited, use the schedule from the pinned commit as the
  input. Score each day against its contemporary snapshot, and pass the seven
  results from the same judge to `hand_written_bar`. The bar is their mean.
- The manifest has Fable's fifteen labeled writer cards from Dec 5 and twelve
  from the retired Dec 7 writer set. It also includes twelve past hand-written
  revisions with both versions, and two pulled cards. Keep both
  sides of a revision together when setting aside cards to check the judge.
  The owner's ratings can supply more examples when handed over. A thumb is an
  overall rating. Attach a yes or no only where the reviewer judged that question.
- Use `judge_card` for a single example with its dated evidence. Give
  `agreement_by_question` the human and judge answers keyed by example ID.
  For each question the report gives gold yes, agreed yes, gold no and agreed no,
  plus missed faults, incorrect flags and missing answers. The scorer trusts a
  question after at least ten held-out gold answers in each direction and at
  least 90% agreement in each direction. Use the same judge and the same counted
  questions for the reference bar and candidate sets.

## Player reasons

A reason from [#15020](https://github.com/alexander-bain/bainluck/issues/15020)
labels one question.

| Player reason | Rubric question |
| --- | --- |
| `unknown_subject` | `familiar_subject` |
| `too_obvious` | `keeps_the_guess` |
| `confusing` | `clear_on_one_read` |
| `not_interesting` | `worth_guessing` |

In the gold notes, `rubric_ids` links each fault to the appropriate questions
or fixed checks. `expected` and `fixed_expected` carry the labels used for
agreement and fixed-rule tests, respectively.

The tests use made-up cards and a stand-in judge.

## Nightly writer

The rubric and judge prompt live in `backend/data/guess/`. The offline module
keeps its existing imports and uses the same scorer as the nightly writer.

1. Call `load_judge_rubric()` once per night. Use the result and the same judge
   client for all sets. The client implements `judge(prompt, payload)` and
   returns the decoded answer object. It owns the model call and budget.
2. To judge a candidate before filling the teacher set, call
   `judge_written_card(card, client, step=step, day=day,
   reference_time=reference_time, market_details=market_details, rubric=rubric)`.
   The result maps rubric IDs to `Answer(yes, reason)`. Keep those answers
   by the card's ID. Use the same day, timestamp, markets and rubric when
   reusing them. Missing market evidence raises before the judge call.
3. Call `score_day(day_entry, client, day=day, reference_time=reference_time,
   market_details=market_details, rubric=rubric, calibration=calibration,
   prejudged=answers_by_card_id)`. The `day_entry` holds five primaries for each
   step in `step_cards`. `calibration` maps question IDs to held-out
   `QuestionAgreement` results. With an empty mapping all judge questions are
   diagnostic. Omit `prejudged` for a set that still needs all of its calls.
4. For each line from `score_log_lines(set_name, score, brief_revision=revision)`
   call `logger.info("%s", line)`. Use `teacher`, `student`, or
   `student_candidate`. Use a stable hash of the exact brief text for `revision`.
   The function emits `guess_card_eval_card {…}` lines with the answers and
   reasons and one `guess_card_eval_set {…}` line with the percentage and
   pass counts. Student failures also carry the card words for the weekly read.

Turn saved log files into one table from `backend/`.

```sh
python3 -m scripts.evals.guess_cards_report night-1.log night-2.log night-3.log
```

Pass logs that use the same rubric and counted questions. Each column's mean
uses the available set numbers. Its question rates pool the yes and answered
counts, and the table shows how many nights each column covers.
`read_set_reports(lines)` deduplicates identical records and flags conflicting
reruns. To check promotion, give `should_promote_candidate` the reports for
three consecutive PT days of the same brief comparison. The candidate needs a
higher number every night and no lower pooled rate on any judge question.
The set number includes the fixed checks. The writer's door is diagnostic.

For the weekly proposal, use `load_weekly_brief_prompt()` with
`build_weekly_brief_payload(lines, week_ending=day)`. It reads the current
`backend/data/guess/writer_brief.md` and takes seven PT days of judged student
failures from saved logs. The caller sends the prompt and handles its answer.
