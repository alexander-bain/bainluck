# Choosing the next private inbox

Run in this directory with Python 3.12. Keep the working directory and input files outside the checkout. There is no network client. The commands only prepare files for the owner inbox and a local test.

1. Supply one day's packet with `day`, `training`, `answers`, `comparisons`, `variant` and `candidates`. Use the last practice answer per market through yesterday. Include only keys cleared by the usual split. Use the comparison export as is. The training inventory must cover every eligible answer. Supply every market as an object with `key`, `title`, `subject`, the admitted binary `traits` and optional `family`, `outcomes`, `rules` and `chance`. Set family to the verified underlying event when there are variants of the same claim. Unknown subjects earn no variety credit. The candidates are the exact fresh practice slate both models will rank. No answers belong in that array.
2. Run `python3.12 nightly.py prepare PRIVATE_ROOT INPUT` to train the first reference. It writes a day directory with the reference model, freeze and comparison candidates. For later runs provide `--previous PATH` pointing to the prior selected model or initial reference. Retain the printed hash before opening any answers. Use the same root every day to prevent repeated evaluations. Use the same feature variant for both models. The first model is a development reference. Keep the blind product baseline separate.
3. After the fresh slate is completely graded, run `python3.12 nightly.py score DAY_DIRECTORY PRACTICE_ANSWERS --freeze HASH`. Use a single owner and a single batch. The score requires all the keys in each ranking, no repeat keys, dates after the freeze and at least 100 judgments. It writes the decision and selected model locally. Promotion requires two additional Greats among the top 20 with no loss in Great or Keep or distinct subjects, and at least 16 subjects. Keep the incumbent on a tie. New freezes also require the evidence check below.
4. Only `pairs.json` has the shape expected for tomorrow's private comparison queue. Its day and market ID pairs are ordered by uncertainty. The command never uploads that file. Either side may be preferred. Repeat checks, presentations, both and neither never turn into individual Great grades.

## Evidence for a change

On a fictional week of random grades, the challenger switched once despite no useful signal. Every new plan records its test before grading. A result needs to clear the existing margin, breadth and quality requirements and this additional check.

Remove the markets shared by both top twenties. Count all ways to place the remaining Great grades among the remaining slots. At most one in twenty of those placements may give the challenger as many Greats as it got or more. The private result records how many slots each side contributed and the two counts. Three Greats against zero in three exclusive slots each just clears this check. The same lead in four slots each falls short.

This one-sided exact test assumes the labels are exchangeable between those slots under equal performance. Related markets may violate that assumption. It applies to one comparison. Repeated nights give more chances to see a lucky result. A shortfall means keep the incumbent, with no conclusion that the two models are equal. Earlier plans without a test identifier retain their original decision under their original hash.

Text is a signed projection of word, phrase and spelling features. The joint model adds fixed binary traits and pair interactions. Context adds supplied outcomes and rules. The chance variant requires an explicit affirmative probability for every record in that experiment. A probability experiment needs its own directory and the same eligible population for both arms. No variation changes a public surface.

## Prepare the next inbox and carry yesterday’s votes forward

Use `cycle.py` from the checkout root when choosing the next set across all nine sources. It uses the same trainer and decision rule as `nightly.py`. Choose one private directory per experiment outside the checkout, mode 0700. Keep that directory for every subsequent night. It holds titles, grades, models and private attribution. The command never publishes a set, stages a live order or calls a model.

```sh
export PYTHONPATH="$PWD/backend"
python3.12 tools/exceptional/cycle.py prepare PRIVATE_ROOT FIRST_INPUT --reference REFERENCE --single-screen PRIVATE_RULES
python3.12 tools/exceptional/cycle.py score DAY_DIRECTORY PRACTICE_EXPORT --pin HASH
python3.12 tools/exceptional/cycle.py prepare PRIVATE_ROOT NEXT_INPUT --single-screen PRIVATE_RULES
```

