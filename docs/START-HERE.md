# Start here

*For a person or an agent meeting Bain Luck for the first time. Ten minutes on this page and you can work. Brought up to date Fri Dec 25, 2026, with version 1.2 submitted.*

`CLAUDE.md` at the repository root holds the rules. This page is the map: what the product is, what matters now, who does what, where everything lives, and how a change reaches a reader. When a document disagrees with the owner's current words, his words win; after that, `CLAUDE.md`.

## 1. What Bain Luck is

> This is NOT a gambling product. We show you one clean number, thoughtfully blended from algorithms, prediction markets, and sportsbooks. Nothing to bet, nothing to buy.

In ten seconds: Bain Luck shows what is likely to happen next, in one clear percentage. Follow how it changes live, discover what is worth watching, or try guessing it yourself.

It runs at [bainluck.com](https://bainluck.com) and as an iPhone app on the App Store (version 1.1 live; version 1.2 submitted Dec 25), with iPad, Mac and Apple Watch built from the same code. One person owns it. AI agents, working in parallel lanes, build it.

## 2. What exists today

| Surface | What a person does there | Where to look |
|---|---|---|
| **Discover** | Scrolls a ranked feed of cards: one market, a grouped comparison, something that just moved | `backend/app/routes/feed.py`, `frontend/app/discover` |
| **Event pages** | One game or event: the blended chance, its chart, the props, related futures markets | `backend/app/routes/events.py`, `frontend/app/events` |
| **Futures pages** | One futures market: every outcome and how it has moved | `backend/app/routes/futures.py`, `frontend/app/futures` |
| **Sports** | Tonight's games, league by league | `backend/app/routes/sports.py`, `frontend/app/sports` |
| **Search** | Finds any team, person, event or market | `GET /api/events/search`, `GET /api/events/typeahead`, `backend/app/utils/cu_entity_search.py`, `frontend/app/search` |
| **My Stuff & Radar** | What you follow, what you pinned, and Your Probability Radar | `frontend/app/my-stuff`, `frontend/components/radar`, `backend/app/services/probability_radar_service.py` |
| **Oddly Fun, the games** | **The Daily:** fifteen cards in three steps; guess the chance, beat Pure Luck, compare with friends. **The Rodeo:** sliders, one after another, until a guess misses by more than 20. **Showdown:** 5, 10 or 15 cards (with Quit) on one phone, or by a link, on a call (SharePlay), or in Messages (`BainLuckMessages`) | `frontend/app/guess`, `backend/app/routes/guess.py`, `backend/app/utils/guess_daily.py`, the app's Play tab |
| **Collections** | A landing page for one occasion: an awards night, an NFL week, an election. In code and among ourselves the word is **container** | `backend/app/routes/containers.py`, `frontend/app/containers`, `docs/design/grouping-primitives.md` |
| **Category pages** | Politics, economics, entertainment, weather | `frontend/app/politics` and its siblings |
| **Calibration** | How often our numbers turned out right | `/calibration`, `backend/app/routes/calibration.py` |
| **Evals** | What we have to be good at, and the number today | `/evals`, issue #14083, [`EVALUATIONS.md`](EVALUATIONS.md) |
| **The Factory** | A picture of the work moving through the lanes | `/factory`, `docs/factory/README.md` |

The stack: a FastAPI server with Postgres, Redis and Celery on Heroku; a Next.js website on Vercel; SwiftUI apps. `docs/architecture-reference.md` has the detail.

## 3. What matters now

Ruled by the owner on Sat Dec 12, 2026 (decision 777: A), with work-record structure set by 870: A on Fri Dec 18, 2026. GitHub Issues are the work record (lead, priority, evidence, next step, completion test), the launch Project is the planning view, and **NOW, issue #11852**, is the short active summary of active priorities and who is doing what.

**The floor under everything: the app does what it is supposed to do.** A broken first run, a missing game or a wrong number goes ahead of any list.

| # | Priority | What a person gets |
|---|---|---|
| 1 | **Users** | A first game worth finishing, a reason and a way to come back tomorrow, an easy way to bring a friend |
| 2 | **The evals story** | A public page that says how good we are at search, card quality, visual variety, Discover's order, grouping, matching, coverage and speed |
| 3 | **World-class Content Understanding** | Search and Discover that know who and what every market is about, and things no venue lists |

Every piece of work names its **pillar** (MATCHING, DISCOVER, FORMATTING or TRUTH) and its **ship**: what a person will be able to see or do. A measurement earns a place only when it unblocks a ship.

## 4. Who does what

| Who | Does | Does not |
|---|---|---|
| **Alex, the owner** | Taste, priority, scope and every product ruling. His own line for what cannot be undone: a migration or anything new the server stores, a deletion, money, keys and settings, the App Store | Run commands; merge routine code |
| **Fable, the coordinator** | Keeps NOW true and writes each lane's list. Reviews a change a reader sees, a change that destroys data, and a change to an eval or a gate. Makes numbered Calls. Brings a decision to the owner as lettered options with one recommendation | Approve, merge or push a lane's work |
| **The lanes** | Build. **Speed:** the server's speed and reliability, and the Daily's schedule. **Atlas:** the server. **Builder B:** Content Understanding and search. **Builder C:** the app. **Builder E:** the website. **Builder F:** builds, and Apple's platform pieces | Take another lane's entry; sit idle |
| **The Checker** | Judges: reads a head, grades blind, reports. Pushes nothing | |
| **The installed review** (`claude[bot]`) | Reviews every Tier B pull request at its head, from `docs/release-loop/tier-b-review-brief.md` | |

## 5. Where things live

| You want | Go to |
|---|---|
| Work record & active summary | **GitHub Issues** (work record), launch Project (planning view), and **NOW, #11852** (short active summary of active priorities) |
| Measurement guide | [`EVALUATIONS.md`](EVALUATIONS.md): how we measure discovery, combinations, quality and reliability (#14083) |
| What a lane just did | The lanes' thread. Its number is in `.github/now-lines-issue.txt` (#16540 today) |
| What the owner has decided | The decision log, **#12538** (older ones: #12537). By subject: [`STANDING-DECISIONS.md`](STANDING-DECISIONS.md) |
| The rules | `CLAUDE.md` |
| The product's voice and its success measures | [`PRD.md`](PRD.md) |
| Rulings before November 2026, with their reasons | [`PRODUCT-BRAIN.md`](PRODUCT-BRAIN.md), `docs/rulings/`, `docs/doctrine.md` |
| Lessons from reviews and incidents | #12549, landed in [`lessons.md`](lessons.md) |
| How the system is built | [`architecture-reference.md`](architecture-reference.md) |
| Pitfalls, with their stories | [`gotchas-reference.md`](gotchas-reference.md); the short list is in `CLAUDE.md` |
| Design tokens and patterns | [`design-system.md`](design-system.md) |
| Every document, by kind | [`README.md`](README.md) in this folder |

The epics that hold most of today's work:

| Epic | Issue |
|---|---|
| The daily game | #12619 |
| The new-person funnel | #14563 |
| Content Understanding, and its exam | #13897, #13898 |
| The evals program | #14083 |
| Live speed | #10090 |
| The next build's list | #14822 |
| Collections drafted for coming occasions | #12609 |

## 6. How a change reaches a reader

1. **An issue first.** It names the pillar and the ship, says what is true today, and ends with "Done when".
2. **One branch and one pull request per change.** Its first line is `Fable: needed (reader-visible | destructive | eval)` or `Fable: not needed (tests | CI tooling | docs | switched off: <switch> | server fields)`. No line means needed.
3. **The gates, before you push.** Server: `cd backend && python3 -m pytest tests/test_startup.py -v`. Website: `cd frontend && npm run build`, then `npm run typecheck`. Every fix adds a guard test for its class.
4. **Review.** Tier A merges on green checks. Tier B needs the installed review's approval at the head. Where the change is reader-visible, destructive or touches an eval, it also needs Fable's ACCEPT at that same head. Then the window that opened the pull request merges it.
5. **Release.** CI is the only integrator. Master deploys by itself: the server to Heroku, the website to Vercel. The app goes out as a build, cut on the coordinator's line and sent to Apple only on the owner's.
6. **Afterwards.** Read production and say what a reader now sees. A lane posts three kinds of line on the thread and no others: "ready to look", "live" and "stuck".

## 7. The rules that bite first

- **The blend is the product.** One probability per outcome. Sources that disagree are a data bug to fix, not a thing to show.
- **Settled means settled.** A finished thing shows its result everywhere, at once.
- **An error never looks like an empty page.** A refusal is a refusal.
- **No gambling formats and no enticements.** Every number is a probability. Say market, futures market, prop and event; keep "question" for a sentence that asks. Never say "stale": say when a number was read.
- **No model call inside `GET /api/feed`.**
- **The server's machinery writes the games' cards.** No lane writes them by hand (574: A). Hand-scheduled days were a bridge (676: A).
- **No sign-in wall** (590: A), and the server does not remember a signed-out player (546).
- **Build nothing a platform already provides.** GitHub, Heroku, Vercel, Better Stack, Xcode Cloud and the installed review cover approvals, deploys, rollbacks, monitoring and signing.
- **Nobody cancels a test run. Nobody dismisses a review or a scanner note.**

## 8. This repository is public

It is public on purpose, so write as if a stranger is reading. These never go into an issue, a comment, a commit or a document:

- Credentials, keys, tokens or the contents of any `.env` file. No lane opens `.env*`.
- Anyone's personal details, a tester's name, or a named person's scores.
- What anything costs.
- Traffic as whole numbers. Shares and ratios only.
- The words, topics or answers of today's or a coming Daily card. Name a card by its day and id.
- A public link to a test build of the app.

## 9. Reading production safely

- **Public reads, slowly** (ten a minute at most): `/api/health` gives the served commit; `/api/feed`, `/api/events/<id>`, `/api/futures/<id>`, `/api/guess/today`, `/api/guess/board` and `/api/containers/<slug>` give what a reader gets. The server is `https://api.bainluck.com`.
- **Admin reads** go only through `tools/admin/readonly_read.py`, only to the addresses in `tools/admin/readonly_allowlist.json`, and the script's one-line log is posted on the issue. A new address needs the owner's yes once. Anything that writes, deletes or changes a setting goes to the owner every time.
- **A read of production's database** is the owner's own line each time.
- **No test, picture or proof writes to production.**

## 10. Words we use

| Word | Means |
|---|---|
| market, futures market, prop, event | The things we show. Use these names |
| the blend | The one probability per outcome, combined from every source |
| container, collection | The same thing. "Container" in code and among ourselves; "collection" is the word a reader sees. Never "page" |
| grouping | A way of combining markets into one Discover card |
| Content Understanding, CU | Knowing who and what each market is about (#13897) |
| the Daily, the Rodeo, Showdown | The three games, together called Oddly Fun |
| Pure Luck | The opponent to beat: a player that guesses by luck alone |
| DNPL | The live path that shows a new number on an open screen when it arrives, before it is stored (`docs/live-settings.md`). It is never switched off |
| PREQ | Performance, reliability, efficiency and quality. A fix for one must not cost the others |
| shipping | The day a build is sent to Apple |
| a Call | A numbered decision by the coordinator. "undo N" reverses it |
| pillar, ship | What every issue names: one of MATCHING, DISCOVER, FORMATTING, TRUTH, and what a person will see or do |

## 11. Your first hour

1. Read `CLAUDE.md`, all of it. The numbered pitfalls at its end are rules.
2. Read NOW (#11852). Find your lane's list, or the issue you were pointed at.
3. Read that issue's "Done when" and whatever it links.
4. `git fetch origin master`. Answer "does the code do this?" from `origin/master`, never from a shared checkout. Do your work in your own worktree.
5. Before you say anything about production, read it (section 9).
6. Post "taking #N" on the lanes' thread, and start.
