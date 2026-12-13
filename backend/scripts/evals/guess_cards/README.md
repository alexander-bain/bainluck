# Card quality in Oddly Fun

`app.utils.guess_card_quality.score_day` reads the nightly writer's
`step_cards` and a judge supplied by its caller. Pass the intended Pacific day,
the timestamp and market details from that day's captured snapshot, and any
dated facts to support the lines on the cards. For the repeat check, pass the
fingerprints from days earlier than the day being scored. An optional candidate
outcome list lets the scorer replay the writer's candidate boundaries.

The judge receives one card, its resolved answer, the market record, and the
questions. Include the title, named outcome, close time and rules in the record.
Use `writer_inputs_by_card` to pass the saved inputs to each machine-written card.
The `judge(prompt, payload)` method returns the decoded JSON object described by
`card_quality_judge_prompt.txt`. Rubric v4 uses `fan_count` for the six numerical
questions and `yes` for the rule questions, with `null` for Not judged. The writer's door,
statement form, slider bounds, repeated subjects and ladder rungs are checked
in code.
The `unique_subject` fixed check detects repeated exact proper names of two
or more words. A shared single word or venue series label is allowed by this
check. The writer's set-level judge handles wider subject and league overlap.

The set number is the percentage of all fifteen cards that pass the fixed
checks and every trusted judge question. The writer's door is a separate yield
report with its refusal reasons. Each result lists the counted questions and
the pass rate, yes count and answer count for the rule questions, including
ones that still need calibration. A rule question requires at least 80% judged
coverage to print its pass rate. Fan counts appear with the individual card
answers and get their passing lines in the agreement run. Suitability is
a report-only question. With an empty counted list the
number covers the fixed checks. When a counted answer or a market snapshot is missing, the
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
  A thumb is an overall rating. Attach a yes or no only where the reviewer
  judged that question.
- The Checker's 56 labels come from the machine-written set review, the Dec 3
  Daily and the Dec 4 Daily. `checker_review.labels` joins them by
  `YYYY-MM-DD/card-id`. Fable's labels come from the existing writer reviews and
  revisions. A missing label and `Cannot tell` are distinct.
- `split.cards` records the partition for each gold card. The first byte of the
  SHA-256 of its UTF-8 day/card ID assigns bytes below 64 to tune and the rest
  to held out. Both versions of a revision share that assignment. Use the tune
  cards to change the brief and the held-out cards to check it.
- Use `judge_card` for each example with its dated evidence. Key results by the
  same day/card ID and append `/before` for the earlier version of a revision.
  `agreement_from_gold(judged)` joins the labels. `render_agreement(report)`
  prints reader agreement, judge agreement with each reader, the untrusted
  questions, and IDs where the judge disagreed with both readers. Reader
  agreement shows all pairs of explicit labels and the number with an
  abstention. Judge comparisons use definite yes/no labels and show
  abstentions and missing judge answers alongside them.