1. Start with a development reference from `nightly.py`. Use a new `batch_id`, the same private `owner` on each night and the original `training` markets and `answers`. Give each answer its `item_key`, `answer`, `grader`, `set` and timezone-aware `time`. Only practice records belong here. Include the current single-owner `comparisons` export and an optional `topics` map for the offline comparison rehearsal. The original three comparison sources retain their existing eligibility. The rehearsal counts actual cards and swapped repeats, not proposed pairs.
2. Supply `snapshot` in the format of `backend/scripts/exceptional_inbox_852.py`, including the as-of time, observations, deadlines, all earlier exposures in `previous`, prior practice finder records in `history`, Daily and code nominations and the slot count. Pass only the original history each time. The command adds the prior cycles. Independently supply `open_records` with the same keys, internal market IDs, titles, open status, observation times and a timezone-aware `resolution_date`. The nomination’s `deadline` and the independent `resolution_date` must both reach the Pacific midnight **after** the grading day. Earlier or missing dates exclude that market before ranking. A deadline on the grading afternoon is too early. A missing source, a comparison shortfall or fewer than 100 practice slots stops the deal.
3. Supply `features` by practice key with the SHA-256 `title_hash` of the exact UTF-8 title and the admitted `traits`. Use only fields cleared by the repeat test. Optional outcomes and a verified underlying event ID go in `outcomes` and `event`. Keep an event distinct from a whole topic or theme. Use the same variant as the reference. Never supply reserved votes.
4. Save the printed hash before grading. The new day directory holds `cycle.json`, a blinded `ids.json` of source, external ID and internal ID, and `pairs.json` for the existing staging check. Neither handoff includes votes or model scores. Validate the actual offered inventory before using a batch. A proposal file alone does not establish delivery.
5. Score once with the original hash and the complete practice export for that owner and batch. Missing rows, duplicate answers, changes to the handoffs and votes outside the time bounds stop scoring. The first completed review establishes the reference and cannot promote a model. Subsequent decisions compare both frozen orders on exactly the same practice answers. `totals.json` includes source counts, `selected.json` is the model for the next night, and `history.json` supplies the measured finder feedback. Keep all three private. Only reviewed aggregate figures can go to the public scoreboard.
6. On the next run omit `--reference`. The command checks earlier decisions before adding prior practice answers once and excluding the entire previous draw. Resolve an unfinished night before continuing the experiment. Never restart the experiment to discard an unfavorable result.

A fictional two-night example, including a clock change, is in `backend/tests/test_fun_cycle_852.py`.

Use the explicit single-batch practice export. The grader's saved card supplies
`saved_title_sha256`. The scorer checks it against the frozen title for that
market after trimming outer whitespace, exactly as the dated inbox does.
Missing or different wording stops both scoring and reuse on later nights.
Keep the digest in private history only. Never fill gaps from the current
catalog or use an older export without this evidence.

### Contract identity across offers

For exclusion, the planner treats Kalshi `EVENT:MARKET` and `MARKET` as the
same contract. It checks previous picks, practice history, training records
and locked presentation members, including members without a vote. If two
eligible nominations name one contract, both stay out of all nine queues.
Different tickers in one event stay distinct. Other venues keep their full
identifiers. Splits, grades and handoffs continue to use the original keys.

### Prior groups with ungraded members

The comparisons export records votes. It cannot prove who appeared in
a group that the owner skipped. Keep the complete offline deal in the
night's private `lineups.json`. Treat every member as exposed, even when
there are no votes. A frozen proposal does not prove anyone opened it.

The deal has three inputs before the freeze.

- `offers` contains all 50 original receipts from `format_trial.offers`,
  including the five swapped repeats. Capture them with the plan before
  the Pacific grading day begins.
- `members` contains each distinct presentation member once, including
  previously graded markets. Supply the practice `key`, exact displayed
  `title`, verified `subject` and `topic`. Use the optional `family` only
  for a verified event ID. Never fill missing fields from the next catalog.
- `filename` identifies the reviewed dated manifest.

