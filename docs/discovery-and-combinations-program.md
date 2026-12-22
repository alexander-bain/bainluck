# Discovery and Combinations Program: Architecture & Runbook

*Branch: `research/discovery-combo-engine-20261221` · Living research & engineering program document · Companion to [`docs/EVALUATIONS.md`](EVALUATIONS.md) and [`docs/design/grouping-primitives.md`](design/grouping-primitives.md)*

> **Privacy & integrity boundary.** This document contains architecture, schemas, protocols, and invented illustrative examples only. It holds no private founder grades, no private slate titles, no production market identifiers, no spend amounts, and no sealed evaluation material. Use proper domain terms throughout: `markets`, `futures markets`, `props`, and `combinations`. Reserve `question` strictly for actual interrogative sentences.

---

## 1. Why This Program Exists & the Five Assumptions We Replaced

Bain Luck turns prediction markets and odds into intuitive probabilities. Finding the *most interesting* markets—and combining ordinary markets into extraordinary pairs or sets—fails whenever a narrow heuristic quietly discards the best raw material before any model or person ever sees it.

This program replaces five brittle assumptions that limited earlier discovery experiments:

| # | Old assumption | Why it failed | Replacement in this program |
|---|---|---|---|
| 1 | **Brittle English-grammar regexes** (for example, keeping only short titles starting with `"Will"`) | Excluded compelling phrasing, multi-outcome titles, declarative propositions, and cross-domain futures markets that happen not to start with an auxiliary verb. | Structural and semantic frame parsing (`market_atoms` + `atom_semantics`) separating `book_valid` eligibility from `taste_valid` appeal. |
| 2 | **A `1,450`-market pre-filter** before scoring | Wiped out multi-outcome fields, `<5%` iconic longshots, and quiet sleepers with modest trading volume—precisely the ingredients readers love discovering. | Full open catalog ingestion into `market_atoms` with three explicit atom kinds: `binary_market`, `field_market`, and `field_outcome_leg`. |
| 3 | **Collapsing `Keep` with `Dull`** into a single binary label | Conflated "playable but ordinary" with "do not show," starving both standalone ranking and ordinary-part combination search of reliable signal. | **Two-Head modeling** (`Playable` separated from `Great \| Playable`) plus **Bradley-Terry pairwise preferences** on blind comparisons. |
| 4 | **Lexical / embedding similarity alone** to form pairs | Clustered near-duplicate markets, ladder rungs of the same outcome, or mirrored phrasings—producing redundant pairings rather than surprising connections. | **Stage 0 Anti-Redundancy Quotient** followed by typed relational operators (`G1`, `G1b`, `G2`, `G3`, `G4`, `G5`, `G6`) across five inverted indices. |
| 5 | **Strawman baselines** (ignoring live Discover) | Overstated offline gains whenever a challenger only beat random picks or outdated rules. | Treating **live Discover** (`discover_incumbent_score`, `discover_rank`, `discover_quality_class`) as a first-class incumbent baseline alongside random, rule, and sleeper arms. |

---

## 2. The Four-Layer Learning Architecture

The engine separates inventory truth, standalone discovery, combinatorial synthesis, and card presentation so that a gain or regression at one layer never masks a defect at another.

```mermaid
flowchart TD
    L0["Layer 0: Warehouse, Atomizer & Semantic Frame Store<br/>(catalog_snapshots · market_atoms · atom_semantics)"]
    L1["Layer 1: Standalone Discovery<br/>(Two-Head Playable + Great|Playable · Bradley-Terry · Submodular Top-20 · Discover Blind-Spot Sleepers)"]
    L2["Layer 2: Combinatorial Synthesis<br/>(Stage 0 Anti-Redundancy Quotient · 5 Inverted Indices · G1/G1b/G2/G3/G4/G5/G6 · Two-Stage Synergy Scorer · Tier-2 Factual-Link Verifier)"]
    L3["Layer 3: Card Compiler & Presentation<br/>(Copy-Linted Card Compiler · Intuition-Inversion Difficulty Scorer · W1 Pre-Offer Forecast Binding)"]

    L0 --> L1
    L0 --> L2
    L1 --> L3
    L2 --> L3
```

### Layer 0 — Warehouse, Atomizer & Semantic Frame Store
- Snapshots the full open catalog immutably (`catalog_snapshots`) with SHA-256 provenance of the source export.
- Emits `market_atoms` covering `binary_market`, `field_market`, and individual `field_outcome_leg` records, recording both `old_1450_eligible` (for retrospective ablation) and the new `book_valid` / `taste_valid` flags with explicit rejection reasons.
- Computes `twin_equivalence_id`, `entailment_group_id`, `story_cluster_id`, and `alias_subject_id` so duplicates, nested thresholds, and name aliases are tracked explicitly before modeling.
- Populates `atom_semantics` with Tier-1 structured frames, dense embeddings, continuous `0–4` anchored psychometric traits, and `unaided_prior_p` (exposed as `unaided_prior_pct` in presentation/eval reports).

### Layer 1 — Standalone Discovery

The outer test holds out whole connected stories. Within each training partition, B2 supplies raw logits for E1 through a second grouped split. A comparison enters an inner fit only if both sides are outside its held fold. Unlabeled endpoints receive out-of-fold features too. A third split for calibration refits the stack inside each calibration training set. Full-training probes score previously unseen candidates only. The benchmark pairs stacked and unstacked variants on exactly the same graded items.

Keep historical cached probabilities on their original 0–1 scale. The characterized test requires every one of the eight traits for every admitted item. The ordinary catalog model uses `use_cached_traits=False`. New rubric scores always use 0–4, including scores between zero and one. The dense variant requires complete coverage with one model, one admitted field set and one vector dimension. Partial rows stay outside the ranking features.

- **Two-Head scorer**: learns `P(Playable)` separately from `P(Great | Playable)`, preventing unplayable noise from dominating high-taste discrimination.
- **Bradley-Terry preference model**: fits pairwise rankings from blind head-to-head judgments so tie-breaking and top-end ordering use relative preference signal without arbitrary score compression.
- **Submodular Top-20 selector**: optimizes marginal utility under topic, entity, and story-cluster diversity constraints (preventing ten variants of one headline from crowding the slate).
- **Discover Blind-Spot Sleeper channel**: explicitly mines high-taste, low-incumbent-rank atoms (`discover_incumbent_score` low or absent, including field legs and `<5%` iconic longshots) so the model keeps surfacing finds the incumbent misses.

### Layer 2 — Combinatorial Synthesis
Every candidate combination passes through a deterministic quotient, relational retrieval, synergy ranking, and factual verification:

1. **Stage 0 Anti-Redundancy Quotient**: collapses equivalent twins (`twin_equivalence_id`), suppresses entailed/ladder-rung pairs (`entailment_group_id`), blocks same-story echoes (`story_cluster_id` where prohibited by operator), and prevents mirror/order duplicates.
2. **Five Inverted Indices**: fast candidate generation keyed by:
   - `primary_entity` / `secondary_entity` (canonicalized via `alias_subject_id`),
   - `geo_anchor` / `geo_state`,
   - `predicate_family` (+ `macro_domain` / `life_domain`),
   - `(salient_unit, salient_number)`,
   - probability band & `horizon_bucket` (for cross-domain yardsticks).
