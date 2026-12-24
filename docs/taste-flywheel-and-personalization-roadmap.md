# Taste Flywheel & Game Personalization Roadmap

- **Updated:** 2026-12-21
- **Status:** Living architecture & cross-lane index (crash-resumable)
- **Pillars:** MATCHING · DISCOVER · FORMATTING · TRUTH
- **Privacy rule:** Aggregate totals, architecture, and issue/PR pointers only — zero market titles, IDs, individual grades, queries, or spend figures.

---

## 1. Active PR Stack & Live Grading State

| Track | Branch / PR | Status |
|---|---|---|
| Research loop & offline baselines | Draft PR `#16302` (`research/discovery-combo-engine-20261221`) | Base branch; original evidence kept read-only |
| Cloud cross-fit ranking & verification | Draft PR `#16304` (`research/discovery-combo-551-cloud`) | Active Cloud B correction writer (Rulings 884–886) |
| Web/iOS grading inbox parity & 0/50 archive | PR `#16307` (Issue `#16306`) | CI green + approved; awaiting iPhone Simulator check |
| Discover sleepers, bundle compiler & cloud courier | Draft PR `#16308` (`product/discover-sleepers-and-bundles-20261221`) | Updated to `4abcf7af1e` resolving all 3 Checker findings (`39` backend tests, `ruff` clean) |
| Public `/evals` finding & combining story | Draft PR `#16309` (`evals/finding-and-combining-story-20261221`) | Checker `PASS scoped`; adding behavioral-signals transparency disclosure |
| Taste Arena duels, Clover companion & helper payouts | Draft PR `#16310` (`feat/taste-arena-companion-grading-20261221`, Issue `#16313`) | Backend + Web + iOS Native verified green |

**Live `/grade` batches delivered (`private-drafts/v1`, `preview_rows` format):**
- Wave 1 completed (`100/100`): `label-drafts-research-singles-01`, `label-drafts-research-combos-01`
- Wave 2 completed (`150/150`): `label-drafts-research-singles-02`, `label-drafts-research-combos-02`, `label-drafts-research-synergy-03`
- Wave 3 live at `0/50` (`100` cards): `label-drafts-research-w3-discover-50` (live observed `GET /api/feed` vs `E1 v3`), `label-drafts-research-w3-combos-50` (`40` disjoint Tier-2 combos + `10` matched shuffled controls)

---

## 2. Audit of All Four Human & Player Feedback Loops (2026-12-21)

| Signal | What It Captures | Actually Used Today | What Is Missing | Tracking Issue |
|---|---|---|---|---|
| **Founder & helper `/grade` + Taste Arena** | 5-way grades (`Great`/`Keep`/`Fix`/`Dull`/`Drop`), pairwise picks, unaided probability guesses (`surprise`), optional `issue_tags` | Drives `E1`/`E2` offline research & Wave 1–3 selection (`#16304`); Taste Arena (`#16310`) adds playable duels, Clover companion, transparent wallet & 1-tap payouts | Needs merge + Checker review of `#16310`, then warehouse export join of `surface="taste_arena_duel"` | `#16313`, `#14083` |
| **In-game card thumbs + 5 down-reasons** (`guess_card_ratings`, `guess_card_user_ratings`) | `card_up`, `card_down`, `down_unknown_subject`, `down_too_hard`, `down_too_obvious`, `down_confusing`, `down_not_interesting` | `guess_rodeo_bank.py:328–390` retires `srv-*` Rodeo cards where `card_down > card_up` and feeds totals to the Rodeo writer; `guess_quality.py` shows them on the owner quality table | Not yet joined into `E1`/`E2` discovery ranking, base Discover scoring, or cross-surface taste models | `#16311`, `#14971`, `#15363` |
| **Discover `♥`/pins/opens/shares vs `"X"`/left-swipes** (`user_seen_markets` & interaction events) | Per-user category/entity interest & dismisses; already-seen IDs | `personalization.py:64–81` applies per-user `[0.15x, 3.0x]` multipliers inside `GET /api/feed`; `feed.py:13279–13295` skips seen items | Crowd-level aggregate `♥`/pin-vs-`"X"`/dismiss rates are not yet exported into `E1`/`E2` training or global base Discover ranking | `#16311` |
| **`"My Stuff"` preferences** (`PersonalizationContext`) | Followed/local/alma-mater teams, roster players, `More`/`Normal`/`Less`/`Hide` sport tiers, pinned markets | Drives per-user Discover feed ranking (`personalization.py`) | **Daily (`/guess`) stays identical for all players.** `load_served_rodeo_cards` (`guess_rodeo_bank.py:2736`) and Showdown dealing (`guess_showdown.py:463, 788`) take no `user_id` or `PersonalizationContext` today | `#16312`, `#14919`, `#15481` |

---

## 3. Target Sequencing
1. **Unblock Web/iOS grading parity & Taste Arena (`P0/P1`):** land `#16307` → review/merge `#16310` (`#16313`) so helpers have an intuitive playable duel interface, Clover companion, transparent earnings, and 1-tap owner payouts.
2. **Global Behavioral Taste Flywheel (`P1`, `#16311`):** add anonymized aggregate export of `guess_card_ratings`, Discover `♥`/pin-vs-`"X"` rates, and `taste_arena_duel` rows; run leak-free grouped-CV ablation before touching live base ranking.
3. **Personalized Rodeo & Group-Safe Showdown (`P2`, `#16312`):** pass optional `PersonalizationContext` into solo Rodeo dealing (skip player's own `down` ratings, weight followed teams/topics & Discover signals) and intersect participant `Hide` tiers for group Showdown — leaving **Daily** 100% invariant across all players.
4. **Public Transparency (`/evals`, `#16309`):** keep public copy honest about what everyday play/feed signals already do vs what does not yet train or score global ranking models.
