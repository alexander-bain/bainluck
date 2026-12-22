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
4. **Two-Stage Synergy Scorer**: scores *pair synergy* beyond component strength (`synergy_score`, `familiarity_floor`, `prob_tension`, `intuition_inversion`, `stakes_contrast`, `ordinary_ingredients`)—explicitly rewarding combinations whose whole beats both component singles.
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
   - **15% Sealed Cluster Vault** (`cv_fold = NULL`, `is_sealed_eval = 1`): frozen clusters untouched during model selection. Once a vault cluster informs a design change, it permanently graduates to development and a fresh snapshot supplies the next vault.

### Core Evaluation Estimators
- **LOSCO (Leave-One-Story-Cluster-Out) Needle-in-a-Haystack Retrieval**: holds out one entire story cluster at a time and measures whether candidate generators recover valid partner atoms across the open catalog at matched proposal budgets.
- **Hajek IPW (Inverse Probability Weighting)**: de-biases exploration/exploitation arms using logged `sampling_propensity` values (`w_i = 1 / p_i`, self-normalized by $\sum w_i$) so high-score arms cannot appear better purely because they were sampled more often.
- **Exact Discordant Permutation Test**: compares paired models or combo-vs-component duels by permuting discordant outcomes only, producing exact p-values without large-sample normal approximations when batch counts are modest.
- **Isolated Lift Decomposition**: holds everything else constant so every reported gain attributes to exactly one layer:
  - *Retrieval lift*: same judge and card form, frozen snapshot, fixed proposal budget.
  - *Ranking lift*: identical candidate pool, same card wording, only order differs.
  - *Presentation lift*: identical atoms/pairs and order, only wording/difficulty/cardinality varies.
- **W1 Pre-Offer 5-Button Forecast Binding (compatible with `546`)**: before a grading batch is ever shown to a human, every candidate commits a frozen prediction row in `prospective_predictions` carrying `manifest_sha256`, `w1_score`, `w1_vector_json` (5-button distribution compatible with the `546` contract), and `predicted_grade`. Post-hoc edits are invalidated automatically by SHA-256 mismatch.

---

## 5. The Five-Batch Human Grading Curriculum

Human attention is the scarcest resource in the loop. Rather than collecting unfocused ratings, we run **5 structured batches of 50 cards each** (250 cards total per cycle), logging optional 1-tap post-grade combination failure chips and showing a post-vote odds flash after the grader locks their choice.

| Batch | Size | Name | Composition & Decision Unlocked |
|---|---|---|---|
| **1** | 50 cards | **Standalone Multi-Arm Calibration** | Stratified mix of (a) exploitation picks, (b) Discover blind-spot sleepers (including field legs and `<5%` longshots), (c) live Discover incumbent picks, (d) model-disagreement pairs, and (e) uniform random baseline with logged `sampling_propensity`. Unlocks Hajek-IPW standalone evaluation and Two-Head calibration. |
| **2** | 50 cards | **Combination Archetype Tournament** | Balanced draw across operators `G1`, `G1b`, `G2`, `G3`, `G4`, `G5`, and `G6` plus a popularity-matched random-pair control under Stage 0 anti-redundancy filtering. Identifies which relational families actually earn reader interest before investing in heavy synergy tuning. |
| **3** | 50 cards | **Component Singles + Synergy Duel** | Separate blind judgments of component singles paired with blind whole-vs-strongest-part duels (order-balanced, ties allowed). Directly measures *Great pairs where neither part was Great* and isolates true synergy from "one star carried a bystander." |
| **4** | 50 cards | **Wording, Difficulty & Cardinality Factorial** | Holds underlying atoms fixed while varying copy style (`shown_wording_style`), intuition-inversion difficulty framing, and card cardinality (pair vs compact set). Isolates presentation lift from retrieval and ranking lift. |
| **5** | 50 cards | **Prospective "Beat the Product" Dress Rehearsal** | End-to-end blind showdown of frozen model slate (`prospective_predictions` SHA-256 locked before display) against live Discover incumbent cards, with optional 1-tap post-grade combo failure chips (e.g., *redundant*, *unproven link*, *unfamiliar*, *unclear contrast*, *not surprising*) and post-vote odds flash for intuition calibration. |

*Note:* Any repeat or left/right order-swap card sets `is_repeat_swap = 1` so self-consistency is measured cleanly without double-counting independent observations.

---

## 6. Tier 1 & Tier 2 AI-Generated Data Plan

To keep compute bounded while covering the full open catalog, AI work splits strictly into a cheap high-coverage **Tier 1** pass and a targeted **Tier 2** shortlist pass:

| Tier | Models & Inputs | Outputs | Gating Metric |
|---|---|---|---|
| **Tier 1 — Full Open Catalog** | `gemini-embedding-001` (dense vector per canonical proposition) + `gemini-decision-2` (`AtomFrame` extraction & psychometric rubric) | `atom_semantics`: canonical frame slots (`primary_entity`, `geo_anchor`, `predicate_family`, `salient_number`, `salient_unit`, `horizon_bucket`), dense `embedding_f32`, continuous `0–4` anchored psychometric scores (familiarity, stakes, vivid scene, turning point, opposing reasons, rooting interest, novelty, curiosity, conversation, intuition, specificity, surprise), and `unaided_prior_p` (`unaided_prior_pct`). | **Spearman $\rho$** (rank correlation) and **Quadratic Weighted Kappa (QWK)** on human-labeled ordinal/continuous development folds—**not** a brittle 95% binary exact-match bar that penalizes adjacent `2` vs `3` ratings as total failures. |
| **Tier 2 — Shortlist Only** | Stronger reasoning/writing pass run **strictly** on top Stage-0-filtered relational candidates and final card slates | Evidence-backed factual-link verification (verify / abstain / mark numerical coincidence for `G5`), plus copy-linted card drafts (`prompt`, `headline`, `bridge_reason`, `context_line`). | Zero unsupported factual claims admitted on audited links; copy linter passes deterministically; human blind preference on Batch 3/4/5 duels. |