3. **Seven Typed Relational Operators**:
   - **`G1` — Same-Test Parallel Family**: distinct subjects facing the exact same measure/test inside a comparable horizon (e.g., whether three rival fictional studios each win a weekend box-office race).
   - **`G1b` — Cross-Format Parallel Sibling**: a parallel comparison bridging different shapes or granularities (such as a binary market paired with a `field_outcome_leg` testing the same underlying milestone).
   - **`G2` — Shared-Entity Cross-Domain Bridge**: one person, team, film, or organization linked across two distinct life domains or predicates (e.g., whether a fictitious Larkspur director wins a festival prize and whether their hometown club makes a playoff).
   - **`G3` — Geographic Anchor Bridge**: distinct subjects tied to the same place (`geo_anchor` or `geo_state`) across unrelated domains (e.g., weekend rain in Larkspur paired with a Larkspur theater opening).
   - **`G4` — Salient-Number / Unit Resonance**: distinct markets anchored to the same striking threshold and unit (`salient_number`, `salient_unit`) creating intuitive numerical contrast.
   - **`G5` — Yardstick Probability Coincidence**: unrelated domains with nearly identical implied probabilities inside the same `horizon_bucket`, inviting the reader to weigh which feels more likely. (Classified strictly as numerical coincidence, never as a factual link.)
   - **`G6` — Causal / Stakes Contrast & Tension Pair**: non-redundant pairs linked by macro-narrative tension, opposing outcomes, or asymmetric stakes where neither part alone dominates attention (`ordinary_ingredients` preserved).
4. **Combination ranking.** The `synergy_score` heuristic uses the relationship, probability gap, familiarity, cohesion and contrast. A separate `ordinary_ingredients` flag adds 0.04 to the final score. With standalone scores, any known member at or above the cutoff removes the bonus. The cutoff is 0.30 or the 150th highest score, whichever is higher. With fewer than 150 scores it is 0.30. Without a score map the rule uses Discover rank and score. Missing scores can leave the bonus in place.
   - **Human evidence.** Count a Great whole with ordinary parts only when the same grader independently marked each part plain Keep or Dull. Batch 3 separately asks the grader to choose between the whole and the model’s highest-ranked part. That vote measures preference against one part. A claim that the whole beats both parts requires a comparison with each.
5. **Tier-2 Factual-Link Verifier**: runs **shortlist-only** on candidates claiming a factual bridge (`G1`, `G1b`, `G2`, `G3`, `G4`, `G6`). Abstains when the link cannot be proven from evidence (distinguishing nationality, affiliation, and residence) and flags numerical coincidences (`G5`) so copy never implies a false causal link.

### Layer 3 — Card Compiler & Intuition-Inversion Difficulty Scorer
- Compiles verified singles and combinations into reader-ready card drafts (`prompt`, `headline`, `bridge_reason`, `context_line`).
- Enforces deterministic copy linting: no venue jargon, no betting-line formatting, no unverified numbers written by a model (every probability is read straight from data), and `question` reserved for actual interrogative sentences.
- Computes an **Intuition-Inversion Difficulty Score** comparing `unaided_prior_p` (`unaided_prior_pct`) against the market's implied probability (`p_market`), flagging cards where popular intuition is flipped—while keeping wording, difficulty, and cardinality controlled for factorial evaluation.

---

## 3. Research Warehouse Schema

Canonical DDL lives in [`tools/research_loop/schema.py`](../tools/research_loop/schema.py) (SQLite with `PRAGMA foreign_keys = ON` and `PRAGMA journal_mode = WAL`).

| Table | Primary Key | Role & Key Columns |
|---|---|---|
| `catalog_snapshots` | `snapshot_id` | Immutable catalog export metadata: `exported_at`, `source_db_sha256`, `total_markets`, `total_outcomes`, `notes`. |
| `market_atoms` | `atom_id` | Full open catalog atoms (`binary_market` \| `field_market` \| `field_outcome_leg`), market mechanics (`p_market`, `bid_ask_spread`, `lifetime_volume`, `volume_24h`, `open_interest`, `outcome_count`, `field_top2_closeness`, `field_entropy`, `resolution_date`, `days_to_resolution`), legacy vs new eligibility (`is_crypto`, `is_short_non_will`, `old_1450_eligible`, `book_valid`, `taste_valid`), live Discover baseline (`discover_incumbent_score`, `discover_quality_class`, `discover_story_key`, `discover_rank`), equivalence/clustering IDs (`twin_equivalence_id`, `entailment_group_id`, `story_cluster_id`, `alias_subject_id`), and split assignment (`cv_fold` `0..4` or `NULL`, `is_sealed_eval`). |
| `atom_semantics` | `atom_id` (FK) | Tier-1 model versioned semantics: structured frame (`primary_entity`, `primary_entity_type`, `secondary_entity`, `geo_anchor`, `geo_state`, `macro_domain`, `life_domain`, `predicate_family`, `polarity`, `salient_number`, `salient_unit`, `horizon_bucket`, `is_arbitrary_line`), continuous psychometric scores (`familiarity_score`, `stakes_score`, `vivid_scene_score`, `turning_point_score`, `opposing_reasons_score`, `rooting_interest_score`, `novelty_score`, `curiosity_score`, `conversation_score`, `intuition_score`, `specificity_score`, `surprise_score`), `unaided_prior_p`, `cached_8_traits_json`, dense `embedding_f32` BLOB, and `extra_json`. |
| `unified_judgments` | `judgment_uid` | Harmonized human grading store across surfaces: `grader_id`, `is_founder`, `graded_at`, `as_of_snapshot_id`, `surface`, `slate_id`, `population_regime`, `judgment_type` (`ordinal_5` \| `pairwise_pref` \| `group_vs_single` \| `claim_truth_excluded`), `target_kind` (`single_atom` \| `combination` \| `game_card` \| `claim`), `atom_ids_json`, `right_atom_ids_json`, `shown_text_json`, `shown_wording_style`, `raw_grade`, `canonical_grade`, `ordinal_target` (`great=2`, `keep=1`, `dull=0`, else `NULL`), `playable_if_fixed`, `unsuitable`, `failure_tag`, `is_repeat_swap`, propensity weights (`sampling_propensity`, `sample_weight`), split columns (`story_cluster_id`, `cv_fold`, `is_sealed_eval`, `retrospective_cv_only`), and `source_file`. |
| `prospective_predictions` | `prediction_id` | Frozen pre-offer model forecasts hashed before human grading: `batch_id`, `model_id`, `frozen_at`, `manifest_sha256`, `target_kind`, `target_key`, `p_playable`, `p_great`, `utility_score`, `predicted_grade`, `w1_score`, `w1_vector_json`, `rank_in_universe`, `acquisition_arm`, `sampling_propensity`, `generator`. |
| `spend_ledger` | `call_id` | Atomic reservation/settlement ledger for external model calls: `day_utc`, `task`, `model`, `reserved_micros`, `charged_micros`, `status` (`reserved` \| `settled` \| `failed`), `created_at`. Prevents runaway API usage via hard integer micro-unit caps without hard-coding dollar figures in docs. |
| `run_metadata` | `key` | Lightweight JSON key-value store tracking active checkpoints, split seeds, and pipeline state (`updated_at`). |

### Surface Decoding Safety Table

