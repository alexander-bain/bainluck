# Standing decisions, by subject

*A finder, not the record. The record is the decision log, issue #12538 (decisions 1 to 88: #12537). Brought up to date Wed Dec 16, 2026, through decision 837 and Call 397, plus 870: A (Fri Dec 18, 2026). If a line here disagrees with the log, the log is right and this line is the bug.*

**How to read a number.** "590: A" is the owner's choice A on decision 590. A number with no letter was ruled in his own words. "Call N" is the coordinator's call, which the owner can reverse with "undo N". Rulings from before November 2026 are in [`PRODUCT-BRAIN.md`](PRODUCT-BRAIN.md) and `docs/rulings/`; the eight standing rulings at the top of the product brain still hold.

**What this page leaves out.** Decisions that were about one release, one pull request or one day, and decisions later replaced. Search the log by number for those.

## What comes first

| # | What stands |
|---|---|
| 777: A | With 1.1 released: reliability is the floor under everything. Above it, in order: users; the evals story; world-class Content Understanding |
| 594: C | Market to strangers first and repair stability alongside. Marketing is not held for a clean day |
| Nov 4, his words | The app never goes more than two weeks without an update sent to Apple |
| 759: A, then 776: A | Content Understanding, containers, groupings and evals ran beside 1.1 by measurement only. Since Dec 12 the burst includes server work, as draft pull requests |
| 803: A, 804: A | Four-step evals ladder for every area where a model writes or judges: strong model → person grades → judge 8-in-10 agreement → cheaper model. Public `/evals` shows totals only, never a card, single grade or grader name |
| 802: A | Owner's own grades are the yardstick for Daily machine-written nights (replaces 793). Judge taste rules advise until it agrees on 8 of 10 unseen cards |
| 795 | A Search change ships when, on a sealed round, it puts more right results first than what readers are served, and no more wrong ones first |
| 799: A, 805: A | The retired small OpenAI model stops Jan 14, 2027; task groups move to its replacement on their own evidence by Thu Jan 7, 2027. The config switch is the owner's own line |
| 834: A | Content Understanding with a low-cost decision model starts as a narrow Search trial (five dimensions, two models × two runs on 200 markets); wide rollout waits on results; spending and key are the owner's own lines |
| 870: A | GitHub Issues are the work record (lead, priority, evidence, next step, completion test); the launch Project is the planning view; NOW (#11852) is the short active summary where active priorities appear. Three teams (Players: C, E, F; Discovery & Intelligence: B, Daily; Reliability & Data: Speed, Atlas) plus independent Checker; review gates and owner-only lines hold. Keep an enduring evaluation guide (`docs/EVALUATIONS.md`), measuring singles and combinations separately with verified entity links, tracking #14083 areas with dated evidence, and keeping unmeasured areas visible |

## What we say Bain Luck is

| # | What stands |
|---|---|
| 579 | The sentence, wherever a stranger first asks: "This is NOT a gambling product. We show you one clean number, thoughtfully blended from algorithms, prediction markets, and sportsbooks. Nothing to bet, nothing to buy." No example goes with it |
| 577: A | That sentence goes on the iPhone first run, on the sheet behind a number, and on About in the app and on the website |
| 527: B | The first screen's three lines are his own: "What the world thinks will happen, as one clear percentage." "Probability, NOT betting." "It's just fun to see blended probabilities from public algorithms, sportsbooks, and prediction markets." They are for the first screen only |
| Dec 3, his words | Sources are named in this order: algorithms, prediction markets, sportsbooks. We do not lead with gambling |
| 170: A | A number last read more than 30 minutes ago shows its age ("As of 1:29 PM"). We never say "stale" and never "checked" |
| Nov 24, his words | A probability shows decimals only where it is truly live, refreshed many times a second. Everywhere else, whole percentages |
| Dec 9, his words | "Container" is the word among ourselves and in code. "Collection" is the word a reader sees. Never "page", and nothing like "machinery" in an address |

## Accounts, privacy and what we count

| # | What stands |
|---|---|
| 590: A | Nobody needs an account to start. We ask at the moment there is something to lose: after the first follow, the first finished game or the tenth swipe |
| 748: A | The Rodeo and Showdown are open to someone who is not signed in |
| 612 | A person who tries to personalize Discover is invited to sign in |
| 546, 569: A | The server does not remember a signed-out player. Who comes back is counted by the device keeping the date of its first game |
| 608: A | Without a yes to analytics we keep anonymous counts of the funnel's steps: daily totals, no person, no device |
| 779 | Every tap in the games is counted for everyone in that anonymous counter, and a lane can read any count at any time without asking. Shares go on GitHub; whole numbers do not (#15588) |
| 417: C | The app asks about usage stats at the second open. The first session's events wait on the phone and are sent only on a yes |
| 761: B | After a yes, the outside analytics and crash service receives the account's id, and the app's privacy manifest says so |
| 404: B | "Never what you search for" stays true. A search sent for analytics is scrambled with a secret that never leaves the device |
| 740 | The privacy page is short and general. It names kinds of information, not features, and makes no promise about what is never done. It is finished |
| 760: A | The words a person types in a support report stay in the private record |
| 749: A | Deleting an account from inside the app also ends its Apple sign-in link |
| 744: A, 446: B, 785: B, 825: A | The day's public board shows players' typed names for everyone (785: B replaces 744: A there), with Report and Hide on every row; 825: A governs whose typed names appear |
| 806: A | Blocking a typed name on the day's board stays on the device only; nothing is stored on the server and there is no migration |
| 807: A | One report on a typed name on the day's board hides it for everyone at once and puts it on the owner's list to restore or leave down |
| 808: A, 809: B | Deleting an account hides its typed names on past boards and marks them non-restorable |
| 816: A | Paid helper labeling earnings figures live in owner-entered app settings only; none are in code, tests or GitHub (extends 774) |
| 818: A | The labeling inbox keeps one private record per labeling account (#15671) |
| 820: A | Lanes may open a report filed from the app |
| 830: A, Call 389 | Read-only "why isn't this a card?" check allowed once on `readonly_allowlist.json` (`247: A`) on `#15676` |
| 833: B | Labeling batch detail read (`/api/admin/ranking/label/batch/{batch_id}`) allowed once (`247: A`); every saved grade keeps the server's own copy of the served card (`#14083`) |
| 835: A | No change to the repository's GitHub Actions settings |
| 470: A | Finished games are kept; they are not deleted after 30 days |
| 247: A, 142-A | Read-only admin reads on the named list need no ask. A new address needs the owner's yes once. Anything that writes goes to him every time |
| 232: A | The server tells the app whether an account is an admin. No list of addresses lives in the app's source |
| 312: A | Comments, new issues and new pull requests are limited to collaborators. The repository stays public and readable |

## The games (Oddly Fun)

| # | What stands |
|---|---|
| 430: A, 605: B | The Daily is one game in three steps, easiest first: five Easy taps, five Medium picks from four, five Hard sliders. Fifteen cards, on the iPhone too |
| 570: A | Finishing the Easy step counts as "played today" for a streak. The clock is 30 seconds |
| 443: A | The server hands out each day's cards with that morning's numbers and keeps each finished game |
| 574: A | The server's machinery writes the games' new cards each night and learns from players' ratings. No lane writes cards by hand |
| 676: A | Hand-written days were a bridge until the nightly writer had made two clean days |
| 684: A | The card writers and their judge run on the strongest model available through the API at its highest effort, and also train rules a cheaper model can follow |
| Dec 3, his words | A player is never shown a card that is not new |
| Dec 2, his words | A roast never ends with "the world said ..." |
| 588: A | A roast is rated once, by the five faces a player taps to go on. The card keeps its thumbs |
| 606: A, 609: A | A first-time player sees "Chance you're back tomorrow", and it settles the next day. It belongs to the first run, not to every day |
| 836: A | A new iPhone player's first screen is the checklist, and "Play today's game" is its first row (replaces 607) |
| 613: A | The website's game shows card one first. Start works with no name |
| 757 | The reveal shows the miss beside the points, and a finished Daily says when new cards arrive |
| 728 | Under the curve the game asks "Back tomorrow?". A yes opens a short checklist: sign in, get the app, challenge a friend |
| 726: C | The invitation to a friend must be obvious and compelling on the result screen |
| 778: C | To bring a website player back, the app comes first. One tap after the game asks how they want to be told: app notification, email or not at all (#15585) |
| 741: A | The daily email is parked. What is built stays switched off, and it is finished only if enough players pick email |
| 471: A | One tap question after the result, a different one each day, always skippable |
| 639: A, 641: C, 657: C | The link preview and the picture a friend receives carry the day's subjects as half-sentences |
| 640: A | A player who tops the day's board is offered a crown on the app icon |
| 568: A | "Personalized" on day one means things to follow from the cards just played and the player's own numbers by topic. Discover's order does not change from game answers |
| 747: A, 762: A | Showdown by link and Showdown on SharePlay come after 1.1 and are not forgotten |
| 775: A | Four number searches are built now: close races, around a number, big leads, long shots (#15578) |
| 782 | Machine-written Rodeo and Showdown cards are not rated by hand first; they go in and players' thumbs judge them |
| 784: A, 821: A | The Daily result screen follows the drawn order (784: A); the bottom of the iPhone game page follows 821: A |
| 794: A | The nightly Daily writer runs on the heavy worker, which main-app releases do not restart |
| 800: A, 801: B | First head-to-head comparison is Rodeo card writing (current writer vs Astra, ~40 blind cards each, owner-set spending cap) |
| 810: B, 811: A, 826: A | Keep/fix/drop labeling sets include **Dull** (`810: B`, `811: A`) and **Great** (`826: A`); Great stays in Rodeo and is counted apart |
| 828: C, 829: parked | Movement cards rule (`828: C`); a decision model inside the product is parked (`829`) |
| Dec 15, his words / Call 397 | Review-score cards need context (compare two films, low-end compare, or sequel vs last film's score); Call 397 adds the context rule to the Rodeo and Daily writers (`#15676`) |
| Call 378, Call 379 | No-words cards are never served (`#15868`, `#14562`) |
| Call 301 | A scheduled Daily day must survive the loss of any one card |
| 832: A | Markets graded Great by the owner in "Fun or not" skip the Daily and Rodeo volume cut (`volume_rank`) and are queued for card write-ups (`#15847`) |
| 839: A (amended Dec 24, Dec 28) | Cards that compare two markets are allowed in the Daily (at most one per set, passing all G1–G8 comparability, deadline, tie-rule, and proof-standard checks, with owner Great grades in "Fun pairings" ranked first; in the Daily alone, a pair of two household claims from different worlds, two sports or two topics, needs no shared test or story and leads as card 1, with every other check kept) and the Rodeo; single-market head-to-head comparisons of two named contenders (>= 8 pts apart, never Yes vs No) are also allowed in the Daily; each side shows its own chance at the reveal (never a combined chance), and if deadline, tie rule, or definition differ, the card says so or is refused (`#15959`, `#15676`, `#16553`, [#12538](https://github.com/alexander-bain/bainluck/issues/12538#issuecomment-8055865847)) |
| Call 398 | Never refuse a grade or pair pick because a served-card snapshot could not be built or serialized; save the row with a missing/rebuilt marker (`#14083`) |

## Discover, groupings and collections

| # | What stands |
|---|---|
| 363: A | New card forms, new sets and new containers are graded blind before they go public |
| 575: A | A lane reads the owner's Keep and Kill on proposed groupings directly, from an address on the no-ask list. Groupings go live through the code, not through a setting |
| 405: A | A first-run pick gives its kind of card up to three of the first ten Discover seats for one week |
| 528: A, 531: A | For someone with no picks and no follows, the first three seats never hold the "Odd" kind of card |
| Dec 9, his words | A container is dynamically generated, visually diverse and inclusive of related content. Ten event cards in a row is not one |
| 752 | The game page stays as it is until something beats it: not a box score and not a rival to a score app, but the props and futures that put the win chance in context |
| 783: B | Ruling 048 stands for finished-game duplicates: two rows merge only when they share a provider id through the anchor channel (`#15604`) |
| 788: A | Search learns everyday wording ahead of time: Content Understanding writes per-market phrasings and other names, and Search matches against those |
| 812, 813, 814, 831: B | Discover labeling runs inside the unified labeling inbox (812); under 831: B / Call 391 it is grading-only for now and the Kill button is parked (`#15944`) |
| 819 | Rodeo and Showdown doors sit directly on the Start page (`#15868`) |
| 822: A, 824: A | Market card second-line rule (822: A, correcting 822: B) and small marks beside numbers (824: A, `#15861`) |
| Call 390, Call 395 | Searches and set spacing stay within the labeling finish line (Call 390, `#14562`); public Search row on `/evals` shows weighted practice totals and held-back counts only (Call 395, `#14083`) |
| Call 396 | Search rounds change what is found, not the order, until targets appear inside the first six (`#15675`) |
| Dec 3, his standing word | Decisions that concern only cricket, rugby or soccer are the coordinator's to make |

## First run, follows and notifications

| # | What stands |
|---|---|
| 364: A, 398: A | The app's first run is one screen with a five-row checklist, thinned to a title, a quote and the rows |
| 295: A | Follow takes one tap. A reader who follows or pins something opens on My Stuff; a reader with nothing opens on Discover |
| 525 | A followed team brings a Live Activity by itself. A notification comes only when asked for |
| 258 to 263, 271: A | Game alerts: a plain "starting now" where a Live Activity cannot start; "close late" means the final period with the chance between 35% and 65%, once a game |
| 532: A | The "Morning Digest" switch shows only to the owner's account until the digest is rebuilt |
| 530: A | Preferences keeps four interest levels, spelled out, with one sentence: "More or less of each on Discover. Nothing is hidden." |

## Apple and the store

| # | What stands |
|---|---|
| 87: A | Where Apple offers a standard piece we use it: Safari's Smart App Banner, not a bar of our own |
| 382: B | The clover drawing, as drawn, is the logo and the app icon |
| 423: A | A reader can choose among app icons in the app's Settings |
| Call 168 | A build is sent to Apple only on the owner's own line |

## How we work

| # | What stands |
|---|---|
| 42-A | Fable coordinates the lanes: assignment, restocking, goals and release follow-through. The owner keeps priority, taste and rulings |
| 119-A, 235: A, 827: B, 837: A | Under 837: A, layout, wording, hold-still, labeling fixes and iPhone/website view fixes merge on the installed review's approval at head plus green checks (Checker walks live). Coordinator ACCEPT stays for data, migrations and new stored fields; anything computing or showing a number, probability, score or eval; Daily/Rodeo writer rules; and review gates and workflow files |
| 838: A | An ACCEPT from the Reviewer window at a head counts as Fable's for merges that still need one under 837: A (`#15847`) |
| Lesson 578 | When a spec says "same as X", read the second route it will run against and quote its replies in the spec before handing it to a lane (`#15642`) |
| 120-A, 122-A, 445: A | Fable may open tests-only pull requests and pull requests that change only the game's pages. Fable never merges; a named lane does |
| 554: A | The owner's own line is needed only for what cannot be undone: a migration or anything new the server stores, a deletion, money, keys and settings, the App Store |
| 523: B | A workflow change needs his line when it loosens a check, changes how a release goes out, touches keys or permissions, or changes what can start a workflow |
| 522: A | Nobody cancels a test run |
| 241: A | A timing test that turns master red and passes on a re-run is moved where it reports but cannot block, with seven days to repair or delete it |
| 125: A | Each day's lessons go on #12549 and are landed in `docs/lessons.md` |
| 576: A | Where a lane's own approval step refuses a push of pictures, Fable looks at each one and pushes it to a pictures branch. Pictures only |
| 565: A | A named lane merges Builder B's accepted changes on Fable's line, and opens the pull request for a branch Builder B has pushed |
| 419: A, and since | A read of production's database is the owner's own line each time |
| 617 | No list of campaign names ahead of time. Each campaign is named when it is made, one at a time |
| 303: B, 392: A | Dates on the board are kept current, and the owner is told by theme what is being worked on and what is not |
| His words, Nov 26 to Dec 3 | Keep-or-revert calls, the batching and timing of accepted changes, and which lane takes which issue are the coordinator's. They are not questions for him |
