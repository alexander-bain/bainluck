# Built but switched off: the owner's guide (January 1, 2027)

Everything in the server, the website and the iPhone app that is finished but off, half finished, or dead weight.
Each item says what a person would get, where the switch is, and what to do next.

**How to answer:** reply with the item's number, such as "yes to 1, 8 and 21". Nothing was switched on or off to write this.
Each setting you say yes to also gets its line in `docs/live-settings.md`.

## If you read only this

- **More is on than we thought.** Game alerts, Lock Screen scores, the comparison shelf, tournament props and the 100
  hand-picked fun markets are all live already. See "Already on".
- **Five of our grouped cards stopped building at midnight Eastern on New Year's Eve**, most likely because their markets
  ended with the year. Refilling them (item 8) is the best work on this page.
- **Three things can go on today without a look:** links to the daily game that open the app (1), the clean-up of old
  search text (2), and the log of our second server (3).
- **Four more need a short look from you first** (4 to 7).
- **More than 6,000 lines of server code can go**, with their tests, plus 19 finished cards. The server still tries to
  build most of those cards every two minutes (21 to 33).

**Recommended first step: say "yes to 1, 8 and 21".** One merge, one repair and one clean-up. None of them needs your time.

## Already on, so no decision is needed

These were on the list as off, or their notes still say off. The server's log and the public site show they are on.

| What | What people get | Switch | Proof |
| --- | --- | --- | --- |
| Game alerts | A push when a followed game turns | `GAME_ALERTS_PUSH_ENABLED` | Alerts were sent and accepted on Dec 30 and 31 |
| Live scores on the Lock Screen | Scores start and update by themselves | `ACTIVITYKIT_START_PUSH_ENABLED`, `ACTIVITYKIT_RUNTIME_ENABLED` | Starts and updates were accepted on both days |
| Comparison shelf | The row of comparisons on Discover | `NEXT_PUBLIC_DISCOVER_COMPARISONS` | Built into the public site |
| Tournament props | The props section on tournament pages | `NEXT_PUBLIC_TOURNAMENT_PROPS` | Built into the public site. See item 20 |
| Fun markets in Discover | 100 hand-picked odd markets may appear whatever they traded | `DISCOVER_FUN_ADMISSION_ENABLED` | They are in the pool Discover picks from today |
| The scout for fun markets | A daily search for new odd markets, staged for you | `DISCOVER_FUN_SCOUT_ENABLED` | It ran on Dec 30 and 31. Its sets wait at `/grade/sets-v2` |
| Fuller charts | Charts gain points from the live stream, and a quiet market draws a flat line | `STREAM_HISTORY_POINTS`, `STREAM_HISTORY_KEEPALIVE` | Both run on both venues. `docs/live-settings.md` said off, and this pull request corrects it |
| Theme collections | The Oscars 2027, AI and other collection pages | `THEME_ASSEMBLY_ENABLED`, `COLLECTIONS_ENABLED` | The pages open |
| Cards marked "preview" | Nothing is waiting for you here. A card marked preview goes public by itself once it passes the automatic checks | `stage` in `backend/data/groupings/candidates/` | Four of the 13 are on the public feed now: Grammys, UFC and boxing, AI bankruptcies, and meteor strikes |
| A record of each number we publish | The proof behind our accuracy page | `PROBABILITY_PUBLICATION_RECORDING` | On, and needed. Its table grows at about twice its own limit, so item 19 asks for a shorter memory |

## 1. Ready to turn on now

### No look needed