Historical grading surfaces encoded raw button labels differently from canonical taste semantics. **Never feed raw surface strings directly into training or evaluation.** Apply this decoding table strictly at warehouse ingest:

| Surface | Raw value | Canonical decoded meaning | Training / eval handling |
|---|---|---|---|
| `label_fun_choice` | `'neither'` | **`'both'`** (viewer judged both sides appealing / equivalent fun) | Decode to `'both'` **before** fitting Bradley-Terry or pairwise tie rates. Treating raw `'neither'` as double-rejection inverts the preference signal. |
| `label_fun_choice` | `'shareable'` | **`'left'`** (viewer selected the left option in the shown pair) | Decode to `'left'` **before** computing positional bias or preference accuracy. |
| `label_claim` | *(any raw value)* | Factual claim-truth check, **not** a taste rating | Tag `judgment_type = 'claim_truth_excluded'`, `target_kind = 'claim'`, `ordinal_target = NULL`. **Strictly exclude from all taste, discovery, and synergy targets.** |

---

## 4. Alias-Aware `story_cluster_id` Split Hygiene & Evaluation Protocol

### Split Hierarchy
1. **Alias-aware `story_cluster_id` closure (fixing Call 462 alias double-counting)**:
   - Earlier evaluations allowed alternate phrasings or name aliases of the same underlying subject/story to land in both tuning and evaluation splits, artificially inflating apparent agreement and double-counting linked outcomes.
   - We resolve aliases into canonical `alias_subject_id` keys and compute connected components so every twin, entailment rung, and alias variant shares one `story_cluster_id`.
2. **85% / 15% Cluster Partition**:
   - **85% Development Pool**: divided into **5-Fold Cluster-CV** (`cv_fold` in `0..4`, `is_sealed_eval = 0`). All feature tuning, threshold selection, Two-Head fitting, Bradley-Terry fitting, and synergy weighting happen strictly inside out-of-fold CV.
   - Snapshot succession requires the previous membership registry. The next snapshot inherits existing assignments even if a new twin sorts first. Conflicting merges stop the import. Legacy inventories remain unchanged. The development reader quarantines whole components connected to sealed stories through aliases, parents, twins or threshold ladders. Coverage after quarantine can differ substantially from the nominal split.
   - **15% Sealed Cluster Vault** (`cv_fold = NULL`, `is_sealed_eval = 1`): frozen clusters untouched during model selection. Once a vault cluster informs a design change, it permanently graduates to development and a fresh snapshot supplies the next vault.

### Core Evaluation Estimators
- **Grouped five-fold retrieval** (`--benchmark losco`). The historical command name is retained for compatibility. The benchmark partitions development stories into up to five folds, keeping related items together. For each fold containing Great targets, each method fits once on the other folds. It ranks the held-out Great singles together against the same eligible, unjudged background. Report the occupied folds, folds with targets, actual target counts and pool sizes. Compute chance recall per target before averaging. A missing forecast invalidates the comparison.
- **Hajek IPW (Inverse Probability Weighting)**: de-biases exploration/exploitation arms using logged `sampling_propensity` values (`w_i = 1 / p_i`, self-normalized by $\sum w_i$) so high-score arms cannot appear better purely because they were sampled more often.
- **Exact Discordant Permutation Test**: compares paired models or combo-vs-component duels by permuting discordant outcomes only, producing exact p-values without large-sample normal approximations when batch counts are modest.
- **Isolated Lift Decomposition**: holds everything else constant so every reported gain attributes to exactly one layer:
  - *Retrieval lift*: same judge and card form, frozen snapshot, fixed proposal budget.
  - *Ranking lift*: identical candidate pool, same card wording, only order differs.
  - *Presentation lift*: identical atoms/pairs and order, only wording/difficulty/cardinality varies.
- **W1 Pre-Offer 5-Button Forecast Binding (compatible with `546`)**: before a grading batch is ever shown to a human, every candidate commits a frozen prediction row in `prospective_predictions` carrying `manifest_sha256`, `w1_score`, `w1_vector_json` (5-button distribution compatible with the `546` contract), and `predicted_grade`. Post-hoc edits are invalidated automatically by SHA-256 mismatch.

---

## 5. The Five-Batch Human Grading Curriculum

This is a planned curriculum. The command line validates proposals and receipts offline. Only Builder E can confirm delivery through the grading inbox. Optional failure reasons and any post-vote reveal belong to that surface. They stay separate from taste labels.

| Batch | Size | Name | Composition & Decision Unlocked |
|---|---|---|---|
| **1** | 50 cards | **Standalone Multi-Arm Calibration** | Stratified mix of (a) exploitation picks, (b) Discover blind-spot sleepers (including longshots), (c) Discover replay picks, (d) model-disagreement pairs, and (e) uniform random baseline with logged `sampling_propensity`. Unlocks Hajek-IPW standalone evaluation and Two-Head calibration. |
| **2** | 50 cards | **Combination Archetype Tournament** | Balanced draw across operators `G1`, `G1b`, `G2`, `G3`, `G4`, `G5`, and `G6` plus a popularity-matched random-pair control under Stage 0 anti-redundancy filtering. Identifies which relational families actually earn reader interest before investing in heavy synergy tuning. |
| **3** | Up to 50 cards | **Component singles and comparisons** | Before the first whole grade, select complete groups that fit the budget. Grade every part separately and compare each whole with the strongest predicted part. Report Great wholes with ordinary parts and the preference votes separately. |
| **4** | 50 cards | **Wording, Difficulty & Cardinality Factorial** | Holds underlying atoms fixed while varying copy style (`shown_wording_style`), intuition-inversion difficulty framing, and card cardinality (pair vs compact set). Isolates presentation lift from retrieval and ranking lift. |
| **5** | Up to 20 duels | **Discover comparison** | Pair each eligible observed first-page item in order with a challenger. Report the actual page, exclusions, eligible count and decisive votes separately. |

*Note:* Any repeat or left/right order-swap card sets `is_repeat_swap = 1` so self-consistency is measured cleanly without double-counting independent observations.

---

## 6. Tier 1 & Tier 2 AI-Generated Data Plan

To keep compute bounded while covering the full open catalog, AI work splits strictly into a cheap high-coverage **Tier 1** pass and a targeted **Tier 2** shortlist pass:

| Tier | Models & Inputs | Outputs | Gating Metric |
|---|---|---|---|
| **Tier 1 — Full Open Catalog** | `gemini-embedding-001` (dense vector per canonical proposition) + `gemini-decision-2` (continuous rubric and prior) plus a pinned Flash Lite model for structured slots | `atom_semantics`: canonical frame slots (`primary_entity`, `geo_anchor`, `predicate_family`, `salient_number`, `salient_unit`, `horizon_bucket`), dense `embedding_f32`, continuous `0–4` anchored psychometric scores (familiarity, stakes, vivid scene, turning point, opposing reasons, rooting interest, novelty, curiosity, conversation, intuition, specificity, surprise), and `unaided_prior_p` (`unaided_prior_pct`). | **Spearman $\rho$** (rank correlation) and **Quadratic Weighted Kappa (QWK)** on human-labeled ordinal/continuous development folds—**not** a brittle 95% binary exact-match bar that penalizes adjacent `2` vs `3` ratings as total failures. |
| **Tier 2 — Shortlist Only** | Stronger reasoning/writing pass run **strictly** on top Stage-0-filtered relational candidates and final card slates | Evidence-backed factual-link verification (verify / abstain / mark numerical coincidence for `G5`), plus copy-linted card drafts (`prompt`, `headline`, `bridge_reason`, `context_line`). | Zero unsupported factual claims admitted on audited links; copy linter passes deterministically; human blind preference on Batch 3/4/5 duels. |

