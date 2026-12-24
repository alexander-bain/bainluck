# docs/ — the Bain Luck documentation index

*Brought up to date Fri Dec 18, 2026.* One screen to find your way around. **New here? Read [`START-HERE.md`](START-HERE.md) first**: what the product is, what matters now, who does what, where everything lives and how a change lands. `CLAUDE.md` at the repo root is the always-loaded rulebook and gotcha hot list; everything below is the deeper reference.

When you change something, update the doc named in **Update trigger** in the same change.

> **Work records live on GitHub Issues, not here (ruling 870: A).** GitHub Issues
> are the work record (lead, priority, evidence, next step, completion test), the
> launch Project is the planning view, and [NOW, issue #11852](https://github.com/alexander-bain/bainluck/issues/11852)
> is the short active summary where active priorities appear. The owner's decisions
> are on the [decision log, #12538](https://github.com/alexander-bain/bainluck/issues/12538).
> These docs hold judgment, architecture and reference, never ordering.

> Convention: living docs sit in `docs/`. Point-in-time artifacts (superseded strategy, old prompts,
> dated diagnoses, finished programs) live in `docs/archive/` (see `docs/archive/README.md`).
> A dated one-off must not pass for a living doc; where one still sits here, the table says so.

## Start, judgment & product voice
| Doc | Purpose | Update trigger |
|-----|---------|----------------|
| `START-HERE.md` | The map for a new person or agent: product, priorities, roles, where things live, how a change lands, what never goes on GitHub | When priorities, roles, the thread's number or the landing rules change |
| `PRD.md` | Product voice: what it is, what comes first, journeys, feature map, measures, principles (rev 2026-12-12) | When product theses or priorities change (the owner's rulings) |
| `EVALUATIONS.md` | Living measurement guide: how Bain Luck knows it is getting better, proposed measures, experimental discipline and scorecard (#14083, 870: A) | When a measure definition, comparison design or scorecard rule changes |
| `STANDING-DECISIONS.md` | The owner's decisions since November 2026, by subject, each with its number on the decision log | When a decision that outlives its day is logged on #12538 |
| `PRODUCT-BRAIN.md` | The four pillars, the eight standing rulings and every ruling before November 2026 with its WHY. CI-guarded; never rewritten wholesale | Only by ruling; new pre-log style rulings are files in `rulings/` |
| `rulings/` | One file per ruling, 001 onward (`rulings/README.md` has the form) | When a ruling of that kind is made |
| `doctrine.md` | The general clauses lifted out of rulings | When a ruling mints a general clause |
| `lessons.md` | Rules learned from reviews and incidents, landed from #12549 | Weekly, from #12549 |
| `decisions-2026-07-06.md` | Decision register for the calibration "done" bar and related rulings | Closed; kept as the record |

## How work lands
| Doc | Purpose | Update trigger |
|-----|---------|----------------|
| `release-loop/tier-b-review-brief.md` | What the installed review checks on every Tier B pull request, and who accepts and merges | When the review or merge rule changes (a gate change) |
| `release-loop/live-path.md` | The two-minute lane for live delivery fixes | When the live-path gate changes |
| `ci-recovery.md` | Resuming after a diagnosed CI infrastructure failure | When recovery rules change |
| `live-settings.md` | What production runs and where each setting lives | When a production setting changes |
| `alert-intake.md` | How production errors and failed CI become issues | When the alert rails change |
| `github-workflow.md` | Labels, automated issue intake and the pull request CI triggers (current); its board and handoff-lane sections are history | When labels, intake or CI triggers change |

## Architecture & engineering reference
| Doc | Purpose | Update trigger |
|-----|---------|----------------|
| `architecture-reference.md` | Core system design: aggregation, resilience, matching, tasks, sentinels, cockpit, admin | When architecture changes |
| `gotchas-reference.md` | Full gotcha catalog + incident learnings (CLAUDE.md keeps the hot list) | When a new gotcha is discovered |
| `quality-audit.md` | Audit-script usage + check catalog | When checks are added/removed |
| `hill-climb-guide.md` | Matching-accuracy hill-climb playbook (measure → fix bucket → re-measure) | When matching layers/gotchas change |
| `aggregation-weighting-methodology.md` | How the blended probability + source weights are computed | When source weights or the blend change |

## Feature & product docs
| Doc | Purpose | Update trigger |
|-----|---------|----------------|
| `feature-reference.md` | Detailed per-feature documentation (files, endpoints, behavior) | When features ship or change |
| `completed-features.md` | Chronological shipped-features log | When features ship |
| `design-system.md` | Visual system: color, type, motion, voice, components, settled-state & concept-page patterns | When design tokens or patterns change |
| `interestingness-rules.md` | Alex's Discover interestingness rules (R1–R10) | When Discover ranking rules change |
| `discover-labeling.md` | Discover labeling/eval methodology | When the labeling/eval loop changes |
| `product-pitch.md` | The short external product pitch | When positioning changes |
| `design/grouping-primitives.md` | How groupings, round-up cards and containers are built from primitives. Read before any grouping, container or Discover card work | When a primitive is added or changed |
| `containers/catalog-2026-11.md` | The kinds of container (collection) and which definitions come first | When the catalog changes |
| `collection-publication-operator.md` | Publishing or withdrawing a reviewed collection | When publication rules change |
| `content-understanding-signals.md` | Every Content Understanding field: what writes it, what reads it | When the writer's schema changes |
| `cu-fact-labeling-guidelines.md` | One page for a labeler on the fact-labeling page | When labeling rules change |
| `factory/README.md` | The Factory page: what it shows and how it is fed | When the page changes |
| `chart-design-spec.md` | Chart principles (fixed 0–100 axis, no smoothing, settled journey) | When chart rules change |

## Strategy & program docs (living)
| Doc | Purpose | Update trigger |
|-----|---------|----------------|
| `strategy-instant-answers.md` | Instant Answers program: fastest merged entity-question answer (search + speed) | When the search/speed program changes |
| `search-curation-spec.md` | Search result curation spec | When search curation rules change |
| `app-store-launch-plan.md` | The plan for the first App Store submission (Sept 2026). Historical: the app is on the App Store; the next build's list is #14822 | Closed |
| `strategy-live-context.md` | The live second screen and the catcher's-son test | When the live program changes |

## Runbooks & playbooks
| Doc | Purpose | Update trigger |
|-----|---------|----------------|
| `calibration-diagnosis-playbooks.md` | Step-by-step calibration diagnosis recipes | When a new diagnosis class is learned |
| `search-fts-runbook.md` | Postgres full-text search runbook | When search indexing changes |
| `alert-intake.md` | Alert-intake operating model (auto-filed issues → board) | When the alert/sentinel rails change |

## Specialized references
| Path | Purpose |
|------|---------|
| `chart_census.md` | Inventory of chart surfaces across web and native |
| `audits/` | Point-in-time audit outputs |
| `designs/`, `mockups/`, `design-handoffs/` | HTML mockups & design handoff bundles |

## Retired ways of working (history only: do not follow)
The way work is assigned, reviewed and released changed on Nov 2, 2026 (Day 0). The current rules are `CLAUDE.md` ("Development Workflow") and `START-HERE.md`. These describe what came before and each now says so at its top:

| Path | What it described |
|------|-------------------|
| `../DAILY-OPERATIONS.md` | The owner's runbook under operating models v4 and v5: runners, inboxes, `YOUR-TURN.md` |
| `lane-workflow.md` | The Sept 29 lanes (live, discover, latency and others) and their dispatch |
| `fleet-controls.md` | Starting, pausing and throttling the old worker fleet |
| `LAUNCH-LEDGER.md` | The August launch-readiness ledger |
| `mystery-shopper-lane.md` | The old "shopper" lane |
| `release-loop/claude-before-day0-20261101.md` | `CLAUDE.md` as it stood before Day 0, preserved byte for byte (CI-guarded) |

## Archive
`docs/archive/` holds superseded strategy docs, retired program plans, old prompts,
dated diagnoses, setup guides, and the final backlog snapshot — preserved, never
deleted. See `archive/README.md`. Notable entries retired on 2026-07-31:

- `archive/backlog-2026-07-24-final.md` — the retired strategic backlog (board owns priority now)
- `archive/execution-plan-2026-07-13.md`, `archive/issue-roadmap-2026-q3.md` — superseded planning docs
- `archive/calibration-project.md`, `archive/championship-grids-project.md`, `archive/prediction-market-improvement-plan.md`,
  `archive/golf-product-strategy.md`, `archive/tv-mode-plan.md`, `archive/ios-code-quality-plan.md` — finished or superseded programs
- `archive/ga4-setup-guide.md`, `archive/ga4-setup-prompt.md`, `archive/ios-app-setup-guide.md` — one-time setup guides
- `archive/design-brief-event-detail-v2.md`, `archive/claude-design-context.md`, `archive/design-handoffs/` (the weather + economics chat transcripts) — consumed design briefs
- `archive/sports-page-leak-diagnosis-2026-06-18.md`, `archive/us-open-market-coverage-diagnosis-2026-06-18.md`,
  `archive/weather-market-inventory.md`, `archive/ds-veteran-analysis.md`, `archive/trip-recap-and-next-steps.md` — dated one-offs
