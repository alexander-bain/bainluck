# Bain Luck

[![CI](https://github.com/alexander-bain/bainluck/actions/workflows/ci.yml/badge.svg)](https://github.com/alexander-bain/bainluck/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11+-blue.svg)](https://www.python.org/downloads/)
[![Next.js 14](https://img.shields.io/badge/Next.js-14-black.svg)](https://nextjs.org/)

**Probability, not betting. The world's honest guess about what happens next.**

This is NOT a gambling product. We show you one clean number, thoughtfully blended from algorithms, prediction markets, and sportsbooks. Nothing to bet, nothing to buy.

Bain Luck started with sports and now covers politics, economics, entertainment, tech, geopolitics, and weather.

**[Live Site](https://bainluck.com)** · **[Discover Feed](https://bainluck.com/discover)** · **[Calibration](https://bainluck.com/calibration)** · **[Evals](https://bainluck.com/evals)** · **[API Docs](https://api.bainluck.com/docs)**

New to the repo? **[Start here](docs/START-HERE.md)**: what the product is, what matters now, who does what and where everything lives.

---

## Why

> At the 2026 Australian Open, Carlos Alcaraz beat Alexander Zverev in a five-set tennis semifinal. So why did his odds run from 98% up two sets to 14%, the brink of elimination, before he won?

That swing (an adductor injury, a near-collapse, a fifth-set comeback) is the story of the match, and it's invisible in the final score. Bain Luck gives each outcome one honest number and shows you how that number moved.

It isn't just sports. The same probability lines tracked who would stand in Taylor Swift's wedding party ahead of her July 2026 wedding, how many rate cuts the Fed delivers this year, and which movie tops Netflix this week. If the world is guessing about it, there's a number, and the way the number moves is the story.

## What makes it different

- **One number per outcome.** Sources are combined into a single probability with a weighted median (staleness-decayed, share-capped) — not an average, because one heavy source must not be able to straddle the midpoint alone. Weights are hand-set priors today; a fitted-skill harness is specified in [docs/aggregation-weighting-methodology.md](docs/aggregation-weighting-methodology.md) and will only replace them if it beats them out-of-time. See [`aggregation.py`](backend/app/utils/aggregation.py). When sources disagree, that's a data problem to fix, not a feature to display.
- **Public calibration.** The [calibration page](https://bainluck.com/calibration) shows how often our probabilities were right, broken out by category, over every graded outcome back to 2021 — `curl -s https://api.bainluck.com/api/calibration | jq .total_outcomes` for the current count. Each outcome is graded against a registered settlement authority. It's the scoreboard we hold ourselves to.
- **No gambling formats.** Formats like -140 or +3000 never appear anywhere. Every number is a probability.
- **Honest charts.** No smoothing and a fixed 0-100 axis. Real movement is the product.

## Features

- **Discover feed**: ranked, story-grouped prediction cards across every category, with grouped comparisons and collections for big occasions
- **Oddly Fun, the games**: a daily game of fifteen cards (guess the chance, beat Pure Luck, compare with friends), an endless Rodeo, and a head-to-head Showdown. A nightly writer on the server drafts the cards and players rate them; hand-scheduled sets have been the bridge while the writer matures
- **Probability-first event pages**: blended win probability charts, market maps, player props, championship paths
- **Cross-source aggregation**: algorithms, prediction markets, and sportsbooks inform one probability per outcome. Sources and inputs include ESPN, DataGolf, MLB Stats API, Kalshi, Polymarket, and a consensus from 12+ sportsbooks via The Odds API.
- **Championship grids**: visual probability grids for NBA, NHL, MLB, NFL, and Golf
- **Multi-platform**: web (Next.js), an iPhone app on the App Store with iPad and Mac from the same SwiftUI code, Apple Watch app (ships; the complication is not yet wired)
- **Real-time**: live game updates, ESPN win probability, score tracking
- **Tested**: thousands of backend (pytest), frontend (Jest), and native (XCTest) tests, run on every push. Exact counts move every day, so they aren't pinned here — `cd backend && pytest --collect-only -q | tail -1` is the current one

## Under the hood

- **Stories, not markets.** The feed ranks stories: a golf tournament is one story with forty markets inside it, not forty competing cards. Ranking the story is what keeps a just-ended World Cup above a routine Tuesday slate.
- **Blending, and the honest state of it.** Sources combine by weighted median with staleness decay and a per-source weight cap. The weights themselves (`betting` 3.0, `espn` 1.5, models 1.0, markets 0.8) are **hand-set priors with no recorded empirical basis** — that is the current truth, not the goal. [docs/aggregation-weighting-methodology.md](docs/aggregation-weighting-methodology.md) specifies how they get replaced by weights earned from measured per-category skill; that harness is staged, not shipped, and promoting it is gated on beating the hand-set weights out-of-time.
- **Calibration as infrastructure.** Graded outcomes are scored against a registered settlement authority, with provenance tiers and versioned populations, so the public accuracy page can survive a skeptical audit. The counts are deliberately not repeated here — the endpoint reports them (`total_outcomes`, `total_markets`, `total_winners` on `GET /api/calibration`), and a number copied into a README is a number that stops matching the meter.
- **Eval-gated changes.** A fenced eval workshop turns hard-won definitions (what counts as "stale," what counts as "settled") into versioned fixture corpora that gate CI, and adversarial audit passes review the riskiest shipped diffs.

## Tech Stack

| Component | Technology | Hosting |
|-----------|------------|---------|
| Backend API | FastAPI (Python 3.11+) | Heroku |
| Database | PostgreSQL | Heroku Postgres |
| Task Queue | Celery + Redis | Heroku Redis |
| Frontend | Next.js 14 (React) | Vercel |
| iOS/macOS | SwiftUI (shared codebase) | App Store; builds through Xcode Cloud |
| watchOS | SwiftUI (app ships; complication unwired) | Direct install |

**Data Sources:** The Odds API, Kalshi, Polymarket, ESPN, DataGolf, MLB Stats API

## How it's built

One person owns this repo and directs AI agents that work in parallel lanes: two for the server, one for the website, one for the app, one for builds and Apple's platform pieces, a research lane for Content Understanding, and a judge that grades blind and pushes nothing. A coordinating agent keeps the one priority list, reviews anything a reader will see, and brings each decision to the owner as lettered options with one recommendation.

Every change is one branch and one pull request. An independent review bot reads each consequential change at its head, and CI is the only integrator. Product judgment stays human: taste, ranking and calibration calls are the owner's. They are recorded on a public [decision log](https://github.com/alexander-bain/bainluck/issues/12538) and sorted by subject in [docs/STANDING-DECISIONS.md](docs/STANDING-DECISIONS.md). The live queue is the [NOW issue](https://github.com/alexander-bain/bainluck/issues/11852), the single source of priority.

## Project Structure

```
bainluck/
├── backend/
│   ├── app/
│   │   ├── main.py              # FastAPI entry point
│   │   ├── models/              # SQLAlchemy models
│   │   ├── routes/              # API endpoints
│   │   ├── services/            # External API clients
│   │   ├── tasks/               # Celery tasks (incl. sentinels)
│   │   └── utils/               # Pure logic
│   ├── alembic/                 # Database migrations
│   └── tests/                   # Backend test suite
├── frontend/
│   ├── app/                     # Next.js app router
│   ├── components/              # React components
│   └── lib/                     # API client, types
├── ios/Bain Luck/               # iOS + macOS + watchOS (SwiftUI)
├── scripts/                     # Operational scripts
└── docs/                        # Documentation
```

## Documentation

| Doc | Purpose |
|-----|---------|
| [Start here](docs/START-HERE.md) | The map for a new person or agent: product, priorities, roles, where things live, how a change lands |
| [PRD](docs/PRD.md) | The product's voice: what it is, what comes first, journeys, measures, principles |
| [Standing decisions](docs/STANDING-DECISIONS.md) | The owner's decisions since November 2026, by subject |
| [Architecture](docs/architecture-reference.md) | System design, aggregation, resilience |
| [Weighting Methodology](docs/aggregation-weighting-methodology.md) | How today's hand-set source weights become fitted-skill weights (staged, not live) |
| [Product Brain](docs/PRODUCT-BRAIN.md) | The four pillars, and the rulings before November 2026 with the reasoning behind them |
| [Feature Reference](docs/feature-reference.md) | Detailed feature documentation |
| [Design System](docs/design-system.md) | Colors, typography, components |
| [Completed Features](docs/completed-features.md) | Shipped features log |
| [Gotchas](docs/gotchas-reference.md) | Known pitfalls and workarounds |
| [NOW](https://github.com/alexander-bain/bainluck/issues/11852) | The single source of priority |

## API

The API is documented at [api.bainluck.com/docs](https://api.bainluck.com/docs) (Swagger UI).

Key endpoints:
- `GET /api/events` lists events with probabilities
- `GET /api/events/{id}` returns event detail with full history
- `GET /api/feed` serves the Discover feed (events + futures)
- `GET /api/events/typeahead` powers search suggestions
- `GET /api/calibration` returns calibration data by category

## License

[MIT](LICENSE)