The `lineups` field of `cycle.json` commits to these three inputs with
the cycle's canonical hash. The separate deal file adds `cycle`, the hash
of the finished `cycle.json`. The score command checks both hashes before
reading grades. Every later prepare rechecks them, replays presentation
item IDs and matches each vote from that day to the exact offer. Earlier
nights without either file or field retain their original behavior.

Keep supplying the cumulative chronological comparisons export. Each
freeze after the first locked deal saves the row count and a digest of
those rows. Later exports may append votes. Dropping, changing or reordering
an earlier vote stops preparation.

The reader derives exposure from the locked decks. It excludes matching
IDs, titles, subjects and known events from all nine queues. It compares
titles both with and without invisible separators. Candidate events come
from `features[key].event`, separate from the finder theme.

Once a locked deal has any presentation members, later draws also exclude
unverified candidate subjects from every queue. A blank, invisible or
placeholder subject (`unknown`, `unverified`, `n/a` or `none`, ignoring
case and outer spaces) cannot rule out a repeat. Before then, the usual
finder rules apply. Only direct comparisons of individually graded markets
can affect the individual model. No reserved answers are needed.

### Comparing the full rankings

A victory on the subset chosen by yesterday's model can reverse when the two complete top twenties are graded. The command freezes both orders over the full eligible practice pool. The inbox covers their union within its existing size. A separate deterministic draw samples practice picks for replacement without looking at either rank. A leader drawn for replacement returns as an evaluation item without finder credit. Continue until all the missing leaders fit. It preserves the random sample, every reserved item and each finder's last practice pick. If there is no room, preparation stops before grading.

An added pick is attributed privately to `evaluation`. Its grade counts in the model test and the next training set. It earns no finder credit. Only the nine finder rows feed next night's allocation. At scoring and on each replay, both lists must match their frozen rankings through position twenty. Every grade must fall on the intended Pacific day, from midnight inclusive to the following midnight exclusive.


### Keeping room for discovery

The full draw reserves at least a tenth of its places for random markets. Some of those places fall in the reserved quarter. If fewer than a tenth of practice places are random, preparation takes the next eligible unused practice markets from the same random order. It fits them and both top twenties in the same replacement pass so a leader gets no extra finder credit. The number of grades stays the same.

These additional picks are tagged `exploration` in the private files. They train the model and count in the ranking test. Their selection depends on which markets were already included, so they stay separate from the original random sample and from all nine finder rates. If supply or space cannot cover the shortfall, preparation keeps the original draw with both top twenties. Check `practice_random_shortfall` in `cycle.json` for the number of unfilled exploration places.

## Blind nightly ranking

Use a private JSON file outside the checkout with owner-only permissions. Each entry is a list of patterns. A match requires every pattern in that entry. For example, the fictional rule `[["orchard", "violet"]]` leaves every single without both words in the common pool. Rules apply before both rankings and the random draw. They create no grades. Paired practice keeps its original inventory.

The dated output of `cycle.py prepare` contains only source, external ID and internal ID. Its filename binds the day, identities and exact displayed titles. Review only that file for `backend/data/labeling/fresh_picks_852/screened/`. Keep working files, ranks and attributions local. Never supply a legacy file for the same day. The server checks the full list, status, title and deadline again before opening it.

The server compares two orders of this same pool. The initial champion is the title model. The challenger trains through the previous Pacific day and gives the first slot for each grounded subject priority over repeats. A shared pick appears once. The first complete review sets the baseline. A challenger needs at least two additional Greats, no loss of Great or Keep or distinct subjects, at least sixteen grounded subjects, and the exact test described above. Each market counts once per side. Each account's first vote counts once. A strict majority is needed separately for each grade threshold. Incomplete days can show a fully judged top twenty but cannot promote.

The morning job calls `app.services.fun_night.nightly(db, now)` at a UTC instant after Pacific midnight. Each method uses an existing ranking slate. The shared slate ID binds the two orders and both versions to the common pool. Grade reading is restricted to practice keys and the exact dated batch. The job returns totals and prepares the new deal if a screened list is present. Page reads call no ranking model.
