# How Bain Luck knows it is getting better

**Two ordinary markets can make an extraordinary question.** If we throw away everything that looks ordinary on its own, we will never know how good we are at finding those questions.

A reader should be able to find what they came for, discover something they would never have thought to look for, trust the number and want to play again. Each of those promises can fail independently. Keep a history for each one.

[Product goals](https://github.com/alexander-bain/bainluck/blob/master/docs/PRD.md) · [Grouping primitives](https://github.com/alexander-bain/bainluck/blob/master/docs/design/grouping-primitives.md) · [Discovery & combinations program](discovery-and-combinations-program.md) · [Evaluation program](https://github.com/alexander-bain/bainluck/issues/14083) · [Current work](https://github.com/alexander-bain/bainluck/issues/11852) · [Ruling 870 A](https://github.com/alexander-bain/bainluck/issues/12538#issuecomment-7859095773)

This is the living measurement guide. The program issue connects each question to the work. The public `/evals` page shows dated totals. The [decision log](https://github.com/alexander-bain/bainluck/issues/12538) governs serving, promotion and approvals. The experiments below are designs. A proposed measure is never a result or a new release gate.

## Where did we lose the good idea?

Imagine two fictitious markets. Will a director from Larkspur win a film prize on Saturday? Will a basketball player from Larkspur win a game that evening? Neither question draws much attention alone. Together they invite a guess about which is more likely. The connection is the product.

| What went wrong | What to change | What to hold fixed in the test |
|---|---|---|
| One market never arrived | Source coverage | Source snapshot and time |
| We attached the film's country to its director, or a team's home to its player | Content Understanding | Evidence, identities and market rules |
| Both facts were present but nobody proposed the comparison | Finding combinations | Inventory, time and proposal budget |
| The pair was proposed and buried | Ranking | Exactly the same candidates |
| The reason they belong together was hard to see | Writing | Facts, pair, order and layout |
| The reader missed the comparison in a wall of identical cards | Presentation | Content, order, device and text size |
| The question was delightful but the first tap failed | Player experience | Build, entry path and account state |

A wrong relationship can make a wonderfully surprising card. Check the truth of the connection separately from the pleasure of discovering it.

## Three different discovery problems

**1. Find great singles.** Give each finder the same timestamped catalog and the same number of proposals. Mix and blind the union, judging duplicates once and crediting every finder that found them. Keep a random sample from outside the union. Report Greats per 100 judged proposals, unique Greats found only by each method, total eligible supply and the miss rate in that outside sample. A finder that returns only three safe picks must show its shortfall. Reserve some exploration even when a method is winning.

**2. Find combinations that create value.** Start a second search from relationships across the eligible catalog. Preserve candidates with ordinary standalone grades. Compare a simple topic matcher, a method using verified entity links and random pairs matched on popularity and subject mix. Give each the same proposal budget. Collapse mirror pairs and near-duplicates. Test larger sets separately by size.

- In separate, randomized sessions, judge the parts by themselves and the whole. Compare the whole blind against its strongest part, with order balanced and ties visible. Keep the wording and presentation equally good.
- Show Great pairs per 100 proposals and **Great pairs where neither part was Great per 100 fully judged pairs**. Also show that second count over pairs with two ordinary parts. Report incomplete judgments and invalid links so a method cannot win by quietly dropping misses.
- Ask whether the relationship is true, understandable, surprising and worth playing. Report these separately. Score shared entities, common deadlines and unrelated subjects with similar probabilities separately. A numerical coincidence can be a great comparison. It is weak evidence for a factual link.
- In an invented trial, 60 of 100 fully judged pairs had two ordinary parts and 9 of those became Great together. That is 9 per 100 overall and 15 per 100 opportunities. A finder restricted to Great singles would have missed all nine.

**3. Build a collection worth returning to.** A grouping card shows a set. A container can hold several sets. Replay each selector twice on the same inventory and check for identical members, order and reasons. Then add one qualifying market. Does it appear in both views? Track families that no selector can handle.

| [Primitive](https://github.com/alexander-bain/bainluck/blob/master/docs/design/grouping-primitives.md) | Question to answer | Count |
|---|---|---|
| Atoms | Are the identity, time, display shape and outcome relationships right? | Correct fields and missing fields per eligible atom |
| Relations | May they sit together, form a set or share a number? | Precision and recall at each level. Count false claims of equivalence separately |
| Sets | Does each member belong? What obvious member is missing? | Member precision, recall on audited sets, duplicates and blind whole-set preference |
| Presentations | Does the card tell the truth about the page it opens? | Successful opens, preview mismatches and reader task completion |
| Triggers | Did we create, refresh and retire the set on time? | Missed occasions, early or late appearances, stale members and empty openings |

**Keep two kinds of Content Understanding separate.** Identity, role, organization, work, place, date and settlement scope require evidence. Nationality, affiliation and residence can differ. Record ambiguity and abstain when the link cannot be proved. Familiarity, surprise, stakes, intuition, novelty and conversation value are hypotheses about taste. Test which predict independent human judgments. A repeated answer can be consistently wrong.

Only verified equivalents may share one blended number. For a comparison, show each side’s own chance. Never add overlapping chances. [839 A](https://github.com/alexander-bain/bainluck/issues/12538#issuecomment-7782800148) governs play. The exact unordered pair needs the owner's Great judgment. The Daily limit is one including spares. Discovery experiments confer no serving rights.

### Program safeguards for the discovery and combinations engine

See [`docs/discovery-and-combinations-program.md`](discovery-and-combinations-program.md) for full architecture, warehouse schema, and runbook details. Five safeguards govern every new run:

- **Permissive atom pool.** Search the full open catalog (`binary_market`, `field_market`, and individual `field_outcome_leg` atoms) rather than pre-cutting to short `"Will"` titles or a high-volume subset—keeping multi-outcome field legs, `<5%` iconic longshots, and low-rank sleepers eligible for both standalone discovery and pairing.
- **Stage 0 anti-redundancy quotient.** Before any relational generator proposes a pair, collapse equivalent twins, entailed ladder rungs, and duplicate phrasings so combination budgets buy genuinely distinct juxtapositions rather than mirrors of one outcome.
- **Alias-aware cluster splitting.** Inherit prior split assignments, quarantine stories connected to the vault and check both sides of every preference. Fit B2 within each training fold before using its raw logit in E1.
- **Continuous repeatability and trait gating.** Require 200 matched development stories, Spearman correlation of at least 0.72 and quadratic weighted kappa of at least 0.70 per field. Keep partially observed traits out of scoring. Source-family retrieval tests measure relatedness separately from human judgments.
- **Prospective pre-offer forecasts.** Bind each prediction and the exact ordered display in a SHA-256 manifest before the first offer. Keep W1 rubric checks distinct from calibrated probabilities. Compare one grader’s first answers on the same eligible pool. Show distinct list sizes, shared hits and discordant counts. Test retrieval, ranking and presentation separately.

## The rest of the scorecard

Every row asks a different question. Follow the issue numbers in [the program index](https://github.com/alexander-bain/bainluck/issues/14083) for evidence and current ownership. Keep blank rows visible as **unmeasured**. Where an outcome needs a person, count missing judgments explicitly.

| Capability | What to measure | What a single average can hide |
|---|---|---|
| Rank the best singles · 852 B | Greats, Great-or-Keep and distinct subjects in the first 20. Greats per 100 owner judgments | Compare on identical candidates. Measure the share of available Greats recovered only where the pool is fully judged |
| Order Discover · #12095, #11937 | Blind preference for two orders of the same inventory and relevant items in the first ten | Repeats, buried important items, stale leaders, new subjects and position bias |
| Vary the feed · #14075 | Distinct subjects, images and layouts in the first ten, longest identical run, repeats across visits | Compare actual phone and web screenshots. Changing colors can leave the same story ten times. Protect relevance and legibility |
| Find the intended result · #14073, #15675 | Correct first, wrong first, correct within six and time to a useful result | Split absent inventory, retrieval miss and ranking miss. Break out names, aliases, ambiguity, date and no-answer cases. Preserve 795 |
| Understand the market · #13897, #13898, #13900, #13901 | Accuracy by field on sealed examples, unsupported links, missed links, abstentions and coverage | Rerun stability is separate. Check difficult names, changing roles, deadlines and settlement conditions |
| Groups, containers and props · #14077, #14078, #14050 | Whole-set Keep rate, membership, useful order, correct subject and context | Test small and full views, missing obvious members, refills, expiry and seasonal coverage |
| Write good questions · #14495, #12619, #15676 | Blind preference with facts fixed, good drafts rejected and faulty drafts admitted | Separate Daily and Rodeo, human and machine, real drafts and planted faults. Report participation alongside approval among rated cards |
| Explain the number · #14079 | Readers who can tell what wins, by when and what the number means | Count factual errors, missing qualifiers and confusing wording separately |
| Choose the picture and chart · #14080, #14081, #14012 | Correct subjects, useful images, history span shown and unexplained gaps | Wrong identities, repeated images, misleading axes, missing early history and disagreement with the current value |
| Make the screen usable · #14563, #14822 | First successful play, blocked taps, time to first guess and task completion | New and returning, phone and web, large text, VoiceOver, offline, restore and parity on the build tested |
| Keep the inventory whole · #12516, #14070 | Source events represented, duplicate listings, false joins and missed joins | Check both directions against independent source samples. Distinguish equivalent outcomes from similar names |
| Give one trustworthy number · #14076, #14071, #14072 | Age by source, cross-screen disagreements at the same instant and settled outcomes still live | Missing updates, conflicting outcomes, late corrections and stale substitutes |
| Calibrate the blend · #12108, #11850, #12517 | Observed frequency by probability band and time remaining, with counts and uncertainty | Use the value a reader could see then. Compare the blend and sources on matched outcomes. Account for unresolved cases |
| Stay available and fast · #14074, #10090 | Playable days, error and empty rates, median and 95th percentile time to usable by route | Separate cold and warm, device and version. Track alert delay, recovery and silent monitors |
| Catch failures before release · #12515, #12518, #13906 | Known faults caught, valid work incorrectly blocked and regressions escaping checks | A green run can miss a broken path. Plant known faults offline and inspect false alarms |
| Give players a reason to return · #14563, #12619 | Start, first step, full completion, share, successful invitation, next-day and seven-day return | Use eligible entrants at each step and mature cohorts. Split entry path, platform and new versus returning players |

## What earns trust

Use two independent records for each subjective area.

1. **Can we make it well?** Show what a strong model or straightforward baseline can do. Collect human judgments, including repeats and an unseen set. Test judge agreement on unseen work. Consider a cheaper method where volume warrants it and the quality comparison holds. Mark steps inapplicable where code does the job.
2. **What may a judge do?** Follow [#14083](https://github.com/alexander-bain/bainluck/issues/14083). Start with independent human judgments. Run the judge blind alongside people. Once qualified, let it sort uncertain cases for people plus a random tenth. At the final stage, audit about one in twenty weekly and step back on regression. A judge never grades its own writing.

Apply the 803 A and 804 A agreement bar of eight in ten on unseen material. To advance under #14083, the judge must also match a second person and let almost no planted fault through. Always show the error types and the result of always predicting the common answer. With 60 independent observations, a percentage near half has roughly 13 points of uncertainty either way at 95% confidence. Plan for hundreds per area when needed. Repeated variants of one event carry less information than independent events.

Start with clear instructions and worked practice examples. Fine-tuning is a separate decision requiring substantially more evidence. Recheck when a model or prompt changes. Verify facts and arithmetic in code. Keep model calls off the page-load path. Access to private material and any spending require the owner’s separate direction.

## How to measure a 100× improvement

**Proposed productivity measure** — distinct, independently confirmed Great discoveries per active hour of owner evaluation, tracked separately for singles, pairs and larger sets. Count each idea once. Include time spent on rejects, repeats, comparisons and audits. Track active time privately. Show proposal count, number reviewed, number confirmed and usable supply per week. Missing time means the hourly rate is unknown. Do not count a model prediction as a confirmed discovery.

Set the baseline before changing the process. Use matched weeks, fixed eligibility, the same standard of judgment and an independent random audit. Compare the new rate with the baseline rate. If the baseline is zero, report absolute gains. Show uncertainty and confirm on fresh inventory. Report any estimated yield from sampling separately from directly confirmed finds.

- **Quality** has a ceiling. Under 852 B, the current singles targets are 6 Great, 18 Great or Keep and 16 distinct subjects in the first 20, plus 30 Great per 100 owner judgments. A percentage near its ceiling cannot grow a hundredfold.
- **Effort** can fall. Track time and judgments per confirmed find, time from hypothesis to blind result and time from a verified win to a player seeing it. Reuse facts, deduplicate work and spend judgments where they change a choice. Keep random audits.
- **Player benefit** is the check. Protect accuracy, novelty, variety, accessibility and playability. Verify what shipped, then look for better completion, sharing or return in comparable cohorts. A faster benchmark alone proves only speed.

Before taking the target literally, check the ceiling. If each confirmation takes at least ten seconds, one person can confirm at most 360 an hour even with no rejects. If the baseline exceeds 3.6 an hour, that workflow cannot deliver 100×. Report the limit and measure any change in verification method separately.

Do not multiply ratios from different experiments. A 100× claim requires observing the end-to-end ratio against a named baseline with the same quality safeguards. Until then, publish the measured change and what remains unknown.

## The experiment that goes on the issue

Before looking at results, record the decision, baseline, one challenger, primary measure, proposal count, minimum useful improvement, stopping rule and regressions that would rule out a win. Split related events together. Keep practice, a sealed comparison and later player outcomes separate. Once held material informs tuning it becomes practice. Use fresh evidence for the next claim.

Under 860 A, mix both methods blind and score where the judgments live. For finders freeze the catalog. For rankers freeze the candidates. For writers freeze the facts. For layouts freeze the contents and order. Compare like with like, using paired outcomes where possible. Hold back unused examples and preserve the rules for sealed runs under 857 A. Keep the 863 A machine-written Rodeo target of nine thumbs-up in ten rated cards separate from rating participation.

| Record on the issue | Fill in for every reading |
|---|---|
| Question and lead | What a reader gains, responsible lane, issue and decision this run could change |
| Comparison | Date in PT, snapshot, versions, blind split, sampling method, sample count and exclusions |
| Result | Numerator and denominator for both methods, difference and uncertainty, ties, misses and independent check |
| Safeguards | Quality and variety, effort, data freshness, errors and any regression |
| Outcome | Better, worse, inconclusive, stale, blocked or unmeasured. Next test or action, linked change, verified version and later player result |

**Keep the history.** Append dated readings and preserve the old baseline. Start a new series when the definition, population or judging standard changes. Each week show the last comparable reading, the new one, what changed and the next decision. Publish totals only. Keep examples, grades, search text, spending and sealed material private.

**First comparison.** Run the single-market finder and the relationship finder independently on the same frozen inventory. Compare each to its own baseline. Audit what both missed. Keep a separate track for ranking the same pool. Before requesting another grading session, show which decision those judgments could change. If the inputs are missing, record that gap.

## Where this lives

- Update this guide with changes to what a measure means or how to compare it. Keep changing values on the [program issue](https://github.com/alexander-bain/bainluck/issues/14083) and `/evals`.
- Reuse the [evaluation registry and test guidance](https://github.com/alexander-bain/bainluck/blob/master/backend/scripts/evals/README.md), [program rows](https://github.com/alexander-bain/bainluck/blob/master/frontend/lib/evals/programRows.ts) and [ladder](https://github.com/alexander-bain/bainluck/blob/master/frontend/lib/evals/ladder.ts). These show what is implemented. An entry in this guide alone does not mean a measurement runs.
- Under [870 A](https://github.com/alexander-bain/bainluck/issues/12538#issuecomment-7859095773), each outcome has a GitHub issue with a lead, priority, evidence, next step and completion test. The launch Project displays the plan. NOW summarizes active work. The coordinator reconciles changes hourly, checks the complete open inventory daily and reviews neglected items weekly. Age alone never resolves an issue.

