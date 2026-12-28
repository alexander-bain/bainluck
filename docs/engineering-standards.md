# Engineering Standards

Standing engineering rules for keeping Bain Luck fast to ship, consistent across
platforms, and resilient in production. These complement the constitution and
the numbered rulings in [doctrine.md](doctrine.md). They apply pragmatically to
new and touched code, and do not block urgent small fixes or authorize
standalone architecture-only rewrites.

## 1. Shared Content Understanding Spine over Bespoke Hacks

New Discover comparisons, Search recall, Related Markets, and artwork resolve
through the shared `Entity`, `cu_entity_links`, and `cu_frame` spine rather than
adding bespoke ticker prefixes, hand-curated portrait lists, or one-off title
regexes (extending Doctrine Clause 30).

- One-off fallbacks are allowed only to preserve existing behavior while a
  generic replacement rolls out behind a flag.
- When a new surface needs a fact about an entity, market window, or
  measurement, add it to the shared schema/helper so every surface benefits.

## 2. Server-Computed View Contracts for Multi-Platform Parity

Canonical display decisions — matched outcomes on Search cards, instant-answer
strips, settled-state labels, unified helper balances, and game-round state —
are computed once in the backend API payload so Web and iOS stay thin renderers.

- Avoid duplicating ranking, eligibility, rounding, or payout math across
  TypeScript and Swift.
- When adding a canonical field for both platforms, document its exact JSON
  contract and nullability in the PR summary so the sibling client can adopt it
  without re-deriving rules.

## 3. Rider-Only God-File Splits (No Cleanup Sprints)

Do not pause product delivery for standalone rewrites or cleanup sprints. Keep
all new route, service, and UI modules domain-scoped, and split high-churn
monoliths (`events.py`, `ChanceGame.tsx`, `DailyGameView12619.swift`,
`tasks/__init__.py`) strictly as riders on active feature ships where the split
immediately eliminates lane collisions and unnecessary context cost.

- Leave lower-churn large files alone until active work actually collides in
  them.
- Preserve existing public URLs, response shapes, and test imports with thin
  re-exports during incremental splits.

## 4. Worker Queue Isolation by Latency Class

Separate Celery tasks by latency sensitivity and runtime cost:

- `realtime`: live game data and tight-period operational beats.
- `worker-background` (strict `priority` order via `queue_order_strategy`):
  `discover_base`, `scout_nightly`, `freshness_warmers`, then general FIFO
  `background` backfills. Short-cadence user-facing warmers must never queue
  behind multi-minute bulk backfills. (This four-tier order is the target
  layout; until #16742 lands, `worker-background` runs `discover_base`,
  `scout_nightly`, and `background` without `freshness_warmers`.)
- `heavy`: calibration/precompute warmers, daily/weekly sentinels, and
  long-running passes that must not be cycled by main-app releases.
- Every high-frequency warmer must carry an explicit `expires` bound so stale
  fires are dropped rather than replayed back-to-back.
- Keep `task_routes` and `beat_schedule` `"options": {"queue": ...}` literals
  explicit and identical (beat options override `task_routes` at dispatch).

## 5. Plain Domain Names for New Production Files

Name new production files after the domain or user surface they serve (for
example `search.py`, `entity_artwork.py`, `DailyGame.tsx`), not after issue
numbers. Keep issue numbers in commit messages, PR titles, and test filenames.

- Do not mass-rename existing production files; rename only when moving code
  during a feature rider.