Every external model call reserves budget atomically in `spend_ledger` before execution and settles `charged_micros` on completion. No model call ever runs on a reader page load.

---

## 7. Cloud runbook

Run at the repository root in Cloud. Use a private directory outside every checkout for the catalog, workflow state, grader selection, assignment plans and all exports. Use the project Python environment with NumPy, SciPy and HTTPX. No laptop service is required. A fresh catalog contains no historical answers. Transfer the original historical evidence through the approved private channel before asking for an historical comparison.

```bash
umask 077
loop=(python -m tools.research_loop.cli)
"${loop[@]}" prepare --out-dir "$STATE" --catalog "$CATALOG" --as-of "$CAPTURED_AT"
"${loop[@]}" status --out-dir "$STATE"
"${loop[@]}" prepare --out-dir "$STATE" --catalog "$CATALOG" --as-of "$CAPTURED_AT" \
  --sources "$SOURCE_MAP" --grader-file "$GRADER"
"${loop[@]}" evaluate --out-dir "$STATE" --benchmark all --grader-file "$GRADER" --resume
```

Use the exact UTC capture time and an explicit JSON map of available historical sources. See `reconcile._default_sources_config` for supported keys. Keep each grader in a separate analysis. Claims, ambiguous formats, reconstructed wording, unknown identities, stale snapshots and repeated responses cannot supply first-exposure evidence. Review admission counts before interpreting scores. A pending or underfilled comparison supplies no lift estimate.

For a later inventory, use a new directory with `prepare --prior-warehouse "$PREVIOUS_DB"`. Preserve the original database and its journals. Missing membership receipts or inconsistent ancestry stop the import. Child inventories have no shared budget ledger and cannot run paid stages.

### Paid stages

Only an authorized Cloud run can invoke these commands. Supply the research key or fallback Gemini key through the environment. Reuse the same run identifier and warehouse across every retry. Check status between stages. Stop at the authorized limits. An ambiguous provider response retains its reservation until reconciled.

```bash
paid=(--out-dir "$STATE" --run-id "$RUN" --paid --resume)
"${loop[@]}" extract-semantics "${paid[@]}" --pilot-only
"${loop[@]}" extract-semantics "${paid[@]}" --embeddings-only
"${loop[@]}" extract-semantics "${paid[@]}"
"${loop[@]}" verify-combos "${paid[@]}"
```

The two-pass pilot uses 200 distinct development stories. Each field needs Spearman correlation at least 0.72 and quadratic weighted kappa at least 0.70. A change to pilot membership requires a new decision and preserves the prior result. Requests reuse exact settled responses. Slot extraction treats malformed results as unverified. Embeddings publish as a complete column. The remaining admitted features publish together after coverage checks.

Use `--development-panel 512` with extraction and verification to exercise a bounded, matched subset independently. These are research-only records. The panel shares the same ledger and snapshot verification limit. Its verdicts cannot authorize a grading assignment. The full route requires complete Tier 1 and allows at most 300 Stage 0 survivors including controls and any already reserved panel slots. G5 is a numerical coincidence. A model verdict alone cannot establish a real-world relationship.

The read-only `retrieval_audit.family_retrieval(conn)` test compares signed hashed text, dense cosine and their equal sum. It uses one fixed query per source family and excludes twins, threshold ladders, game-risk rows and held-out components. It checks whether any other family member appears among five neighbors. A separate mean reciprocal rank captures how early that first match appears. The source family is hidden from every scorer. This measures retrieval only. It gives no evidence about human preference.

### Proposals, grading and refits

```bash
"${loop[@]}" evaluate --out-dir "$STATE" --benchmark all --grader-file "$GRADER" --resume
"${loop[@]}" run-all --out-dir "$STATE" --catalog "$CATALOG" --as-of "$CAPTURED_AT" \
  --grader-file "$GRADER" --evidence "$EVIDENCE" --resume
"${loop[@]}" freeze-batch --out-dir "$STATE" --batch "$NUMBER" --plan "$PLAN"
# Only after Builder E returns the completed, matching assignment
"${loop[@]}" evaluate --out-dir "$STATE" --batch "$NUMBER" --grades "$EXPORT"
```

1. An offline proposal contains unoffered candidates. With no history, `propose-baseline` tests the Discover and random arms in a separate preview. That preview cannot become Batch 1.
2. Before freezing, E and Checker independently verify the exact grader, identity, wording, ordered answers, exclusions, prior offers, visibility, retirement and blind presentation. See the private input schemas enforced by `prospective.py` and the synthetic fixtures in `backend/tests/test_research_prospective.py`. The manifest binds the ordered display and first forecast contents. Its digest checks integrity. It cannot establish who supplied a receipt.
3. Only E offers cards through `/grade`. The first committed freeze must precede every offer. Never overwrite the original forecast on a retry. Later batches require completed prerequisites and their own checked plans. Grade the entire question separately from its members. Keep ties and presentation preferences separate from ordinal grades.
4. A matching completed export joins the warehouse once. Repeat the offline run with the same private grader file for refitting. Retrospective evaluation excludes the prospective responses. Log actual inclusion probabilities and limit Hájek estimates to supported populations. Report shared and discordant counts with exact tests on equal, distinct top lists. Report a deterministic grade call separately from any probability forecast.
5. Keep all records, keys and detailed metrics in the private warehouse. Public reports contain approved aggregates and architecture only. Never attach a deck, forecast, raw grade or billing history to a PR, issue or public page.

### Handoff checks

Use the gated CLI for enrichment. The older combined command now delegates to that CLI. A partial extraction cannot be used to fit a trait model. The small development panel keeps its original verification specification for exact replay. Full verification uses a separate versioned check of the event definitions specific to each operator. Matching two explicit numerical thresholds is distinct from matching two quoted odds.

The research checkout cannot publish assignments. For studies 1 and 2, supply a fresh private draft assignment name in the checked plan. On a single SQLite snapshot, E can check the frozen blind projection with `push_to_grade.bound_payload(conn, batch, blind_deck)`. It rechecks the ordered display, proposal, manifest and first forecasts. The legacy preview helpers do not verify assignments. Never use them to offer cards.

Finish and evaluate study 1 before study 2. Each study 2 reviewer must bind a fresh check to the complete study 1 result using `prior_result_sha256` in their receipt. This is the canonical JSON digest of the stored result record. A change to either review or the proposed order requires a new review. Both sides of every duel require a frozen reader face. Validate the prompt, ordered rows, values and footer again at offer. Keep the original observed Discover quotes and horizon bound to the feed receipt. A parser round trip alone cannot establish native visibility. E and Checker must verify the intended reader before offering. No other outstanding set is part of this handoff.

### Retrieval diagnostics

Run `retrieval_audit.family_retrieval(conn)` on the read-only Cloud warehouse. The fourth arm reranks the nearest five dense results by the sum of dense and signed text similarities. Set `alternate=True` to query from the second member in each family. These are correlated checks on the same families. Members sharing a mutually exclusive event cannot form a playable pair even if retrieval succeeds.