| # | What a person gets | The switch | Can it go on now? |
| --- | --- | --- | --- |
| 1 | **A link to our daily game opens the iPhone app** instead of the website, and keeps the group code in it | `frontend/public/.well-known/apple-app-site-association`, in [#14838](https://github.com/alexander-bain/bainluck/pull/14838) | **Yes.** The pull request is written. It was held for version 1.1, which is out. Say "merge #14838" |
| 2 | **Old search text is deleted after 90 days** and only daily totals stay, so we keep less about people | `SEARCH_LOG_RETENTION_ENABLED=1` on the server | **Yes, one setting.** It has practised every day without deleting. Deleted text cannot come back ([#12031](https://github.com/alexander-bain/bainluck/issues/12031)) |
| 3 | Nothing directly. **We can see when a job on our second server stops**, which today we learn only when it misses its check-in | One log setting on the second server | **Yes, after a price check** ([#14183](https://github.com/alexander-bain/bainluck/issues/14183)). It would also settle the two unknowns at the end of this page |

### After a short look from you

| # | What a person gets | Your look | The switch | After your yes |
| --- | --- | --- | --- | --- |
| 4 | **"Moving now": the day's biggest moves** in a row on the Categories page | Open [Categories with `?moves=1`](https://bainluck.com/categories?moves=1) while signed in | `frontend/app/categories/page.tsx`, `frontend/lib/moves/ownerRipplesSwitch.ts` | One small pull request: show it to everyone, and add a job that keeps its answer ready ([#9878](https://github.com/alexander-bain/bainluck/issues/9878)) |
| 5 | **New kinds of cards in the game**, built from facts rather than from one market | Grade ten of the 94 drafts at `/grade/label` | `OWNER_RELEASED_DERIVED_IDS` in `backend/app/utils/guess_rodeo_bank.py`, and `RODEO_DERIVED_CU_LIVE_ENABLED` | One small pull request with the approved ids, then the setting ([#16813](https://github.com/alexander-bain/bainluck/issues/16813)) |
| 6 | **The week's NFL leaders across all games**, in the NFL collection | Say yes to one read-only look-up, then grade the 20 pairs it finds | The `week_prop_leaders` licence in `backend/data/grouping_licences.json` | A two-line pull request ([#15398](https://github.com/alexander-bain/bainluck/issues/15398)). **Do it this week or leave it until next season:** it needs a full slate of games |
| 7 | Nothing for readers. **You get a written summary on the Probability Radar** in place of the rule-made one | Read it for a week, then keep it or drop it | `RADAR_SCOUT_MODEL_ENABLED` | One setting. Each summary is a paid model call |

## 2. Worth finishing this week

In the order I would do them. Each has one missing piece. "Priority" is one of your three: Users, The evals story, or
World-class Content Understanding.

| # | What a person gets | The one missing piece | Priority |
| --- | --- | --- | --- |
| 8 | **Five grouped cards come back:** Celebrity Splits, Engagements and Weddings, Who Is Expecting, Who Gets Engaged, and the AI model leaderboard | **Their 2027 markets.** All five fell below the minimum number of open markets within two minutes of midnight Eastern. Find the 2027 versions at both venues and let them in. If a venue has not listed one yet, the card returns by itself when it does. The fix should also warn us a week before a card runs out | Content Understanding |
| 9 | **Notifications people ask for:** one good thing a day | **Your words "build 628".** The code was built and tested on Dec 24 on the branch `fable/fix-14691-old-pushes-only-when-asked`. It reuses two older push jobs that are off today ([#14691](https://github.com/alexander-bain/bainluck/issues/14691)) | Users |
| 10 | **A followed team's game starts on the Lock Screen by itself** | **The iPhone half.** The server half is already on ([#14196](https://github.com/alexander-bain/bainluck/issues/14196)) | Users |
| 11 | **Smaller collections inside a big one**, such as Oscar nominations inside Oscars 2027 | **A way for you to see them first.** The server would show them to you, but the collection page does not tell it who you are. One small pull request fixes that. After your look, set `EVENT_HUB_CHILD_DISCOVERY_ENABLED` ([#12288](https://github.com/alexander-bain/bainluck/issues/12288)) | Content Understanding |
| 12 | **Two plain sentences on a grouped card** that say why these markets belong together | **The sentences.** They must be written and checked ahead of time, never while the page loads. Then two switches: `DISCOVER_COLLECTION_EXPLANATIONS_ENABLED` and `NEXT_PUBLIC_DISCOVER_COLLECTION_EXPLANATIONS` ([#16555](https://github.com/alexander-bain/bainluck/issues/16555)) | Content Understanding |
| 13 | **Two cards about movement:** Biggest Movers (today, this week, this month) and Long Shot Movers | **One graded batch for both.** Biggest Movers waits for its `biggest_movers` licence. Long Shot Movers (#16965) is also not yet on the server's list of cards. Put real examples of both in one grading session | Content Understanding |
| 14 | **Event pages that build themselves**, in Discover and Search | **A passed exam for event pages** (the `series_hub` licence). Every night the server already stages up to six for you. After the exam, list the approved ones in `OWNER_RELEASED_EVENT_HUB_SLUGS` and set `AUTO_EVENT_HUBS_ENABLED` ([#12288](https://github.com/alexander-bain/bainluck/issues/12288)) | Content Understanding |
| 15 | **First, second and third side by side** for charts, shows and AI models | **A place to show it.** The card is built, but no page uses it, so `NEXT_PUBLIC_RANK_TABLE=1` alone changes nothing ([#16554](https://github.com/alexander-bain/bainluck/issues/16554)) | Content Understanding |
| 16 | **A nightly score for how well we match the venues**, on `/evals` | **One row on the page.** The score has been made every night since late November and only admin shows it | The evals story |
| 17 | **Accuracy that says what it covers:** how many markets were counted, and why the others were not | **One timed test run.** `COVERAGE_CENSUS_ENABLED` (`backend/app/tasks/precompute_calibration.py`) was turned off because it slowed an hourly job. That job is daily now, so it may fit | The evals story |
| 18 | **Projected final scores for hockey**, as other sports have | **The hockey rule.** `frontend/lib/projectedFinalPair.ts` still leaves hockey out ([#13007](https://github.com/alexander-bain/bainluck/issues/13007)) | Users |
| 19 | Nothing visible. **The record of published numbers stops outgrowing its limit** | **A rule for how long to keep old rows**, without touching the ones the accuracy page uses | The evals story |
| 20 | **Tournament props that never look live when the price is not** | **The fix for that known fault,** and then the switch can be deleted. It is already on for everyone (`frontend/lib/tournamentFlags.ts`) | Users |

**Good, but not this week:**

- **iPhone cards with a stand-in picture.** Needs your blind grades first. `KitCardStandInSwitch366B.swift`,
  [#13551](https://github.com/alexander-bain/bainluck/issues/13551).
- **A "pin this game" banner for people who arrive from a shared link.** Needs alerts that can reach a browser.
  `NEXT_PUBLIC_SHARED_LINK_PIN_ALERTS`.
- **A cheaper way to draw quiet stretches on charts.** Needs one attended day. Readers already get the flat line, so
  the gain is a smaller database. `STREAM_OBSERVED_SPANS`, then `SERVE_OBSERVED_SPANS`,
  [#11929](https://github.com/alexander-bain/bainluck/issues/11929). The table `stream_observed_spans` is empty of new rows until then.
- **Old price journeys for settled markets.** `VENUE_GAP_BACKFILL_ENABLED` fills `venue_history_points`, and **no page
  reads that table.** Kalshi deletes the originals after about three months, so give it a chart this month or delete it.
- **Kalshi's archive in the accuracy numbers.** `KALSHI_ARCHIVE_FORECAST_ENABLED` changes a public number, so it needs a
  before-and-after first.
- **Your taste in the daily game's picks.** `LIVE_TASTE_SCORING_ENABLED` learned from your grades. It needs one
  side-by-side: ten cards it would pick against the ten we picked.

## 3. Delete

Every row leaves what readers see as it is. Each is one small pull request, and its tests go with it.

| # | What goes | Why | Size |
| --- | --- | --- | --- |
| 21 | **19 finished cards**, listed below | Their dates have passed. The server still tries to build most of them every two minutes, and logs each failure as a defect, which hides real ones | 19 files |
| 22 | **The two card makers behind "by this date" and "for scale"** (`same_deadline_board.py`, `yardstick_pair.py`), their exam in `grouping_licences.py`, and their switches `BY_NOVEMBER_30_ENABLED`, `BY_DECEMBER_31_ENABLED` and `FOR_SCALE_*` | Every card they make is in row 21. The first one also failed its exam on Nov 8 | 2,538 lines |
| 23 | **The speed trial layer** (`speed_switches.py`, `admin_speed_switch.py`, `SPEED_SWITCH_*`) | The race ended Nov 2. Keep the winning settings. Drop the trial tool and the three trials that never won: `release_unattempted_debt`, `lock_retry_prompt` and `lock_retry_past_withdrawal` | 586 lines, and 14 test files use it |
| 24 | **The hourly clean-up of duplicate Polymarket groups** (`polymarket_container_twin_sweep.py`) | Its stop switch is on, so it wakes every hour and does nothing. Its issue is closed | 617 lines |
| 25 | **The practice run for live settling** (`ws_shadow.py` and the comparison that runs every six hours) | It has compared nothing, because the thing it compares was never turned on | 169 lines |
| 26 | **The live tennis score probe** (`live_tennis_probe.py`, every 15 minutes) | It was there to answer one issue, and that issue is closed | 582 lines |
| 27 | **The collection writer nobody calls** (`provider_event_collection_assembly.py`) | It is not connected to anything. Keep the one helper that pages use in `provider_event_collections.py` | 821 lines |
| 28 | **The old hourly accuracy script and its switch** (`run_calibration_hourly.py`, `CALIBRATION_BEAT_DISABLED`) | The job is daily and has its own schedule | 297 lines |
| 29 | **The import of an outside curator's picks** (`external_curator_ground_truth.py` and its storage file) | Never set up. It runs daily and skips. Discover has a slot for it that is always empty | 645 lines |
| 30 | **The Discover scoring trial** (`DISCOVER_BRIDGE2_SCORING` in `feed.py`) | The side-by-side it was waiting for never happened, and its issue is closed | One branch in `feed.py` |
| 31 | **The old prediction quiz**: `/daily`, `/challenge`, `/discover/stats`, `/discover/scorecard`, the quiz cards, and the iPhone screens (`CHALLENGE_SURFACES_ENABLED`, `predictionsExperienceEnabled`) | You hid it until it was good, and the daily game took its place. **Keep everyone's saved predictions** | Website pages and iPhone screens |
| 32 | **The sentence box on first run** (`FirstRunSentenceBox359A.swift`, [#13545](https://github.com/alexander-bain/bainluck/pull/13545)) | It understood 46 of 102 test sentences, and the bar was 87. Some answers pointed the wrong way | One iPhone screen and its server half |
| 33 | **About 40 "undo" switches for changes that stuck**, listed below | Each keeps an old path alive that we test and never use. Two website ones count too: `NEXT_PUBLIC_GAME_CARD_183A` and `NEXT_PUBLIC_ABOUT_189` | Do it in groups of five or six |

<details>
<summary><b>Row 21: the 19 finished cards</b></summary>

In `backend/data/containers/`: `by-november-30`, `by-december-31`, `snow-first-flakes-2026`, `for-scale-snow-in-dc`,
`for-scale-snow-in-buffalo`, `for-scale-us-recession-2026`, `who-announces-before-2027`, `mlb-2026-alwc-bos-nyy`,
`liga-profesional-relegation-2026`, `roundup-golden-globes-best-picture` (it compared nominations with wins, and the
nominations are out; the newer Golden Globes card stays).

In `backend/data/groupings/candidates/`, each starting with `machinery-`: `heisman-2026`, `nba-cup-final-2026`,
`cfp-first-round-2026`, `game-awards-2026`, `white-christmas`, `google-year-in-search-2026`, `2026-summed-up`,
`2026-box-office-showdown`, `tv-and-gaming-2026`.

Not on this list: cards that are empty only until their season or their next market, such as Golf This Week.
</details>

<details>
<summary><b>Row 33: the undo switches</b></summary>

- **Discover and its feed:** `FEED_RECYCLE_ENABLED`, `FEED_FINGERPRINT_REDIS_LKG_ENABLED`, `FEED_STALE_REFRESH_ENABLED`,
  `SPORTS_FUTURES_TIER_PASS_ENABLED`, `FUTURES_MOVERS_POOLED`, `FEED_SPORTS_METADATA_REUSE`,
  `DISCOVER_AWARDS_GRAVITY_GATE_ENABLED`, `DISCOVER_INTERACTION_SUPPRESSION`, `SPORTS_DAY_BOOT_PREWARM_ENABLED`.
- **Search and events:** `SEARCH_GIN_FLUSH_ENABLED`, `EVENTS_GIN_FLUSH_ENABLED`, `SEARCH_PARALLEL_STAGES_ENABLED`.
- **Collections:** `CONTAINER_HUB_WARMER_ENABLED`, `CONTAINERS_READ_CACHE_ENABLED`, `CONTAINER_NFL_AUTO_PUBLISH_ENABLED`.
- **Stored answers:** `TEAM_FUTURES_SHARED_CACHE_ENABLED`, `TEAM_LOOKUP_SHARED_CACHE_ENABLED`,
  `OPENING_VALIDITY_CACHE_ENABLED`, `FUTURES_CHART_CACHE_ENABLED`, `GOLF_TOURNAMENT_CACHE_*`, `FINISHED_EVENT_HISTORY_*`,
  and the on and shared pair for each of `CARD_PROJECTION_CACHE`, `EVENTS_LIST_CACHE`, `PREGAME_PROJECTION_CACHE`,
  `SNAPSHOT_FALLBACK_EMPTY_CACHE`, `UNIFIED_EXTERNAL_TWINS_CACHE`, `UNIFIED_ODDS_SNAPSHOT_CACHE`,
  `UNIFIED_ODDS_PARALLEL_CHUNKS` and `WITHHELD_TRADES_CACHE`.
- **Measuring and phones:** `TIMING_SPLIT_ENABLED`, `WEB_MEMORY_OBS_ENABLED`, `ACTIVITYKIT_FAST_SCORE_REFRESH_ENABLED`.
</details>

**Smaller trims, to ride along with a row above:** `FILING_ENABLED` in `grouping_sentinel.py` (a different job took over),
and two admin reports nothing schedules in `precompute_admin_health.py` (`_precompute_admin_event_source_coverage`,
`_precompute_admin_schedule_accuracy`).

## Leave these alone

- **Real safety stops:** `REISSUED_TWIN_SWEEP_DISABLED`, `ANCHOR_PLACEHOLDER_APPLY_DISABLED`, `AUTO_ROLLBACK_ENABLED`,
  and `NEXT_PUBLIC_META_SIGNAL`, which is on.
- **`BUSY_DB_DEFER_HEAVY_SCANS`** is on for the main server only. It must never become the default, because settled
  results on the second server would wait up to 14 hours.
- **Most licences that say "held"** (`subject_sequence`, `field_leaders`, `field_band`). They stop only cards that the
  machine proposes. The cards we made by hand in those kinds are live.
- **Two nightly jobs that find nothing yet:** the return forecast for the game, which has no players to forecast, and the
  nightly ranking replay, which has no batch to rank. Both cost almost nothing.

## How this was checked, and what is not known

- The list came from the code at `1f7fc3de`: 94 server switch names, every website switch, the iPhone app's built-in
  switches, all nine card licences, the two approval lists that are empty, and the tables and jobs behind them.
- Whether a switch is on came from read-only looks on December 30 to January 1: the main server's log, the public site's
  own scripts and the public feed. No setting was read or changed.
- **Not known:** whether `VENUE_GAP_BACKFILL_ENABLED` and `VENUE_POLL_TAIL_ENABLED` are on. They run on the second
  server, whose log we cannot read (item 3).
- **Taken from the code, with no sign of them in the log:** `LIVE_TASTE_SCORING_ENABLED`, `DISCOVER_BRIDGE2_SCORING`,
  `RADAR_SCOUT_MODEL_ENABLED`, `AUTO_EVENT_HUBS_ENABLED`, `RODEO_DERIVED_CU_LIVE_ENABLED`. Each is off unless someone set it.
- The full list of things that wait only on you is [#16470](https://github.com/alexander-bain/bainluck/issues/16470). This
  page does not replace it.
