# Would the owner rather guess a lineup?

This offline test measures whether the inbox could put more appealing comparisons first. It never updates a market grade, removes a member, stages a deck or changes a game. Keep all inputs, the plan and totals outside the checkout. Use one owner's practice comparisons throughout.

## Before grading

Start a new private trial before the first training deck. Keep the printed start hash. The command records the current time. Use the same code through scoring.

```sh
export PYTHONPATH="$PWD/backend"
python3.12 tools/exceptional/format_trial.py begin PRIVATE_DIRECTORY
```

Capture the whole offline dealer deck **before the first answer of each day** with `format_trial.offers(day, deck)` from the result of `app.utils.fun_choices.deck`. Keep the original return value privately. Each presentation receipt records the day, position, capture time, prompts and SHA-256 of each exact title in side order. If a reliable earlier receipt is missing, skip the test. Never reconstruct a receipt from later votes or substitute today's catalog titles.

Build one private JSON object with these four fields.

* `comparisons` is the earlier single-owner comparison export with `count` and `rows`. Keep the complete history, including ordinary market votes and reversals. Answers before the recorded start stay in the integrity check and do not train the model. The exact IDs from older presentations still rule out later offers.
* `history_offers` contains the original ungraded dealer records, including receipts, for every answer since the recorded start, in exactly the earlier export order.
* `offers` contains the full upcoming ungraded dealer records with their receipts. Concatenate complete decks in order. Include ordinary offers and swaps to preserve each position.
* `markets` has one record per distinct presentation member across both periods. Supply only `key`, the exact served `title`, verified `subject`, `topic` and optionally `family` for a verified underlying event. Use the same identity across sources. The tool derives action types separately from title and topic. It cannot verify the identity mapping against the original catalog.

Run from the checkout root. Use the same private directory. Keep the second printed hash before opening the later votes.

```sh
export PYTHONPATH="$PWD/backend"
python3.12 tools/exceptional/format_trial.py prepare PRIVATE_DIRECTORY PRIVATE_INPUT --pin START_HASH
python3.12 tools/exceptional/format_trial.py score PRIVATE_DIRECTORY COMPLETE_EXPORT --pin PLAN_HASH
```

Preparation checks each presentation against its receipt and rebuilds the original dealer item key from the exact titles, prompts, day, positions and sides. Even changing both a title and its digest cannot reproduce the original item key. Capture times depend on the local clock and honest retention of the original files.

Run the second command only after all frozen offers have answers. The complete comparison export must contain the unchanged earlier history followed by exactly those offers, in dealer order, including the exact item keys that bind the served titles, sides and member order. Wrong sides, changed history, missing rows and extra votes stop the test. Each reversal must refer to an earlier original with the sides swapped. Reversals only measure consistency.

## Reading the totals

Freshness by subject is relative to earlier **presentations with receipts**. For older days without receipts only repeated IDs can be detected. The owner may have seen these subjects in ordinary market comparisons or individual grading. Only original presentations can teach the model. It estimates outright group wins from earlier choices by format, size and action, using topic combinations for pairs. Eight prior observations at each level pull sparse estimates toward their parent rate. The initial rate is one half. A later presentation drops out before grading if any member shares an ID, normalized title, verified event or subject with a training presentation, another selected test presentation or another member. Include the excluded count when reporting coverage.

The first test requires at least 20 training and 20 eligible later presentations. A single normal day has at most ten new presentations. Freeze enough days in advance or expect “not enough votes.” If all scores tie there is no separation. Otherwise compare the highest ranked half with the same number chosen by a fixed hash shuffle. Check outright group wins and neither together. Both and single remain separate.

The second test learns only from explicit member omissions in lineups of at least three. It compares members of the same size lineup by anchor status and whether their title is longer than the lineup average. A tie for highest risk skips that prediction. Ten training omissions and ten later explicit omissions with unique predictions are required. An optional blank supplies no evidence.

For each measurement, `random_expected` is the expected hit count and `random_tail` is the probability of at least that many hits by chance. The first calculation considers all equal-size shuffled selections. The second assumes an independent uniform pick in each graded lineup, respecting its size. These are exploratory checks. Correlated judgments or looking repeatedly can overstate the evidence. No outcome promotes anything.