The parallel group generator also searches within the structured event cohort, retains the nearby-probability window and checks every ingredient against the same redundancy rules. `retrieval_audit.parallel_supply(conn)` compares the original window to this extension on identical development items with complete inputs. It counts retained proposals before diversity selection and verification. These proposals may overlap. They cannot count as distinct assignments or as evidence of appeal.

Use `retrieval_audit.family_retrieval(conn, dev_partition=0)` to explore local density as a correction for generic neighbors. Run partition 1 only after choosing the rule. The two partitions use disjoint source families as queries and share the same searchable development inventory. This diagnostic does not change retrieval.

Run `retrieval_audit.study_supply(conn)` in a read transaction to check structural capacity. It uses the currently covered development inputs in fixed order, the remaining shared shortlist allowance, the actual rendering checks and a dry run of the study quotas. It never offers partial inputs, records a verdict or reads a grade. Compare identical inputs and limits. Report both shortlist size and usable slots. A larger list can fill fewer slots.

For a paired diagnostic, set `PRAGMA query_only=ON`, begin a read transaction and run `retrieval_audit.window_supply(conn)`. Compare the first four price neighbors, a bounded search past conflicting neighbors, and then a preference for fuller lineups on exact ties. All three use the same development frames, identity checks, prior exposure exclusions and remaining shortlist budget. The last method only extends a parallel group if it keeps every original option, both scores and the other shortlisted questions. It runs after the control draw and requires the selected positions, study arms, matched controls and their anchors to stay fixed. Check control counts and group sizes separately. This diagnostic measures candidate coverage. It cannot establish which questions readers prefer or authorize an offer.

The fourth arm of `window_supply`, `contrast`, skips same-domain and same-predicate runs in the two numerical yardsticks. Apply the existing price margins to every pair. For dense contrasts first exclude tied prices and pairs without the required contrast in polarity or stakes, then take at most nine neighbors. Full redundancy checks still run. If a control used up an option needed by a provisional question, retry the same seeded draw with those questions reserved. Take the alternative only if it fills more study slots without reducing any arm, the number of controls or the number of larger groups. This is a conditional draw. Its comparisons are descriptive unless the sampling design is independently established. Keep the existing development panel separate.

Reproduce the structural test offline with `tests/test_research_candidate_windows.py`. For a wider replay, pass `mixed_panel(templates, seed)` into `retrieval_audit._window_comparison` with seeds 900 through 929 and budgets `(60, 120, 300)[seed % 3]`. Compare structured questions after subtracting matched controls. These tests use artificial inventories and measure supply only. No slots are spent.

For a new full shortlist, reserve plausible study members before diversity cuts. Give same-subject contrasts and numeric matches priority over generic scouts. Control matching requires observed activity on both legs. If too few anchor pairs have it, take the remaining measurable anchors in score order within the numerical-coincidence quota. Keep that sampling restriction visible when interpreting the controls. Failed control draws consume no quota. Never relax the matching tolerances, substitute exposure-linked members or backfill a missing arm with another.

Read `status` under `tier1.coverage` for counts from the current eligible title set. The durable cache also contains prior scopes. An unconfirmed single-title reservation remains charged against the cap. On resume other independent titles may advance, but the held request stays blocked and publication still requires full coverage. A pilot interruption, a new provider error or a budget stop still pauses the stage.

Before recording a Batch 2 proposal, require the matched link, generator and acquisition arm to agree on the control role. For fresh trials compare the copied prior score and rank against the original whole forecast. The member test copies the same prior score but ranks only the covered subset. Recheck those bindings at freeze, handoff and evaluation.

For new Batch 2 returns, use `structured_by_shape` for prospective ranking among the generated questions. Keep pairs and larger sets separate. `by_shape` retains the full draw for audit, including controls. `matched_pairs` tests the controls against their original partners. The Great versus plain Keep AUC uses frozen utility. Great versus all other grades has separate utility and probability AUCs, with the probability result absent when probabilities are incomplete. Compare only identical judged pools with complete model coverage. Preserve earlier evaluation records as originally written.

For each model with complete first forecasts, `exact_grade.actual_by_predicted` uses actual grades as rows and forecast grades as columns. Read the Great row for missed Greats and the Great column for false calls. `vs_constant_grade` compares each of the five possible constant answers on exactly those cards. Count correct forecasts in common and correct only on each side. These descriptive checks expose class imbalance. Never select a constant after grading and credit it as a prospective forecast. A rank alone supplies no grade call.

For new evaluations, `paired_yield` compares two complete frozen orders on one judged pool. Read the named baseline and challenger in each row. The top fifth is one list of floor(n / 5) items per method in that pool. The top twenty is separate and absent below twenty judgments. These are judged-pool ranks. Use `original_prefixes` to check whether all original nominations were graded. Do not infer earlier studies' list construction from these definitions.

Count shared items for both methods. The challenger gains its unique selections and gives up the baseline's unique selections. Report the difference separately for Great, plain Keep, Dull, Fix and Drop. Playable combines Great and Keep. The exact one-sided Great tail conditions on the frozen selections. A cutoff tie requires the range of possible differences under independent tie breaks. A policy order that departs from descending scores has no score-based bounds. These diagnostics cannot turn retrospective selection into a prospective test.

`whole_by_option_count` shows each size's model total, matched anchors and shuffled controls separately. The anchors are a subset of the model total. An absent arm has no measured rate. After component grading, `ordinary_parts_by_option_count` counts whole grades only where every independently scored part received plain Keep or Dull. Preserve the whole-first exposure order and report the component coverage alongside these counts. Duel votes never count as whole grades.

For each grader, size and arm, `component_yield_by_option_count` gives the fully judged count and all five whole-grade counts. Its `no_great_part` subset includes Fix and Drop parts. Divide Great wholes in this subset by **all fully judged wholes** in that cell for the guide's rate per hundred. For the separate ordinary opportunity rate, use only wholes whose parts all earned plain Keep or Dull for both numerator and denominator. No ordinary opportunities means an unavailable rate. Hold incomplete samples out of both reports.

For fresh Batch 2 proposals, the private `member_test_v1` comparison freezes three orders before display. Compare the current prior with an equal-weight mean of W1 divided by five and the group synergy score. Test the same mean at 80% weight plus 20% of the average E1 Great probability of its members. This fixed sensitivity test measures the contribution of standalone predictions to ranking on a common judged pool. It does not change the draw or predict additional grades. Rank pairs separately from larger sets. Report omitted groups when any member forecast is unavailable, exclude controls, and leave old proposals untouched. Treat a tied top-20 cutoff as descriptive.

For new member comparisons the policy is `decimal12_half_even`. Use the decimal representation of each input and exact arithmetic through the final formula. Round each derived score once to 12 decimal places, breaking half ties toward the even digit. Rank, compute AUC and bound the top 20 from those same stored scores. Keep the prior as supplied. This removes machine rounding differences at the cutoff without changing the weights. Report both possible Great ranges and conservative whole-minus-blend bounds. An older lock without this policy replays with its original arithmetic. Never pool policies or retrofit forecasts.

### Offer evidence under 884–886