- A question counts after there are twenty held-out cards with the same
  definite label from both readers, and the judge matches at least 90% of that
  consensus. Missing judge answers reduce that rate. Pass each row's
  `held_out_consensus` to `score_day` under its question ID. Use the same judge
  and the same counted questions for the reference bar and candidate sets.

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
   reference_time=reference_time, market_details=market_details, rubric=rubric,
   writer_inputs=writer_inputs)`.
   The result maps rubric IDs to `Answer(yes, reason)`. Keep those answers
   by the card's ID. Use the same day, timestamp, markets and rubric when
   reusing them. Missing market evidence raises before the judge call.
3. Call `score_day(day_entry, client, day=day, reference_time=reference_time,
   market_details=market_details, rubric=rubric, calibration=calibration,
   writer_inputs_by_card=writer_inputs_by_card,
   prejudged=answers_by_card_id)`. The `day_entry` holds five primaries for each
   step in `step_cards`. `calibration` maps question IDs to held-out
   `QuestionAgreement` results. With an empty mapping all judge questions are
   diagnostic. Omit `prejudged` for a set that still needs all of its calls.
4. For each line from `score_log_lines(set_name, score, brief_revision=revision)`
   call `logger.info("%s", line)`. Use `teacher`, `student`, or
   `student_candidate` for the brief comparison. Use the model and effort as the
   set name for the levels pass and `hand_written` for a reference day. Use a
   stable hash of the brief text or the pinned reference revision for `revision`.
   The function emits `guess_card_eval_card {…}` lines with the answers and
   reasons and one `guess_card_eval_set {…}` line with the percentage and
   pass counts. Student failures also carry the card words for the weekly read.
   Pass the writer's wider set-level judgment as `subject_variety=Answer(yes, reason)`
   when it is available. It appears beside the card dimensions.

Turn saved log files into one table from `backend/`.

```sh
python3 -m scripts.evals.guess_cards_report night-1.log night-2.log night-3.log
```

The default table compares one column per PT day and set name on the same
rubric. Use `--dimensions` to print each set's question and fixed-check rates
with the number of cards behind each line. Use `--nightly-summary` to pool the
teacher, student, and candidate runs across nights with the same counted
questions.
`read_set_reports(lines)` deduplicates identical records and flags conflicting
reruns. To check promotion, give `should_promote_candidate` the reports for
three consecutive PT days of the same brief comparison. The candidate needs a
higher number every night and comparable pooled rates across the judge questions
with no drop. A v3 question needs 80% judged coverage for that comparison.
The set number includes the fixed checks. The writer's door is diagnostic.

For the weekly proposal, use `load_weekly_brief_prompt()` with
`build_weekly_brief_payload(lines, week_ending=day)`. It reads the current
`backend/data/guess/writer_brief.md` and takes seven PT days of judged student
failures from saved logs. The caller sends the prompt and handles its answer.

For a blind paired comparison, call `head_to_head(first_cards, second_cards,
client, rng=Random(seed))` from `scripts.evals.guess_card_comparison`. Pass the
two sets' card templates. The judge sees the playable copy of each shared
single-market pair in seeded random order. The first set's win rate gives a
tie half credit and reports unjudged markets separately.

## Owner ratings

The eval and the server share `backend/data/guess/owner_card_ratings.json`, which
preserves the 160 hash-only rows from Call 189.
`gold.json` records the archived card IDs joined by statement hash. The join
uses the primary cards from the pinned hand-written days, the Dec 5 and
retired Dec 7 writer cards, and the Rodeo bank at `39812bdd18`.

In the v4 agreement report, the passing line is the smallest fan count that
passes after fitting on the tuning labels. The fit catches as many marks as it
can while keeping at least nine of every ten Good cards. Ties favor keeping
more Good cards, then the lower line. Each held-out result uses the fitted line.
A cue is compared with `subject` marks and a number's stakes with `boring`
marks. A card with no number essential to its guess gets 100 on the stakes
question. The whole-card count uses the four taste questions and includes
any archived rating marked down, even when it carries a different reason.

The set log carries its statement hashes. The scoreboard prints **owner good**
first when at least ten cards match a rating, followed by the rates and counts
by the owner's topic. The statement is lowercased, runs outside ASCII a–z
and 0–9 become one space, and the trimmed string is hashed with SHA-256.
The first 16 hex digits identify the statement. A repeated rating for the same
statement and verdict counts once and keeps all explicitly tapped reasons.

Use `owner_agreement_from_gold(judged_by_hash)` and `render_owner_agreement` to
report the judge against the owner's held-out labels. Hashes starting with
0–9 are for tuning and a–f are held out. The owner's good rating is a yes
on all four taste questions. A meh or bad rating contributes a no on each
question represented by a tapped reason. The report uses only joined cards with
both answers. It prints separate matched No and matched Yes rates and shows the
twenty-card, 90% trust threshold for each question.

To compare saved verdicts from the same judge and archived evidence, run
`python3 -m scripts.evals.guess_card_judge_comparison v2.json v3.json` from
`backend/`. Both files have `rubric_version`, `owner` keyed by statement hash,
and `checker` keyed by day/card ID. Each record maps question IDs to objects
with `yes` and `reason`. The table uses held-out labels for both readers.
