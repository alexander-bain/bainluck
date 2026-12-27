# Bain Luck — Product Requirements Document

*Revised Fri Dec 25, 2026 (post-1.2 submission refresh). Earlier revisions: 2026-12-12, 2026-08-24, 2026-07-14, 2026-05-15. This document is the product's voice. GitHub Issues are the work record, the launch Project is the planning view, and NOW (#11852) is the short active summary where active priorities appear. The owner's decisions are on the decision log (#12538), sorted by subject in [`STANDING-DECISIONS.md`](STANDING-DECISIONS.md). New here? Read [`START-HERE.md`](START-HERE.md) first.*

## 1. What Bain Luck is

> This is NOT a gambling product. We show you one clean number, thoughtfully blended from algorithms, prediction markets, and sportsbooks. Nothing to bet, nothing to buy.

Bain Luck turns what sportsbooks, prediction markets and models say into **one probability per outcome**, across sports, politics, economics, entertainment, weather, technology and culture. A person sees "62%", not "-150 / +130" and not an order book.

**North Star:** the most engaging way to explore what the world thinks will happen.

It is three things, and all three start with the same thought, "what do you think the chance is?":

- **Something to pull up while you watch.** One number that moves with the game, and the props that say what kind of game it is.
- **Something to browse.** Discover surfaces what you would not have searched for.
- **A game to play together.** Guess the chance, beat Pure Luck, send it to a friend.

**The blend is the product.** One clean number per outcome, never a comparison of sources. When sources disagree, that is almost always our data bug to fix upstream. The few deliberate comparison surfaces are flagged as such.

**The anti-thesis.** The usual way to learn what the world expects is a betting app that answers while urging you to bet. Bain Luck is the clean room: the same knowledge and no enticement. No odds formats, anywhere, ever.

**Live:** https://bainluck.com · the iPhone app on the App Store (version 1.1 live; version 1.2 submitted Dec 25) · `/calibration` · `/evals`

---

## 2. What comes first

Ruled by the owner on Sat Dec 12, 2026 (decision 777: A), now that 1.1 is released.

### The floor: the app does what it is supposed to do

Reliability is not a rank among the priorities. It sits under all of them. A broken first run, a missing game or a wrong number goes ahead of any list. The owner's quality bar (2026-07-13) names what breaks trust: the thing you search for does not show up; it shows up twice because sources have not merged; the props and futures that belong on an event page are missing or unreadable; something finished still looks live; or the interface is simply worse than a betting app's, so the person gives up and opens one.

What the floor is measured by:

- **A game never goes missing** from the Sports tab, and a scheduled Daily day survives the loss of any one card (Call 301).
- **Settled means settled.** Heroes show winners, cards show results, props show the script graded, charts show the finished journey.
- **No number without its age.** A number last read more than 30 minutes ago says when it was read. We never say "stale".
- **Nothing rearranges under a reader** after a screen has loaded.
- **Speed a person feels** (the latency charter, owner rulings of 2026-08-24 and 08-26): the cold paths lead every report: first load of Discover, Sports and My Stuff, and a cold search. Bars: tab first load p50 at or under 1,000 ms, cold search p50 at or under 1,000 ms, cold typeahead p50 at or under 500 ms, and no single sample over 6,000 ms. Warm numbers are supporting evidence and never lead.
- **Charts worth opening:** at least one point per open hour, no smoothing, a fixed 0 to 100 axis.
- **Public claims invite checking.** A count is never copied into prose; prose points at the meter.

### Priority 1: users

Win people and keep them, sustainably: the game, notifications, marketing, email. The game is the front door (section 4). The work is the funnel from a first arrival to a second day and a sent invitation (#14563), and whatever the numbers from marketing show next.

### Priority 2: the evals story

Say publicly, on `/evals`, how good Bain Luck is at each thing it has to be good at: search, card quality, visual variety, Discover's order, grouping creativity, matching, coverage in both directions, and speed (#14083). An area with no measure says "not measured yet". Every measure serves a ship; none is built for its own sake.

### Priority 3: world-class Content Understanding

Know who and what every market is about, and use that to make things no venue lists: a search that understands a name, a collection that assembles itself, a comparison nobody else would think to draw, a card the game could not otherwise write (#13897; its exam is #13898). If we only pass along what a venue lists, we are easy to copy.

July's ordered list (Discover, event pages with props as the story, Instant Answers, concept pages and hubs, multi-platform) stays as the surfaces these three improve.

---

## 3. Who it is for

**Curious people** who follow sports, politics or the news casually and enjoy probability as light entertainment. They want "73% chance" without learning odds or order books.

**They want:** a quick answer to "how likely is that?"; a surprise worth repeating out loud; a fun test of their own sense of things; one number they can trust.

**They do not want:** betting advice or picks; volume, liquidity or order books; a dense professional screen; a forced sign-up; any urging to gamble.

**Accounts.** Nobody needs one to start (590: A). The signed-out product is whole. We ask at the moment there is something to lose: after the first follow, the first finished game or the tenth swipe. An account brings a Discover feed that learns, teams and markets one tap away on every device, and a game record that is kept. The server does not remember a signed-out player (546).

**Where we are.** The product has very few users. That is a freedom to use: try things, put them in front of people, keep what works. Getting and keeping users is now the first priority, and what they do will set the work after that.

---

## 4. Journeys

### The front door: today's game

A person arrives from a link a friend sent, from an advertisement, or by opening the app cold. Any of the three should land on something they understand in seconds.

1. **Play without an account.** The Daily is fifteen cards in three steps: five Easy taps, five Medium picks from four, five Hard sliders. Each card asks for the chance of something real. The reveal shows the world's number, how far off the guess was, and a line of good-natured roasting.
2. **See how you did.** A score against Pure Luck, a chart of the chance of winning as the game went, and the day's board.
3. **A reason to return.** Under the curve: "Back tomorrow?" A yes opens a short list: sign in, get the app, challenge a friend (728). For a website player the app comes first, because it can say when tomorrow's game is ready (778: C).
4. **Bring someone.** The invitation to a friend is the most obvious thing on the result screen (726: C). A friend who plays from the link lands on the sender's board.
5. **Then the rest of the product.** Things to follow drawn from the cards just played, and Discover as a place to "study" for tomorrow.

The promise behind it, in the owner's words: come play this free game; sign in if you liked it; make an account to see your place on the board, track your numbers over time and get an experience made for you. The work is to deliver on that. The first-run funnel is counted at three doors: the game, a cold open of the app, and an event card sent by a friend (#14563).

Two rules keep the game worth returning to. A player is never shown a card that is not new. And the cards are to be written by the server's own machinery, built to learn from players' ratings; no lane writes them by hand (574: A). Hand-scheduled days were the bridge while the nightly writer proved itself (676: A).

### The pre-game ritual (the props thesis)

Before a game he is watching, a fan opens the event page **for the props**. Before kickoff the props are **the script**: what the world expects tonight. During the game, movement against the script says how tonight is different: the win chance says who is winning; the props say what kind of game this is. Afterwards the script is graded: what hit. This must read perfectly on a phone.

### Instant answers

A person hears a name and types it. The right event or market comes first, as one merged thing, faster than a betting app. Four number searches are being built for people who think in chances, not names: close races, around a number, big leads, long shots (775: A, #15578).

### The live second screen

During a game or a tournament the event page is the second screen: the live blended chance, correct to the minute, with its age shown. **Its test is the catcher's-son test:** a thirteen-year-old who has never used the app opens it mid-event and can answer "who's winning, and what's about to happen?" in ten seconds (`docs/strategy-live-context.md`).

### Coming back

A notification when the day's game is ready (the app's morning reminder). A Live Activity for a followed team's game, by itself; a notification only when asked for (525). The morning digest is switched off for everyone but the owner until it is rebuilt (532: A). The daily email is parked and is finished only if players ask for it (741: A, 778: C). One good notification a day beats ten mediocre ones.

### Playing with friends

Showdown: 5, 10 or 15 cards (with Quit) on one phone in the iPhone app, or ten cards against someone by a link, on a call (SharePlay), or in Messages (`BainLuckMessages`). A group's own board. A challenge link that carries the day's subjects as half-sentences. Social is a garnish on discovery, never a network.

---

## 5. Feature map

### Discover (the default)
A ranked stream of the most interesting things right now: single markets, grouped comparisons, movers, collections. Stories are ranked, not markets: a tournament is one story. Deterministic explanations come first; model-written hooks are bounded, asynchronous and never needed to understand page one. Diversity caps are scoped by card type, so a flood is capped and no tab is emptied. A left swipe is a soft downrank, never a dismissal. A first-run pick gives its kind of card up to three of the first ten seats for a week (405: A). New card forms, sets and containers are graded blind before they go public (363: A).

### Search
Full-text search across events, concept pages, futures markets and teams. The bar: the right thing, merged, first, fast. The number searches (above) add a second way in.

### Sports and event pages
Tonight's games by league. An event page has the blended win chance as its hero, a chart with the blend prominent and sources faint, the props, related futures markets and the path to a championship. No smoothing: movement is the product. The page's top stays as it is until a design beats it (752).

### Collections ("containers" among ourselves)
A landing page for one occasion: an awards night, an NFL week, a playoff, an election. A container is dynamically generated, visually diverse and inclusive of related content; ten event cards in a row is not one. Done well, a container is a reason to send a fan a notification. Design: `docs/design/grouping-primitives.md`. Drafted for coming occasions: #12609.

### Category pages
Politics, entertainment, economics, weather: themed dashboards, each with its own visual forms.

### My Stuff
What a person follows and pins. Follow takes one tap. A reader who follows something opens the app on My Stuff; a reader with nothing opens on Discover (295: A).

### Oddly Fun: the games
The Daily (section 4). The Rodeo: sliders one after another; stay within 20 points of the world's number and the run goes on; your handicap is your average miss. Showdown: 5, 10 or 15 cards (with Quit) on one phone in the iPhone app, or ten cards by a link, SharePlay, or Messages (`BainLuckMessages`); closest guess takes each. Your Probability Radar (#16662) summarizes what you are sharpest at against a coin flip across play and grading. Every game is open to someone not signed in (748: A). A finished game is kept (470: A). The day's public board lists every finished game under an assigned name (744: A). On the website the games live at `/guess`; in the app, on the Play tab.

### Calibration (`/calibration`)
The public trust engine: reliability curves over every graded outcome, by source and by category, with sample counts, confidence intervals, small-bucket suppression, examples to click through and a corrections log. The meter is `GET /api/calibration`; prose never repeats its counts. House method: **assume our bug**. A miscalibrated curve is our capture, linkage or grading error until proven otherwise. Methodology and its history: `docs/calibration-methodology-ledger.md`.

### Evals (`/evals`)
What we have to be good at, how we know, and the number today (priority 2). Definitions, comparison rules and proposed tests live in [`EVALUATIONS.md`](EVALUATIONS.md); dated totals and tracking live on `/evals` and `#14083`.

### Platforms
- **iPhone:** the main way in. Version 1.1 is live with the games; version 1.2 (submitted Dec 25) adds Showdown length/Quit, SharePlay, Messages (`BainLuckMessages`), and pull/refresh polish. Live Activities, game alerts and a choice of app icons are in.
- **Website:** the whole product, the games' shareable front door, and the admin surface.
- **Apple Watch:** an app for a glance at the games you follow.
- **iPad and Mac:** the same code; each gets its own pass later.
- **Where Apple offers a standard piece, we use it** (87: A): Safari's Smart App Banner and Live Activities today, SharePlay next.

### Admin
Six-section layout (Health, Analytics, Content Quality, Data & Matching, Bug Reports, Access & Invites) with health tiles, unified Taste/Labeling grading (unified Helper/Balance readout pending merge in #16732), and deep pages behind each (#16556). Detection belongs to sentinels; the owner's judgment is spent on taste and on what ships.

---

## 6. Data and machinery (summary; detail in `docs/architecture-reference.md`)

**Sources:** sportsbooks through The Odds API; Kalshi and Polymarket; ESPN; StatPal; DataGolf; the MLB Stats API; TMDB, Pexels and Wikipedia for pictures.

**Core pieces.** The **event registry** finds or creates one event per real thing; a claim with no id never absorbs another (ruling 048). The **entity registry** (`entities` and `cu_entity_links`, #13903) and one matching engine tie markets to events and named subjects. **Aggregation** is a weighted median with staleness decay and a per-source cap; the weights are hand-set and labeled as such, with a fitted replacement specified in `docs/aggregation-weighting-methodology.md`. **Feed ranking** has candidate pools, a quality classifier, caps and bounded personalization, plus generic CU-linked comparison rendering behind `?kit=1&cu=1` (#16738). The **live path** shows a new number on an open screen when it arrives, before it is stored, and is never switched off. The **game's machinery** drafts each night's cards, has a second model judge them, keeps spares, and keeps a stand-in set behind them so that a day is never an error. **Content Understanding** profiles what each market is about and links its people, teams and places to known things.

**Truth capture.** A venue's own retention is measured, not assumed, and settlement evidence is captured before it expires (`app/utils/kalshi_retention.py`).

**Quality machinery.** The matching audit in four layers; sentinels that file issues with evidence (RED means REAL); guard tests for every fixed class of bug; independent review of every Tier B change by the installed review; a blind judge for the things only taste can grade.

---

## 7. Measures

Numbers live on their meters, not here. Traffic is reported as shares and ratios, never as whole counts.

| Priority | Measure | Meter |
|---|---|---|
| Floor | Served commit and health; a day's games all present; the Daily served every day | `/api/health`, the sentinels, #12619 |
| Floor | Felt speed on the cold paths (section 2) | the timing store; `/evals` once drawn |
| 1 · Users | The funnel by door: arrived, first card, finished Easy, finished all fifteen, back the next day, invitation sent | the server's anonymous counter (`/api/admin/funnel-summary`, read through `tools/admin/readonly_read.py`), #14563 |
| 1 · Users | Of those asked how they want to be told about tomorrow: app, email or not at all | the same counter (#15585, #15588) |
| 1 · Users | Thumbs on cards and faces on roasts, by who wrote the night's set | `/api/guess/admin/quality`, #12619 |
| 2 · Evals | Eight areas, each with a dated number or "not measured yet" | `/evals`, [`EVALUATIONS.md`](EVALUATIONS.md), #14083 |
| 3 · Content Understanding | Share of markets linked to a known person, team or place; the wrong-link rate on a blind sample; the sealed exam's score | #13897, #13898 |
| Truth | Calibration by source and category | `/calibration`, `GET /api/calibration` |
| Matching | The four audit layers at their bars; duplicate events at zero | `backend/scripts/audit_matching_quality.py` |

---

## 8. Principles

1. **Probability first, visual first.** Percentages and charts, never odds formats.
2. **The blend is the product.** One number per outcome.
3. **Movement is the product.** No smoothing, a fixed 0 to 100 axis. A jagged line that is true beats a smooth one that lies.
4. **Discovery first.** Surface what people did not know to look for.
5. **No gambling language and no enticements.** No volume, no liquidity, no "best bets".
6. **Settled means settled.** A finished thing looks finished everywhere, at once.
7. **Assume our bug.**
8. **Machines detect; people judge.** A sentinel finds and files. The owner's eye is the ship gate, never the smoke detector.
9. **Transparency builds the brand.** Public calibration, public corrections, public evals, and documents that invite a skeptic's own check.
10. **Show value before asking for anything.** No sign-in wall; the ask comes when there is something to lose.
11. **Never thirsty.** A streak, a reminder or an invitation earns its place by being fun or useful.
12. **A number a reader cannot reconstruct is not honest yet.** Where a page pools or filters, it says so on screen.
13. **Built by machinery, improved by use.** Cards, groupings and collections are generated, graded and learned from. The aim is that nothing a reader sees depends on someone writing it by hand each day.
14. **PREQ.** Performance, reliability, efficiency and quality: a fix for one does not cost the others.

---

## 9. Non-goals

Bain Luck is **not** a sportsbook or betting interface, a trading platform, a pick-selling service, a terminal for professionals, or a social network. It shows information and never a transaction. Betting markets are an input to a probability, never a call to action.

---

## 10. Tech stack

| Component | Technology | Hosting |
|---|---|---|
| Server | FastAPI (Python 3.11+) | Heroku |
| Database | PostgreSQL | Heroku Postgres |
| Task queue | Celery and Redis | Heroku Redis |
| Website | Next.js 14 | Vercel |
| iPhone, iPad, Mac, Watch | SwiftUI, one shared codebase | The App Store; builds through Xcode Cloud |
| Sign-in | Firebase Auth (Apple and Google) | Google Cloud |
| Analytics and errors | GA4, with consent; an anonymous first-party counter; Sentry; Better Stack | |
| Models | Bounded, asynchronous enrichment and the nightly card writers. Never inside `GET /api/feed` | |

One branch and one pull request per change. CI is the only integrator, and master deploys by itself. The working rules are in `CLAUDE.md`; who does what is in [`START-HERE.md`](START-HERE.md).

---

## 11. Reference documents

| Document | Purpose |
|---|---|
| GitHub Issues, launch Project, NOW (#11852) | Work record (issues), planning view (launch Project) and short active summary of active priorities (NOW) |
| [`START-HERE.md`](START-HERE.md) | The map for a new person or agent |
| [`EVALUATIONS.md`](EVALUATIONS.md) | Living measurement guide and scorecard (#14083, 870: A); proposed tests are separate from results |
| [`STANDING-DECISIONS.md`](STANDING-DECISIONS.md) | The owner's decisions since November 2026, by subject |
| [`PRODUCT-BRAIN.md`](PRODUCT-BRAIN.md), `docs/rulings/`, [`doctrine.md`](doctrine.md) | Earlier rulings and the reasoning behind them |
| [`architecture-reference.md`](architecture-reference.md) | System design |
| [`feature-reference.md`](feature-reference.md), [`completed-features.md`](completed-features.md) | Feature detail and the shipped log |
| [`gotchas-reference.md`](gotchas-reference.md), [`lessons.md`](lessons.md) | Pitfalls and lessons |
| [`design-system.md`](design-system.md), `docs/design/grouping-primitives.md` | Visual language; how groupings and collections are built |
| [`strategy-instant-answers.md`](strategy-instant-answers.md), [`strategy-live-context.md`](strategy-live-context.md) | The search program; the live second screen |
| [`aggregation-weighting-methodology.md`](aggregation-weighting-methodology.md) | How the hand-set weights get replaced, honestly |