Run only the research CLI. The old second-wave runner cannot send cards, and the former live importer delegates to the complete-export validator. Original offers, predictions and receipts stay immutable. A new face needs a new study. Keep every input, response and individual forecast outside git.

For new graded returns, `judged_order` reports the grade counts and Great precision and recall at five, ten and twenty in the common judged pool. A cutoff larger than the pool is absent. For a score-ordered list it also shows the smallest and largest possible Great count across ties. The mean rank of the Great cards by utility uses midranks. With G Great and M other cards it equals (G + 1) / 2 + M × (1 − AUC). Without a Great it is unavailable. A few high-ranked cards do not establish that a selector finds enough of them.

Before extraction or selection, quarantine connected stories by venue, internal market, twin, parent, ladder and normalized subject across both alias and primary fields. A name alone can be ambiguous. Treat the collision as unresolved and withhold it pending independent identification. Exclude both sides of past offers regardless of the vote. The only planned component repeats are from the verified parent assignment. Before exposure run

```bash
"${loop[@]}" check-handoff --batch "$NUMBER" --out-dir "$STATE" --blind "$BLIND"
```

For the first two studies E uses `bound_payload` on the exact frozen display, in one database snapshot. This checks every option and forecast again. The supported input contains a topic, a prompt, an empty subtitle and unique preview rows. When the installed adapter supports both optional fields, freeze Discover Yes/No as `source=discover` with `layout=binary`, other Discover cards as `discover` with `rows`, and Game cards as `guess` with `rows`. Discover singles use the recorded resolution date with Yes and No or named field contenders. Blind comparisons use ordered options with neutral values. A full-answer review can include true percentages and a supplied reveal. The clients print footers immediately, so never send a reveal in a pre-guess task. Legacy v1 projections without explicit fields are for offline replay only. The delivery function refuses them before recording a new handoff. Never add them to an existing frozen record or silently strip either field for an older importer. Confirm adapter compatibility before assignment. Check both listing modes independently of import, along with detail order and unanswered status. E owns all delivery and archive operations.

For the Discover comparison register before candidate selection. Use the following commands on private files, in order, before freeze and handoff.

```bash
"${loop[@]}" register-discover --out-dir "$STATE" --evidence "$SPEC"
"${loop[@]}" observe-discover --out-dir "$STATE" --evidence "$CAPTURE"
```

The registration binds the assignment, snapshot, grader, web request context digest and observation window in seconds. Use the web first page with GET /api/feed, limit 20, offset 0 and event_pct 0.15. The window is a design parameter capped at five minutes. E supplies the original response privately with request and receipt times, context, status, registration digest and a position-by-position mapping. Every position carries its original item digest and either an exclusion reason or ordered identities and display digest. The stored receipt preserves the response digest, edition when present, eligible order and exclusion counts. The plan and both independent reviews bind the observation digest. E and Checker must confirm authenticity and that the display and members correspond to the source item. Local validation alone cannot prove a live observation occurred. Reject a stale observation at handoff or first offer, a replacement page, omitted rows, an altered mapping or reordered display. Preserve the original even after a failed delivery.

Commit the first successful `check-handoff` transaction before any exposure. A retry preserves its time and digest. The ordered first displays must follow that receipt and precede their respective grades. Use the actual first display time for `offered_at`. For simultaneous inbox availability, supply a separate original `first_display_at` on every returned row in frozen display order. An undifferentiated timestamp is insufficient. Never construct times from positions or later answers.

Compare visible duel faces, ignoring transport metadata. Bind challenger wording to the source and retain the observed page order. Use one model for strongest components, require score-consistent ranks, and finish component grades before the first duel display. Report the control votes and control no-Great-part denominator separately from the proposed groups. Missing original records stay unresolved.

### Interpreting the comparisons

Use one feature version across all fitted and scored rows, including preference endpoints and retrieval backgrounds. A missing or inconsistent transform disables the dense arm across folds. Inspect coverage and actual fit modes by fold. Report within-fold Great versus plain Keep concordance and support separately from pooled scores. No pooled result proves a gain from folds that lack comparable classes. Compare equal original prefixes, credit overlap to both methods and leave missing prefixes unavailable. Rank by the original utility with stable ties before shuffling. Report coverage and estimated rates only for the sampling frame actually used.

For each judged shape, `coverage.probabilities` reports the target, excluded grades, missing probabilities, missed positives and scored-only AUC and squared error. It separates controls, non-controls and the intersection of scored cards across methods. The Great target includes all five grades. The playable target compares Great or plain Keep with Dull and excludes Fix and Drop, as in the fitted singles head. The random and Discover baselines are proxies. For new Discover comparisons, `coverage.discover_inputs` separately counts missing, zero, negative and positive source values before normalization. Suppression may overlap any of these. A numeric prediction alone cannot recover an earlier input state. Report unknown coverage separately. B2 fits only Great against the rest. Its earlier copies of the Great score in the playable field count as unsupported and remain in the original records. The playable comparison lists only methods that support that target. The separate playable probe inside E1 does not give B2 a playable forecast. A saved zero for a supported target is a prediction. A missing value stays missing. A full-pool Great Brier score or probability AUC requires complete probabilities. Compare methods on the same scored cards and check support for both classes. Utilities, ordinal predictions and whole-card rubric scores cannot fill a missing probability.

The experimental combination refit holds both compared questions out together. It uses only precommitted operator and rubric inputs from disjoint, complete, verified returns. It excludes controls and keeps pairs separate from larger sets. This is a retrospective diagnostic. Only a new, comparable blind human test can establish improved selection.

### Retrieval evidence and comparisons

Before counting source-family matches, require one consistent embedding version and 768 finite coordinates per eligible market. For older deterministic frame records, compare the stored bytes with the versioned development checkpoint. Quarantine an unlinked copy of an event-linked proposition and its connected stories before scoring or offering. Show development counts before vector availability, after vector availability, after complete transforms and after the candidate filters.

For held-out Great retrieval, a target fold needs training examples from both classes. If either class is missing, withhold the entire comparison and report the unsupported folds. Use the midpoint of each tied rank interval for median rank. At a cutoff, report guaranteed hits, targets in ties crossing the cutoff and expected hits under uniform tie resolution. Use those expectations for recall and enrichment. Renaming items cannot break a score tie.

In a Discover comparison, verify the challenger against the original standalone source or the accepted combination verdict for the exact wording and ordered options. Exclude controls from the challenger side. Record the observed order and first-display chronology separately from upload time.

### Checks before a new offer

Carry forward every earlier offer, including unanswered and temporarily absent stories, by grader through the predecessor registry. A successor lacking its pinned history cannot supply new work. The review must also reconcile offers made outside this registry or after the successor was built. Compare both visible grading instructions and all ordered row and footer fields from the saved projection.

At selection and handoff, compare both primary and secondary entities against prior alias digests even for stories absent from the current inventory. An entity can change roles between snapshots. The structural comparison index keeps both venue keys as opaque digests even when the catalog has no matching atom. A complete, pinned history from this version can carry through a successor without reprocessing the original ballots. If a previous import discarded keys or secondary entities, an offer was made outside this chain, or its completeness is unknown, require a complete recheck of that history before assignment. Include all versions of a wave, even superseded and partially answered versions. Recheck all members of larger groups. Do not overwrite the predecessor.

