# Standing decisions, by subject

*A finder, not the record. The record is the decision log, issue #12538 (decisions 1 to 88: #12537). Brought up to date Sat Dec 12, 2026, through decision 779. If a line here disagrees with the log, the log is right and this line is the bug.*

**How to read a number.** "590: A" is the owner's choice A on decision 590. A number with no letter was ruled in his own words. "Call N" is the coordinator's call, which the owner can reverse with "undo N". Rulings from before November 2026 are in [`PRODUCT-BRAIN.md`](PRODUCT-BRAIN.md) and `docs/rulings/`; the eight standing rulings at the top of the product brain still hold.

**What this page leaves out.** Decisions that were about one release, one pull request or one day, and decisions later replaced. Search the log by number for those.

## What comes first

| # | What stands |
|---|---|
| 777: A | With 1.1 released: reliability is the floor under everything. Above it, in order: users; the evals story; world-class Content Understanding |
| 594: C | Market to strangers first and repair stability alongside. Marketing is not held for a clean day |
| Nov 4, his words | The app never goes more than two weeks without an update sent to Apple |
| 759: A, then 776: A | Content Understanding, containers, groupings and evals ran beside 1.1 by measurement only. Since Dec 12 the burst includes server work, as draft pull requests |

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
| 744: A, 446: B | The day's public board lists every finished game under an assigned name. A typed name is shown only on a group's own board |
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
| 607: A | A cold open of the app lands on today's game |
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
| Call 301 | A scheduled Daily day must survive the loss of any one card |

## Discover, groupings and collections

| # | What stands |
|---|---|
| 363: A | New card forms, new sets and new containers are graded blind before they go public |
| 575: A | A lane reads the owner's Keep and Kill on proposed groupings directly, from an address on the no-ask list. Groupings go live through the code, not through a setting |
| 405: A | A first-run pick gives its kind of card up to three of the first ten Discover seats for one week |
| 528: A, 531: A | For someone with no picks and no follows, the first three seats never hold the "Odd" kind of card |
| Dec 9, his words | A container is dynamically generated, visually diverse and inclusive of related content. Ten event cards in a row is not one |
| 752 | The game page stays as it is until something beats it: not a box score and not a rival to a score app, but the props and futures that put the win chance in context |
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
| 119-A, 235: A | Fable reviews a change that is reader-visible, destructive or touches an eval or a gate. Tests, CI tooling, documents, switched-off work and undrawn server fields merge on green checks and the installed review |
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