Every external model call reserves budget atomically in `spend_ledger` before execution and settles `charged_micros` on completion. No model call ever runs on a reader page load.

---

## 7. Exact Crash-Resumption Runbook

All work lives on branch **`research/discovery-combo-engine-20261221`**. Every stage is idempotent and checkpointed in SQLite (`run_metadata` + `spend_ledger` + `prospective_predictions`), so an interrupted run resumes cleanly without repeating completed API calls or corrupting splits.

### Cloud Handoff Split (Zero Laptop Dependency)

| Stage | Owner / Lane | Responsibility | Artifact Handed Off |
|---|---|---|---|
| **1. Option A — Local Sprint** | Local research worktree | Bootstrap warehouse schema, ingest snapshot + historical judgments with safe decoding, build alias-aware `story_cluster_id` splits, verify Stage 0 quotient and dry-run pipeline tests. | Clean branch push + reproducible SQLite schema/CLI on `research/discovery-combo-engine-20261221`. |
| **2. Cloud Research Loop** | **Astra 6.3 / Builder B** | Execute Tier-1 embeddings/frames under `spend_ledger` caps, fit Layer 1 Two-Head + BT & Layer 2 synergy models across 5-Fold Cluster-CV, freeze `prospective_predictions` manifests, and compile Batch 1–5 slates. | Frozen batch manifests with `manifest_sha256`, CV scorecards, and updated `/evals`-safe aggregate totals. |
| **3. Grading Surface** | **Builder E (`/grade`)** | Render frozen Batch 1–5 slates blindly with order balancing, surface-safe decoding, optional 1-tap combo failure chips, and post-vote odds flash. Export completed `unified_judgments` rows back to the warehouse. | Exported judgment slice linked to `as_of_snapshot_id` and `batch_id`. |
| **4. Snapshots & Baseline** | **Atlas / Speed** | Capture timestamped catalog exports plus live Discover incumbent scores/ranks and performance baselines so comparisons stay synchronized to the same instant. | Immutable `catalog_snapshots` entry + `source_db_sha256`. |
| **5. Independent Verification** | **Checker** | Verify split hygiene (zero cross-fold `story_cluster_id` leaks), confirm `manifest_sha256` predates grading timestamps, audit surface decoding (`label_fun_choice`, `label_claim` exclusion), confirm `/evals` copy bans and zero privacy leaks. | Signed verification comment on the tracking issue (totals only). |

### Resumable CLI Workflow (`tools/research_loop/cli.py`)

**Implemented today (one-command offline run)** from repo root of `research/discovery-combo-engine-20261221`:

```bash
git checkout research/discovery-combo-engine-20261221
PYTHONDONTWRITEBYTECODE=1 python3.12 -B -m tools.research_loop.cli run-all \
  --catalog /path/to/dec19_catalog.sqlite \
  --out-dir /path/to/private-output-dir-outside-git
```

The `run-all` entrypoint writes `research_warehouse.sqlite`, `run_summary.json`, blinded Batch 1 / Batch 2 decks, private keys, and unblinded preview markdown strictly outside the git working tree. It runs: cached Gemini trait loading → permissive catalog atomization → multi-surface judgment reconciliation → deterministic `AtomFrame` extraction → leak-free 5-fold `story_cluster_id` CV → unconfounded within-characterized-pool CV → LOSCO Needle-in-a-Haystack retrieval → full non-sealed model fitting & catalog scoring → Stage 0 + `G1..G5` combination generation → historical pair redundancy audit → prospective prediction freezing & batch staging.

**Planned cloud subcommands (Astra 6.3 / Builder B follow-on on this branch)** — wire resumable per-stage checkpoints around the existing library modules (`gemini_adapter.py`, `bainluck_export_v2.py`, `eval_harness.py`, `stage_batches.py`):

- `status` — inspect persisted `run_metadata` & `spend_ledger` checkpoints
- `extract-semantics --resume` — run Tier-1 `gemini-embedding-001` & continuous `0–4` rubric + Tier-2 top-300 factual-link verifier under atomic `spend_ledger` caps
- `freeze-batch --batch N --size 50` — emit SHA-256-locked Batches 3–5 manifests
- `evaluate --batch N` — compute Hajek IPW + exact discordant permutation tests once graded exports return

> **Crash-resume rule.** Never delete the private warehouse SQLite DB or `spend_ledger` to retry a failed step. Inspect `run_metadata` and `spend_ledger` first, keep `--out-dir` strictly outside git, and never publish private market titles, IDs, grades, or spend figures in docs, PRs, `/evals`, or GitHub issues. If a sealed vault cluster is ever inspected during debugging, mark it `is_sealed_eval = 0` immediately and re-freeze a new vault from a later snapshot before making any claim.