Compare the saved item kind that controls the badge and the first instruction printed by both clients. Count additional stored instructions separately. Use the feed's allocation over the entire exclusive field, including two-option contests, before projecting the visible leaders. Order equal prices by the source name in both representations.

Counterbalance the three factors across blocks at each position in Batch 4 and verify the odd and even positions across the entire assignment. For Batch 5 alternate the Discover side within each consecutive pair of duels while preserving the registered page order. Require the challenger's own frozen forecast on each duel. Verify randomization separately before attribution. The sign test is unweighted and the Hájek estimate uses inclusion probabilities.


Use the original outcome labels for market type and side. Two named outcomes remain named. When only No is priced, derive Yes from it. When both sides are priced, keep both source quotes for the card. For exclusive fields allocate whole percentages before slicing. A named favorite over the individual leg ceiling stays on its parent display only, subject to the same identity and exposure checks. Withhold an incomplete set of leading contenders. Withhold ambiguous labels and fields with fewer than two priced contenders. Recompile earlier materialized catalogs in a fresh warehouse with the predecessor split registry and the existing budget history intact. The reader requires the `source_quotes_v2` receipt. Keep the original assignments and their forecasts unchanged.

All new handoffs require explicit source and layout on every side. Compare rendered fields using the Pacific calendar convention for this owner study. An ISO calendar day or a declared UTC midnight retains its date. Other instants use the Pacific day. Different hidden context does not create different treatments. For the wording experiment, bind ordered labels to members and isolate each block and reference by connected story. Use the standalone challenger arm `exploit_e1` for a single, or the verified generator and matching acquisition arm for a combination.

For a previously imported set, E and Checker can run `projection_audit.compare_projection` inside the authorized environment. Supply the independently reviewed source faces, original ordered draft payload and saved ordered items, each with its own independently recorded canonical SHA-256. Preserve original draft keys and order. Report only mismatched field counts at each step. A digest of a different object, an upload count or an answer export cannot substitute for those inputs. Separate this diagnostic from writer confirmation, listing, first display and benchmark eligibility.

### Reproducible offline checks

Run `python -m pytest tests/test_research_offer_safety.py tests/test_research_source_faces.py tests/test_research_projection_audit.py tests/test_research_prospective.py` from the backend directory. The fixtures exercise reserve and comparison exclusions, visible contrasts, ties and constrained matching. Family retrieval uses expected first-hit credit and reciprocal rank across uniform ties. A dense shortlist that cuts through a tie keeps the dense scores and reports the ambiguous boundary. Control matching may reassign an earlier anchor within the existing screens. Filled slots are not a maximum-capacity estimate. Only measured zero activity counts toward the zero-volume quota.

### Archive practice replay

Run `python -m pytest tests/test_research_practice_replay.py` from the backend directory. This is an isolated test of historical comparison supply. The replay requires a separately reviewed inventory with original versions, including unanswered and superseded displays. A save export alone cannot prove completeness. Keep prior exposure separate from the approved revision used for preference training. Check the original sides, wording, grader and raw save order before fitting. Both nomination and fallback must use the same exclusions. The replay returns counts and a ranking digest and cannot deliver a deck.

### Fresh inventory comparison

Run `python -m tools.research_loop.cli propose-fresh --out-dir DIR --grader-file GRADER --evidence EVIDENCE` on a prepared successor warehouse with reviewed Tier 2 bindings. The command is offline. Keep the directory, reviewer key and evidence outside git. It prepares proposals only. Continue using the existing independent review, freeze, receipt, handoff and evaluation steps. E owns inbox publication. A missing input or short slate leaves the study unfinished.

#### Selection after Wave 8

For a new study, use `through_wave` of at least eight, including all pending exposures. `run-all` pauses after benchmarking without `--evidence`. Historical replay and baseline previews remain separate. Keep the screen and scores outside git. Use the same inventory and screen for the verification shortlist and proposal. Verification accepts `--evidence` and does not require whole-question forecasts yet. All existing provider, privacy, review and assignment restrictions still apply.

- Supply a reviewed `screen` object keyed by atom. Every leg needs positive measured `volume_24h`, `salience_0_4` of at least three, and a stable `entity_cluster`. Use the same cluster for aliases and throughout prior and reserved evidence when available. Join these clusters with catalog identities before excluding any member. Even an ineligible member may link two aliases. One connected group gets one question across both decks. The private warehouse saves the blocked stories and the links between other stories once per partition. Each proposal binds their digest. At freeze, handoff and evaluation, recompute exclusions with the frozen links and newly arrived exposures, including unanswered comparisons. Within a question, a shared protagonist is allowed for distinct outcomes or distinct honors.
- Every screen record needs four explicit scopes. Use `none` only when unrelated. The other admitted values are `broad_index`, `macro`, or `non_strike_business` for `asset`, `major_event` or `major_season` for `sport`, `us_national` for `politics`, and `other_weather` for `weather`. Unclassified scopes abstain. Crypto assets including token valuations, individual equity and commodity strikes, micro or obscure sports, foreign and subnational politics including district races, and daily city temperatures are ineligible at any rubric score. Source flags override contradictory annotations. These annotations require independent review.
- Listing time establishes eligibility only. The single model checks its actual feature names. Declare the external pair model inputs in `pair_features` and a separate calibrated `p_great` on every scored combination including controls. The reader rejects declared `is_fresh` inputs. It cannot verify the training history of an external model.
- Join the full screened pool on shared event family, honors, protagonist, geography or literal quantity and unit. Compare pairs with a market probability gap of 8 to 30 percentage points inclusive, before rounding. Select forty linked questions and ten separately matched shuffles. The same spread and screening checks apply to both. No unrelated numerical or free-scout backfill.
- A complete proposal needs at least one model pick with `P(Great) >= 0.35` on each deck. Discover comparison picks and random controls cannot satisfy the floor. This is a minimum stop rule, not a quality estimate. Preserve the exact predictions before offer. Report hits and calls separately on the model subset and with controls. Missing or degenerate denominators remain undefined.

#### Shared evidence and replay

The private JSON evidence has the following contract.

- Bind `snapshot_id` and `grader_id` to the warehouse and study. The inventory owner confirms `public_inventory` and `complete_history`. The reviewer must check completeness against the original manifests, including ungraded offers. The tool cannot establish completeness from these declarations.
- Supply `through_wave` as the last offered wave, including pending offers. Supply `waves` as a map from each decimal wave number starting at one to every prior member, including both sides of comparisons, and `reserved` as the historical split exclusions. Use structural identity fields only. Include the exact atom, market or venue key and every available subject alias, primary and secondary entity, story, twin, parent, entailment and wording key. Omit judgments. Use the full predecessor chain. For older imports missing comparison keys, rebuild structural history in a successor before use.
- For a fresh study, connect matching titles and canonical wording across all sources, even through rows that cannot be ranked. Keep those connections across both proposals. At freeze, handoff and first evaluation, rebuild them against the current exposure history, including either resolved side of an earlier comparison imported since selection. Exempt only the current offer and the permitted parent in a component study. A newly exposed member blocks the whole offer. Preserve the original predictions and any completed evaluation.
- Map eligible atoms to original timezone-aware listing timestamps under `first_public_at`. Every leg must have been listed after Dec 19 UTC and by snapshot time. A refresh or a change in an existing quote does not qualify.
- Supply `scores` keyed by combination identity or standalone atom. Each record carries the ordered `members` and `rubric` with `snap`, `humor`, `lift` and `play` from zero to four in tenths. For pairs include the frozen `e2` probability from a prior fit. Verify the scorer and training cutoff independently. A missing pair forecast excludes the pair. Missing rubric values also exclude any exception. The standalone-agnostic ranking uses only the four whole-question scores. No component grade, post-offer score or fabricated decimal tie-break is allowed.
- Five low-interest indicators are soft features in both fitted models. The above hard exclusions take precedence on new studies. Only two exceptional nominations across both proposals may clear the mainstream filter, each at 13.5 or higher. The fresh comparison rotates nominations from the prior, E2 and standalone-agnostic rankings within each operator. It targets 40 disjoint pairs and ten disjoint shuffled controls with unique matched anchors. This isolates two-way performance. Larger sets remain a separate study.
- In a completed study, `selected_by_size_and_generator` counts whole-question grades by number of options and generator family. Compare only the matched subset to its own shuffled controls. An absent comparison has no measured rate. These counts describe the selected questions. Measuring the generator before ranking requires a separate blind sample drawn before ranking.
- At each judged cutoff, `great_pool_ceiling` is the smaller of the cutoff and the number of Greats in that specific pool. Subtract the actual hits to get `great_reorder_headroom`, the most a perfect reordering could add. Compare model picks separately from controls. Never extrapolate this bound to ungraded inventory.
- For each top-20 comparison report the Great range for each method and the conservative challenger-minus-prior bounds across score ties. If either cutoff splits a tie, label the exact tails as conditional on the frozen key order. A key-driven difference alone is insufficient to show ranking value.
- Before binding the comparison with standalone forecasts, derive its expected coverage, scores and ranks from the original ordered members, whole-question inputs and standalone predictions. Check the saved copies against that expectation before writing. Preserve the original rounding policy for existing proposals.
- Before any prediction write, compare the selected pairs, ordered members, original E2 probabilities and rubric fields with the same source digest used for selection. Reject a changed input even when the copied scores still agree with their ranks. The original proposal binds the three pair orders, their scores, the frozen features and the input digest. All methods are evaluated on exactly the same judged inventory. Report model-only and control-inclusive results separately, with tied scores receiving half credit. Top-twenty recall refers to judged items only. In comparisons with the prior, A is the prior and B the challenger. Use `challenger_minus_prior` and `p_challenger_greater` for the challenger direction. The historical A-minus-B result and both tails remain available. The refit diagnostic uses held-out pairs and cannot substitute for a prospective result.

If export was interrupted after the first proposal commit, run `python -m tools.research_loop.cli resume-proposal --out-dir DIR --batch N` before any offer. Recovery checks the original rows and manifests and restores only identical artifacts. New interrupted proposals bind the expected manifests to the attempt. Recover each batch from that attempt. Repeating one recovery cannot complete the other. An underfilled study stays partial. An earlier proposal without recovery inputs requires the original records. Changed forecasts, faces and assignments still fail closed.

The retrieval audit keeps the previous stable selection alongside the lexical refill. In the heterogeneous price and embedding searches, a pair already ruled out by the existing wording-overlap check cannot use up the neighbor budget. In G5, structural skips inside the price margin also cost no refill probes, including when structural and wording conflicts overlap. The same rule covers a shared G3 location, G4 numerical key or any shared subject spelling already excluded by the pair check. Equal display titles also count as conflicts even when neither title has recognized words. Unknown locations never establish that link. Each anchor still has at most 16 full refill probes after the initial four. For long runs of wording rejections, bound the overlap using tokens common to a contiguous interval and the longest title in it. Skip the interval only when its minimum possible overlap exceeds the veto. For alternating conflicts, a small index combines the most frequent exclusions by position and scans the remaining positions in the same order. Single-use words count toward title length even though they cannot overlap another title. Heterogeneous intervals may still require individual checks. Final eligibility checks still apply and coverage is bounded. Report any displaced selections and controls as well as additions.

The read-only `pair_only_replay` compares dropping larger groups with replacing each one by at most one already generated, displayable pair from the same generator and group. The comparison uses the two-option quotas on the same Stage 0 inventory. It counts additional candidates, changes in provisional selections and any change to a matched control, its anchor or matching method. Per-family counts separate supply before shortlisting, pairs shortlisted and the final disjoint selections for each method. The first count can include overlapping ingredients. The standard shortlist remains intact. Full freshness checks, Tier 2 verification and blind grades are still required before drawing conclusions about quality.

### Arena exports

Use the dedicated `taste_arena_duel` export mode of `tools/ranking/grades.py` only in an authorized environment with a private output directory outside git. The normal Discover export skips Arena. The reader requires the original nested served turn, including the ordered pair, stable account identity, guesses, actuals, surprises, verdict, tags, time and check status. Ambiguous directional votes without that turn are rejected. The CLI can export the current revision available from the source. A private replay accepts the exported document or a complete mixed API response under `ranking_grades`. SQLite preserves distinct observed revisions in `arena_turns_v1`. Exact retries are idempotent. Neither direction nor a joint verdict supplies a single-market or whole-question grade.

For a complete directory of CLI responses, set `arena_dir` in the offline `prepare` sources map to the dedicated directory. Each JSON file must match its content digest. Any changed file, invalid response or conflicting save for the same account, duel and instant aborts the import. This checks the received documents only. Compare coverage against the source before treating the history as complete.

A missed lookup can produce the same gap as a zero-priced option. A bare string can match a label that an identifier alone cannot resolve. A position with a fallback can match an option that the position alone misses. Flag differing gaps across these ambiguous forms as unresolved and preserve later directly comparable changes.

`arena_history` counts distinct duels by account, observed versions and duels whose ordered card identities, titles, actual values or check flag changed across observed saves. It also flags a different point gap for the identical choice on the same side. A change in guess or verdict alone does not establish a change to scoring. The reader retains both versions. Compare both explicit option identifiers and positions across revisions. When the same identifier appears at different indices with different gaps, record the duel in `unresolved_reference_gap` (present only when nonzero). A fallback ID may have been ignored at either index. Only independent evidence of a changed basis contributes to `changed_basis`. If different identifiers share a position, the writer may have used a fallback. Do not attribute a score change to that position alone. `unresolved_pick_mapping` counts duels where references conflict or a common reference type is absent. A changed bare integer can represent a new slider value, a different option or the same option at another position. Without an ordered offer this remains unresolved. A structured request's identifier may be an unused fallback. A subsequent identifier-only request cannot prove it was the previously scored choice. Compare gaps within each representation separately in that case. An explicit noninteger position, including a Boolean, marks the choice unresolved. Ignore its fallback identifier when comparing gap changes and retain the complete answer. Never infer the position from an identifier. A conflicting or missing surface on a response carrying a duel stops the import before ordinal decoding. The standalone scorecard also excludes documents carrying Arena evidence when read directly. The export and storage comparisons preserve scalar types in nested guesses. A Boolean, an integer and a decimal representation can route to different scoring paths. The comparison ignores object key order after JSON decoding and preserves list order. Equivalent UTC offsets identify the same instant. Zero detected changes cannot establish what the reviewer saw. The response envelope may lack the original ordered options and prices. Keep these rows isolated until the offer and scoring evidence agree.
