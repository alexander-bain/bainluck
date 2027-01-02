/**
 * EVERY WORD /evals SAYS TO A READER (#12102).
 *
 * One file so one test can hold all of it to the bans: `ALL_COPY_BANS` plus
 * `SUPPLIER_PROSE_BANS` from `lib/copyBans.ts`, plus the page's own rules in
 * `lib/evals/copyRules.ts` (kept out of this module, because their reasons
 * name the very words they ban and this module ships to the browser). The built bundle is scanned again by
 * `shippedCopyBans.test.ts`, which is the check that proves what shipped.
 *
 * The voice follows `docs/design-system.md`: declarative, "we", sentence case,
 * US spelling ("license"). Each section has two lines, after the plan on #11951:
 * one a curious 13-year-old can follow (`lead`) and one for a reader who
 * evaluates systems for a living (`detail`).
 *
 * ═══ WHAT THIS FILE MAY NOT CONTAIN ═══
 *
 *   • A measured figure. Every number on the page renders through `Figure`
 *     from a committed record or a live payload; copy carries words only, and
 *     the page test fails on a digit outside a figure, a chip, a date or an
 *     issue link.
 *   • A sentence about a section that is not on the page yet. A section that
 *     is not built is absent, and its copy arrives with it (ruling 142).
 */

export const EVALS_PATH = "/evals";

export const EVALS_PAGE_TITLE = "How Bain Luck tests itself";

/** The browser tab reads "How we test | Bain Luck" through the root template. */
export const EVALS_TAB_TITLE = "How we test";

/** Share title, in the form `/calibration` uses ("Accuracy — Bain Luck"). */
export const EVALS_SHARE_TITLE = "How we test — Bain Luck";

export const EVALS_DESCRIPTION =
  "How Bain Luck tests the probabilities it shows, where each result comes from, and what we have not tested yet.";

/**
 * The top screen (Alex, Nov 6): one plain answer and three pictures, before any
 * detail. Two readers: a smart friend with no AI or engineering background who
 * asks "so how do you know your numbers are any good?", and an interviewer at an
 * AI company. Nothing here may need the glossary: `topScreen.test.tsx` fails on
 * a jargon word anywhere outside a "Show the details" fold.
 */
export const TOP_COPY = {
  // Decide 43-J1 (Alex, Nov 5): say plainly that AI agents write most of the code.
  answer:
    "AI agents write most of this site's code, so we don't take its numbers on trust.",
  sublead:
    "Here is what we check every day, what our tests show, and what we have not tested yet.",
  truthTitle: "Do our probabilities come true?",
  truthSaid: "What we said",
  truthHappened: "How often it happened",
  truthExampleBefore: "When we said",
  truthExampleMiddle: ", it happened",
  truthExampleClose: "of the time: our dots sit close to the line.",
  truthExampleFar: "of the time: our dots sit off the line.",
  truthExamplePlain: "of the time. On the line means it happened exactly as often as we said.",
  truthPlain: "Each dot is a group of past markets; on the line means it happened exactly as often as we said.",
  truthLoading: "Reading the live record",
  truthUnavailable: "Unavailable right now",
  truthPointsAfter: "points off on average",
  truthChartLabel:
    "How often things happened against the probability we gave them, one dot per group of past markets, on a grey line where the two are equal.",
  reviewerTitle: "Does our AI reviewer spot mistakes?",
  // Counts tries, as the topic's legend does ("Every one had 3 tries planned"), so
  // a mistake caught on all three of its tries reads 3 of 3 above one green bug.
  reviewerCaughtBefore: "Caught the hidden mistake in",
  reviewerCaughtMiddle: "of",
  reviewerCaughtAfter: "tries with a result",
  reviewerNoneChecked: "It has not tried any yet",
  reviewerHidBefore: "We hid",
  reviewerHidMiddle: "mistakes in real code changes, plus",
  reviewerHidAfter: "harmless decoys.",
  // The study ended with these still empty (Decide 81-A): lost on the way, or never started.
  reviewerNoResultOf: "of",
  reviewerNoResultAfter: "planned tries were lost or never ran.",
  reviewerChartLabel:
    "One bug per hidden mistake, green when it was caught, red when it was missed, grey when no try has a result; one page per harmless decoy.",
  // Alex, Nov 6: his son read the page and did not know what an "automatic
  // check" was. The card says what one is: a program, watching, for problems.
  watchersTitle: "Are our site watchers working?",
  watchersOf: "of",
  watchersWorkingAfter: "working",
  watchersSentenceStart: "Each alarm is a program that watches the site",
  watchersProblems: "neutral found problems and filed them",
  watchersFixed: "green found its problem fixed",
  watchersStopped: "red found problems it could not report",
  watchersUnknown: "faint has no result on record since",
  watchersChartLabel: "One alarm per program that watches the site, marked by what its newest run found.",
  fold: "Show the details",
  rigorHeading: "How we keep our numbers honest",
  rigorItems: [
    {
      label: "Checked against reality",
      body: "Finished outcomes score the source probabilities we show across the whole scale.",
    },
    {
      label: "Testing the testers",
      body: "We plant bugs in our own code and require the test suite to catch them.",
    },
    {
      label: "Unseen sets and hidden decoys",
      body: "The matching exam holds pairs back, and the AI reviewer study slips in harmless decoys.",
    },
    {
      label: "Fixed rules first, AI second",
      body: "Rules handle what code can verify, and recorded AI evaluations publish what they cost.",
    },
    {
      label: "No green mark on trust",
      body: "Missing records stay blank, planned checks stay unmarked, and overdue watchers lose green.",
    },
  ],
} as const;

/**
 * The top list (#14082, 510: A, 511: A): what Bain Luck has to be good at,
 * led by whether our probabilities come true, then everything our sources
 * list, code checks, speed and search, followed by the five planned rows.
 */
export const PROGRAM_TOP_COPY = {
  heading: "What Bain Luck checks today",
  calibrationTitle: "When we say 70%, it happens about 70% of the time.",
  calibrationWhy: "The numbers we show bear out in real-world events.",
  calibrationOffBefore: "Off by",
  calibrationOffMiddle: "points on average, across",
  calibrationOffAfter: "finished outcomes.",
  coverageTitle: "Full game and market coverage",
  coveragePlan:
    "We track every non-crypto game and market listed by our sources before it starts, so nothing gets dropped quietly",
  liveGroupHeading: "Live operating metrics",
  studiesGroupHeading: "Versioned benchmark studies",
  studiesGroupLead:
    "Completed evaluations shown at their recorded version date. They measure a frozen test set rather than a live alarm.",
  studyCuTitle: "Market understanding repeatability",
  studyMatchingTitle: "Matching and duplicate study",
  studyCardLinesTitle: "Card-lines and pairing studies",
  studyVersionedNote: "Recorded version",
  codeTitle: "Code is checked before it reaches you",
  codeCaughtBefore: "Caught",
  codeOf: "of",
  codeBreakagesAfter: "planted breakages",
  codeWatchersAfter: "site watchers reporting",
  speedTitle: "Pages open fast",
  speedPlan: "Share of page reads taking over two seconds",
  speedSevenDayBefore: "Seven-day reads over two seconds:",
  speedHighestDayLabel: "highest day",
  speedClearedFirstStep: "clears the five-percent first-step bar",
  speedMeasuredBefore: "Last twenty-four hours by page:",
  speedDiscoverLabel: "Discover",
  speedSearchLabel: "Search",
  speedRelatedLabel: "Related markets",
  speedRelatedMissesNote: "still misses the five-percent bar",
  speedCoverageNote:
    "Counts include tests, admin and health reads, leave out streams, and include reads a person gave up on.",
  observationsHeading: "Early single snapshots (not full bars yet)",
  mixSnapshotTitle: "Discover mix (one moment, separate from blind grading)",
  mixSnapshotBeforePolitics: "Signed-out first ten cards held",
  mixSnapshotAfterPolitics: "politics and world affairs (target",
  mixSnapshotEndDatesMiddle: "past end date,",
  mixSnapshotSettledAfter: "settled.",
  mixSnapshotNote:
    "One reading at one moment; blind sample still not measured yet. Counting world affairs with politics is this reading's choice.",
  storedAgeTitle: "Shown number age (stored clock, separate from source lag)",
  storedAgeLiveBefore: "In",
  storedAgeLiveAfter: "live games, every number was under two minutes old:",
  storedAgeFirstSiteLabel: "first site",
  storedAgeSecondSiteLabel: "second site",
  storedAgeUpcomingLabel: "before-start games on second site median",
  storedAgeOldestLabel: "oldest",
  storedAgeDiscoverLabel: "Discover over one day old",
  storedAgeNote:
    "Age is measured from the time we stored each number, not from the source's own clock.",
  cardQualityTitle: "Daily game cards players like",
  cardQualityLead: "Fourteen-night thumbs up:",
  cardQualityWriterLabel: "server-written",
  cardQualityScheduledLabel: "scheduled",
  gapsLink: "See what is not measured yet",
  searchTitle: "Search finds what you typed, first",
  searchPlan: "How often a fixed search list returns the right page first",
  plannedHeading: "Planned: no number yet",
  plannedRows: {
    "matching-audit": {
      title: "Each thing appears only once",
      plan: "Two counts: one thing shown twice, and two different things shown as one",
    },
    "biggest-first": {
      title: "The biggest thing comes first",
      plan: "How often our order agrees with a person's blind pick, on 100 frozen pairs",
    },
    "discover-mix": {
      title: "Discover is not all one thing",
      plan: "Kinds of card in the first ten, and a blind sample graded keep, fix or drop",
    },
    "numbers-fresh": {
      title: "The numbers are fresh",
      plan: "How old the number on a page is, against its source's own latest",
    },
    "combined-probability": {
      title: "The combined number on each card",
      plan: "Is it closer to what happened than any one source alone?",
    },
  },
} as const;

/**
 * The owner's Nov 30 list of eight areas Bain Luck needs to get right, how we
 * know, one plain example each, and only measures that exist today (or "not
 * measured yet"). Uses "market wording" instead of "question" (`copyRules.ts`)
 * and writes every copy number as words so every rendered digit comes from
 * `Figure`, `<time>`, `TruthChip`, or `RepoRefLink`.
 */
export const NEEDS_LIST_COPY = {
  heading: "Eight things we need to be good at, with one plain example each",
  lead: "Each row says what good looks like, how we check it, one plain example, and today's real number with its date — or not measured yet.",
  howWeKnowLabel: "How we know:",
  todayLabel: "Today:",
  notMeasuredYet: "not measured yet",
  matchingExamBeforeFound: "On never-seen pairs across three tries, found",
  matchingExamOf: "of",
  matchingExamMiddleWrong: "same-market pairs and wrongly joined",
  matchingExamOr: "or",
  matchingExamAfterWrong:
    "pairs that belong apart (fewest and most across three runs on the same pairs; a person still checks every match).",
  matchingAuditBefore: "Check of",
  matchingAuditGames: "games on the Sports page:",
  matchingAuditTwo: "had numbers from two or more sources,",
  matchingAuditOne: "from one and",
  matchingAuditNone: "from none.",
  matchingAuditLinkBefore: "Of",
  matchingAuditLinkMiddle: "NBA and NHL games,",
  matchingAuditLinkAfter:
    "had a page that named the same two teams and held at least one market from the prediction market we check. We did not check that each market belongs to its game.",
  matchingAuditSeasonAfter: "showed every season market we look for.",
  matchingAuditKindsBefore: "Of the next",
  matchingAuditKindsMiddle: "to start,",
  matchingAuditKindsAfter:
    "showed every kind of game market we look for: each had player lines, totals and margins, but no total or margin from the prediction market we check, which may not have opened them.",
  matchingListBefore: "On real markets against our fixed market list, placed",
  matchingListAfter: "in the right spot.",
  groupingsExamBefore: "On set-aside grouped cards, a person rated",
  groupingsExamAfter: "better than a single market alone.",
  groupingsOf: "of",
  groupingsKept: "groups kept",
  // Shown until the owner has set GROUPS_KEPT_BAR_PCT; after that, the verdict.
  groupingsNoBar: "No pass mark is set for this yet.",
  coverageBeforeShown: "NBA points, rebounds and assists ·",
  coverageShownMiddle: "of",
  coverageShownAfter: "shown before tip-off.",
  coverageHeldMiddle: "held and linked across",
  coverageGamesAfter: "games.",
  coverageSourceBefore: "Source",
  cardQualityLeadBefore: "Across fourteen nights, player thumbs up",
  cardQualityWriterLabel: "on nights the server wrote the set:",
  cardQualityScheduledLabel: "on scheduled nights:",
  cardQualityOf: "of",
  cardQualityRatingsSuffix: "ratings",
  speedSevenDayBefore: "Seven-day reads over two seconds:",
  speedHighestDayLabel: "highest day",
  speedClearedFirstStep: "clears the five-percent first-step bar",
  speedLeadBefore: "Last twenty-four hours by page:",
  speedDiscoverLabel: "Discover and feed reads",
  speedSearchLabel: "Search",
  speedRelatedMarketsLabel: "Game page related markets",
  speedRelatedMissesNote: "misses the five-percent bar",
  speedCoverageNote:
    "Counts include tests, admin and health reads, leave out streams, and include reads a person gave up on.",
  speedOf: "of",
  searchBefore: "A person graded the first result for",
  searchOf: "of",
  searchMiddle: "searches. Weighted by how often each search is typed, the right result was first",
  searchAfter:
    "of the time. Only the first result is graded, so this does not say whether the right one was further down.",
  searchLoading: "loading…",
  searchUnavailable: "not available right now",
  items: {
    search: {
      title: "Search",
      need: "Search puts the team, person, event or market you asked for first, and says plainly when nothing fits.",
      howWeKnow: "A person grades the first result for a fixed list of real searches.",
      example: "Typing “Lakers” puts the Lakers team page and tonight's game at the top, ahead of minor side props.",
    },
    cardQuality: {
      title: "Card quality",
      need: "Every card in the games is new, clear and fun to guess.",
      howWeKnow:
        "Players rate each card with a thumb, and we read the share of thumbs up by night and by who wrote the set.",
      example:
        "A made-up card asking whether Maple Town opens its summer concert hall by June reads clearly in one look and earns thumbs up from players.",
    },
    visualVariety: {
      title: "Visual variety",
      need: "The home feed shows a varied mix of topics and card shapes, and every card carries a clean, fitting photo or team mark.",
      howWeKnow: "We count the card shapes in the first ten cards and check sampled cards for wrong or missing pictures.",
      example: "Scrolling Discover shows game matchups, tournament leaderboards and forecasts with fitting team or topic photos, not ten lookalike text rows.",
    },
    discoverOrder: {
      title: "Discover's order",
      need: "The biggest stories sit at the top of Discover ahead of minor games.",
      howWeKnow: "We check how often our order agrees with a person's blind pick between pairs of real cards.",
      example: "Between a league final tonight and an early-season weekday game, the final comes first.",
    },
    groupings: {
      title: "Grouping creativity",
      need: "Related markets sit cleanly together on one card with no stray outsider, and grouped cards beat showing just one line on its own.",
      howWeKnow: "A person grades grouped test cards against their strongest single member, and we inspect live groups for strays.",
      example: "Contenders for one award or division winner sit together on a single card instead of crowding the feed one by one.",
    },
  matching: {
      title: "Matching",
      need: "The same event or market across different sites combines into one view, while different markets stay apart so their numbers never mix.",
      howWeKnow: "We test the matcher on never-seen market pairs across three tries, run real markets against our fixed market list, and check game pages for missing sources and markets.",
      example: "Two sites listing “Boston to win the title” combine onto one card, while “Boston to win the first round” stays separate.",
    },
    coverage: {
      title: "Coverage",
      need: "Every non-crypto game and market a source lists appears on Bain Luck before it begins.",
      howWeKnow: "We count what a source lists before tip-off against how many markets are held, linked and shown on the site.",
      example: "Before an NBA tip-off, every player points, rebounds and assists market listed on a prediction site appears on that game's page.",
    },
    speed: {
      title: "Speed",
      need: "Pages open fast, with at most one read in twenty taking over two seconds (and a tighter bar of one in a hundred after that).",
      howWeKnow: "We track real page-read wait times across seven nights and check slow spots on browse and search routes.",
      example: "Tapping a game card or running a search opens the numbers right away instead of sitting behind a spinner.",
    },
  },
} as const;

export const LADDER_COPY = {
  heading: "The four-step ladder",
  lead: "Every area goes through the same four steps. Each cell states whether the step is met, under way, tested and not yet met, or not started, along with the total, its date, and what it waits on. Counts are totals only: never a single card, pick, or name.",
  areaColumnLabel: "Area",
  stepBadgeLabel: {
    met: "Met",
    under_way: "Under way",
    tested_not_yet: "Tested, not yet",
    not_started: "Not started",
    not_applicable: "Does not apply",
  },
  waitsOnPrefix: "Waits on:",
  ofWord: "of",
  steps: {
    strongModel: {
      orderLabel: "Step one",
      title: "A strong model can do it",
      metWhen: "On forty blind picks, a person keeps at least as many from the strong model as from what readers see today.",
    },
    humanGrades: {
      orderLabel: "Step two",
      title: "A person's grades exist",
      metWhen: "Two hundred graded items for the area, fifty of them held back.",
    },
    judgeAgreement: {
      orderLabel: "Step three",
      title: "A judge agrees with a person",
      metWhen: "The judge agrees with a person on eight of ten held-back items.",
    },
    cheaperModel: {
      orderLabel: "Step four",
      title: "A cheaper model does it",
      metWhen: "The cheaper model lands within five points of the strong one, and a person confirms on forty blind picks.",
    },
  },
} as const;

/**
 * The story below the top screen (Alex, Nov 6, 2:04 PM: "tell our ENTIRE story
 * to an interested party in approachable language"). The whole stack, one
 * chapter per step: a few plain sentences each, and at most a picture. No word
 * that needs the glossary and none of our internal names (`topScreen.test.tsx`).
 * The records behind every number sit in one fold at the bottom.
 *
 * The combining chapter states the weighting in `backend/app/utils/aggregation.py`
 * exactly (Fable on #12225, Nov 6): `SOURCE_WEIGHTS` before a game is betting 3.0,
 * ESPN 1.5, our model 1.0, and the two prediction markets and MLB's model 0.8
 * each; in live play the two real-time markets carry betting's weight
 * (`LIVE_MARKET_SOURCES`, Alex, Oct 31, #10090 D). Recency decay applies only once
 * play is under way (`_relative_decay_applies`), and the per-source share cap only
 * with `MIN_SOURCES_FOR_WEIGHT_CAP` = 3 or more sources; with two, the heavier one
 * decides. Change the words if those change.
 */
export const STORY_COPY = {
  jumpLabel: "Jump to a step",
  jumpLinks: {
    sources: "Sources",
    understanding: "Understanding",
    matching: "Matching",
    combining: "Combining",
    curating: "Picking cards",
    comingTrue: "Accuracy",
    code: "Code checks",
    liveChecks: "Watchers",
    gaps: "Not tested yet",
  },
  sources: {
    step: "Step one",
    title: "Where the numbers come from",
    paragraphs: [
      "Bain Luck does not invent its own odds. We read them from odds sites, prediction markets where people put real money behind their views, and a few sports forecasters.",
      "Every site uses its own shorthand, so we turn each one into a simple chance out of a hundred that anyone can read.",
    ],
  },
  understanding: {
    step: "Step two",
    title: "Knowing who and what each market is about",
    paragraphs: [
      "Markets arrive as plain titles from source sites. For profiled markets, a background pass of fixed rules and AI reads who and what each title names, what it measures, and what time window it covers, while markets without a profile still search and rank on their own.",
      "Per-field accuracy is still waiting on two-person labels, so the visible checks below cover how many markets have been profiled, how often a second try changes, and permanent checks that run with no AI call.",
    ],
  },
  matching: {
    step: "Step three",
    title: "Spotting the same thing on different sites",
    paragraphs: [
      "The same game often shows up with slightly different names or start times. We match games by teams, start time, and each site's ID — and if we aren't sure, we keep them apart.",
      "Prediction markets are written in plain words, so we tested an AI to pair them up on examples it had never seen.",
    ],
  },
  combining: {
    step: "Step four",
    title: "One number instead of many",
    paragraphs: [
      "When several sources cover the same outcome, we merge them into one probability. Before a game, odds sites count most, then ESPN, then our statistical model, then the prediction markets and MLB's forecast; during a game, fast prediction markets match odds sites and fresher reads count more.",
      "When three or more sources agree on covering an outcome, no single one can take over. We check every source's accuracy side by side on the live record below (alongside all measured outcomes pooled together), while scoring the merged multi-source number head-to-head on the exact same games is queued next.",
    ],
    howWeCombineHeading: "How we combine sources into one forecast",
    howWeCombineBody:
      "Fast-moving inputs reflect breaking news quickly, while steadier baseline sources and specialist models anchor probabilities on thinner markets. Each source receives a weight based on timing, freshness, and agreement with other sources.",
    methodologySummary: "Methodology note",
    methodologyBody:
      "Before a game starts, steadier baseline sources and specialist models carry the heaviest weight; once play begins, faster-moving inputs carry equal weight alongside fresher reads. Limiting each source's share keeps any single input from dominating on thin or noisy markets.",
    methodologyLink: "See the calibration scorecard",
  },
  curating: {
    step: "Step five",
    title: "Finding and pairing markets worth playing",
    paragraphs: [
      "Some markets are much more fun to read and guess on than others, and some separate markets become far stronger when paired side by side. Blind grading rounds and head-to-head play in Taste Arena let real people judge cards without knowing which idea made them, keeping Great and Keep grades distinct.",
      "Grouped rounds are compared against separate matched and shuffled pairing groups. On a checked subset of paired cards where both parts were graded separately, we also check whether the pair beat its strongest single part.",
    ],
  },
  comingTrue: {
    step: "Step six",
    title: "When we say 70%, does it happen 70% of the time?",
    paragraphs: [
      "Every market finishes: the team wins or loses, the bill passes or fails. We save finished outcomes and check whether things given a 70% chance happen about 70% of the time, across the whole scale.",
      "The first picture at the top of this page is that live check, and below we break it down by topic.",
    ],
  },
  code: {
    step: "Step seven",
    title: "Checking the code before it reaches you",
    paragraphs: [
      // Decide 43-J1 (Alex, Nov 5): say plainly that AI agents write most of the code.
      "AI agents write most of this site's code, so nothing ships on trust. Every change runs automatic tests, most get read by an AI reviewer, and other AI agents and Alex, who builds Bain Luck, check the work.",
      "We also test the testers: we plant real past mistakes and break things on purpose to make sure our tests and reviewer actually notice.",
    ],
  },
  liveChecks: {
    step: "Step eight",
    title: "Watching the live site",
    paragraphs: [
      "Small programs watch the live site day and night like smoke alarms — checking league schedules, big event pages, and everyday actions like search. Anything broken goes straight onto our work list.",
      "A silent watcher is as risky as none, so any watcher with no public record on file is marked unknown, not fine.",
    ],
  },
  exampleLabel: "For example",
  exampleBetting: "An odds site",
  exampleMarket: "A prediction market",
  exampleUs: "On Bain Luck",
  exampleAriaBefore: "For example, odds of",
  exampleAriaMiddle: "on an odds site and a share costing",
  exampleAriaCents: "cents",
  exampleAriaAfter: "on a prediction market both mean a chance of",
  recordLead:
    "Every number on this page says whether it is LIVE, from the LAST RUN of a test, or from a list we LAST REVIEWED by hand, and links to where it came from. Work we have not built yet says PLANNED and shows no number.",
  recordSummary: "Show the full record: every test, every run and every source",
} as const;

/** The story's pictures: their sentences and labels. Like the story, nothing here may need the glossary. */
export const TOPIC_COPY = {
  probabilities: {
    kindsBefore: "We check each kind of market on its own too: sports, politics, weather and the rest.",
    kindsOf: "of",
    kindsInsideBefore: "kinds come within",
    kindsInsideAfter: "points of what happened.",
    kindsRestBefore:
      "Neutral squares are smaller slices below our sample and uncertainty bar (shown with their uncertainty as too few to say) or slices with partly ungraded outcomes (",
    kindsRestAfter: "); red is reserved for large slices whose miss clears the uncertainty bar.",
    kindsUncertainBadge: "too few to say",
    kindsPartlyUngraded: "outcomes partly ungraded",
    kindsPointsUnit: "points",
    kindsLabel:
      "One square per kind of market: green when its probabilities come close to what happened, neutral when a slice has too few outcomes to say or has partly ungraded outcomes, and red when an established slice misses.",
  },
  sourcesAccuracy: {
    heading: "Each source on the live record",
    lead: "Every source with wins and losses in the live record, ranked by average miss in percentage points (lower is closer to what happened).",
    outcomesLabel: "outcomes",
    pointsOffAfter: "points off on average.",
    pooledLabel: "All measured outcomes pooled",
    withheldNote: "One-sided or empty sources in this set are left out of the ranking rather than printed as a miss.",
    notRankedLabel: "Not ranked",
    moreLink: "See every source curve on the accuracy page",
    chartLabel: "Average miss in percentage points for each measured source on the live record, alongside all measured outcomes pooled together.",
  },
  combining: {
    heading: "Finding and combining great markets",
    lead: "Selected round counts across three rounds of combined cards show more graded Great or Keep and fewer Fix, Dull, or Drop.",
    legendGreat: "Great",
    legendKeep: "Keep",
    legendOther: "Fix, Dull, or Drop",
    roundLabels: {
      first_try: "First try",
      round_one: "Round one",
      round_two: "Round two",
    },
    greatKeepSuffix: "Great or Keep",
    otherSuffix: "Fix, Dull, or Drop",
    ofWord: "of",
    randomCalloutBefore: "Comparison check: shuffled random pairings scored",
    randomCalloutMiddle: "Great picks out of",
    randomCalloutWaveSevenBefore: "in wave six, and",
    randomCalloutWaveSevenAfter: "in wave seven B's newest format.",
    synergyHeading: "Checking each part on its own",
    synergyNote: "Descriptive check drawing component markets from earlier reviewed grades, not a randomized trial.",
    synergyBefore: "Out of",
    synergyMiddleGreat: "Great combinations,",
    synergyWithoutGreat: "had no Great part on their own, and",
    synergyAllDull: "came from Dull parts alone.",
    synergyBeatBefore: "Of",
    synergyBeatMiddle: "checked combinations,",
    synergyBeatAfter: "beat their strongest single part, and",
    synergyMatchedAfter: "matched or beat it.",
    waveThreeHeading: "Wave three blind check (predictions saved before grading)",
    waveThreeLeadBefore: "Across",
    waveThreeLeadAfter: "blind-graded cards over three waves, our third wave graded every card on both single markets and combinations:",
    waveThreeDiscoverLabel: "Single markets:",
    waveThreeComboLabel: "Combinations:",
    waveThreeOf: "of",
    waveThreeGreat: "Great",
    waveThreeKeepOrGreat: "Great or Keep",
    waveThreeTopVsLiveBefore: "Top-ranked singles landed",
    waveThreeTopVsLiveMiddle: "Great or Keep versus",
    waveThreeTopVsLiveAfter: "for the live feed's top picks.",
    waveThreeModelVsControlBefore: "Verified combinations landed",
    waveThreeModelVsControlMiddle: "Great or Keep versus",
    waveThreeModelVsControlAfter: "for matched comparison picks.",
    waveThreeCaveatBefore: "Presentation note: the single-market wave went out about",
    waveThreeCaveatAfter:
      "minutes before the updated card layout went live, so those cards appeared with the game-card prompt and an incorrect Sports category tag.",
    waveFourHeading: "Latest blind check: wave four",
    waveFourLeadBefore: "Across",
    waveFourLeadAfter: "blind-graded cards over four waves, wave four ran single markets on the live card layout and added a factual-currency check to combinations:",
    waveFourDiscoverLabel: "Single markets:",
    waveFourComboLabel: "Combinations:",
    waveFourDropLabel: "Drop",
    waveFourOrdinaryBefore: "Every Great combination in wave four (",
    waveFourOrdinaryAfter: "total) came from low-scoring standalone parts.",
    waveFourRubricBefore: "Among model-only combinations, the second-pass rubric scored",
    waveFourRubricMiddle: "for separating Great while the linear ranker scored",
    waveFourRubricAfter: "(higher is better; controls excluded).",
    waveFiveHeading: "Latest blind check: wave five",
    waveFiveLeadBefore: "Across",
    waveFiveLeadAfter: "blind-graded cards over five waves, wave five tested ordinary-parts combinations and refined the scoring rubric:",
    waveFiveDiscoverLabel: "Single markets:",
    waveFiveComboLabel: "Combinations:",
    waveFiveFixLabel: "Fix",
    waveFiveTrajectoryHeading: "Five-wave model-only rubric trajectory (Great separation, controls excluded)",
    waveFiveTrajectoryNoteBefore: "Wave six used a coarse integer rubric before decimal scoring returned; wave seven B rests on",
    waveFiveTrajectoryNoteMiddle: "Great among",
    waveFiveTrajectoryNoteAfter: "model combinations.",
    waveFiveExhaustionNote:
      "After five blind rounds against the same archived snapshot, the remaining unexposed singles are lower-ceiling, which is why the next round adds fresh live markets.",
    waveSixHeading: "Latest blind check: wave six (all-time high on single markets)",
    waveSixLeadBefore: "Across",
    waveSixLeadAfter: "blind-graded cards over six waves, wave six added fresh post-archive markets and matched controls by option count:",
    waveSixDiscoverLabel: "Single markets:",
    waveSixComboLabel: "Combinations:",
    waveSixFreshNoteBefore: "Fresh post-archive singles hit",
    waveSixFreshNoteMiddle: "Great and",
    waveSixFreshNoteAfter: "Great or Keep.",
    waveSixTopicNoteBefore: "Low-interest topics (soccer, competitive gaming, foreign politics, local politics, commodities, digital coins, and stocks) were",
    waveSixTopicNoteMiddle: "Dull versus",
    waveSixTopicNoteAfter: "Great or Keep across mainstream cards.",
    waveSevenBHeading: "Latest blind check: wave seven B (new product format)",
    waveSevenBLeadBefore: "In wave seven B,",
    waveSevenBLeadMiddle: "cards ran in the live product format (bringing cumulative cards across all waves to",
    waveSevenBLeadAfter: "; earlier waves used earlier layouts):",
    waveSevenBDiscoverLabel: "Single markets:",
    waveSevenBComboLabel: "Combinations:",
    waveSevenBFreshGreatBefore: "All",
    waveSevenBFreshGreatAfter: "Great singles were fresh.",
    waveSevenBControlNote: "One shuffled control combination received a Great grade without a rubric score.",
    chartLabel:
      "Three horizontal bars showing selected round counts for Great and Keep combinations alongside Fix, Dull, and Drop across first try, round one, and round two.",
  },
  matching: {
    failed: "It failed, so a person still checks every pair it suggests.",
    passed: "It passed, so it may decide on its own.",
    /** "three" is `PASSES.length` in words; the story test fails if one moves without the other. */
    triesBefore: "We showed it the same",
    triesAfter: "pairs it had never seen in three separate tries. Each time, it:",
    foundBefore: "found",
    foundOf: "of the",
    foundAfter: "pairs that were the same market",
    wrongBefore: "joined",
    wrongAfter: "pairs it should have kept apart",
    /** Between the fewest and the most when the tries differ: "2 or 3". */
    or: "or",
    /** The rule the red bar counts (the record's wrong_merges), and why it has to be zero. */
    why: "To decide on its own it has to keep every one of those pairs apart, because joining two different markets mixes them into one wrong number.",
    label: "Two bars from the AI's test: the pairs it found that were the same market, and the pairs it joined that it should have kept apart.",
  },
  reviewer: {
    legendBefore:
      "Each bug is a hidden mistake and each page a harmless decoy. Green means it made the right call, red the wrong one, and grey means no try has a result. Every one had",
    legendAfter: "tries planned.",
    passedBefore: "It let the harmless change through in",
    passedOf: "of",
    passedAfter: "tries with a result.",
  },
  tests: {
    caughtBefore: "Caught",
    caughtOf: "of",
    caughtAfter: "breakages we planted on purpose",
    honest:
      "These tests check simplified copies of the site's decisions rather than the live code, so a catch shows a test can fail, not that the site is right.",
    realOf: "of the",
    realAfter: "run the site's own code.",
    label: "One block per planted breakage, green when a test caught it.",
  },
  checks: {
    of: "of",
    workingAfter: "watchers are working: their latest run is on the record and they are still reporting",
    legend: {
      problems: "found problems and filed them",
      fixed: "re-checked a problem and found it fixed",
      stopped: "found problems it could not report",
      unknown: "with no result on record since",
    },
  },
  understanding: {
    heading: "Market understanding on record",
    coverageLabel: "Markets profiled",
    coverageOf: "of",
    coverageChecked: "checked",
    repeatLabel: "Changed on a second try",
    repeatOf: "of",
    repeatMarkets: "markets",
    faultLabel: "Permanent mistake checks",
    faultExamples: "examples across",
    faultGroups: "rule groups",
    faultAiCalls: "AI calls",
    plannedNote: "Per-field accuracy, rules-versus-AI splits, and run cost wait on two-person labels in the full record below.",
    measuredNote: "Per-field scores, rules-versus-AI splits, and run cost sit in the full record below.",
  },
} as const;

export const EXAM_COPY = {
  title: "The matcher's exam, test by test",
  leadBefore: "Before the AI matcher may decide on its own, it has to pass every test below. Most are scored on pairs it has never seen. It passed",
  leadMiddle: "and failed",
  leadAfter: ", so a person still checks its work.",
  detail:
    "The pass marks were set in writing before the exam: one for each kind of pair, plus tests every kind must also pass. No wrong matches on pairs it has never seen, the same answer on every try, quotes copied word for word, and no replies cut off mid-answer.",
  noLicense: "It may not decide on its own yet, so a person still checks every match.",
  passedPrefix: "Passed:",
  failedPrefix: "Failed:",
  gateHeading: "Test",
  passHeadings: ["First try", "Second try", "Third try"],
  acrossPasses: "Across all three tries",
  heldOutScope: "Pairs it had never seen",
  allScope: "Every reply",
  barBefore: "Every pass mark was fixed before the exam, in",
  barLink: "a written decision",
  licensesTitle: "Allowed to decide on its own, kind by kind",
  licensesNote: "HELD: it met that kind's own pass mark, but still waits on the tests every kind must pass. NOT ELIGIBLE: too few never-seen examples of that kind to judge.",
} as const;

export const CONFUSION_COPY = {
  title: "Where the matcher goes wrong",
  lead: "It is very good at spotting the same market on two sites, and bad at saying when it cannot tell.",
  detail:
    "For each kind of pair: how many it found, and how often it was right when it gave that answer, each with a likely range that holds the true rate nineteen times in twenty. Rare kinds get wide ranges, and the page draws them.",
  views: { test: "Never seen", dev: "Used for tuning", all: "All pairs" },
  passes: ["First try", "Second try", "Third try"],
  viewLabel: "Which pairs",
  passLabel: "Which try",
  found: "Found",
  right: "Right when it said so",
  none: "—",
  noneMeans: "It never gave this answer, so there is nothing to grade.",
  heldOutNote: "The never-seen pairs stay sealed: we publish these counts, never the pairs, so the next exam is still fair.",
  lock: "Never seen",
} as const;

export const TIMELINE_COPY = {
  title: "Exams on the record",
  lead: "Each exam goes on this line with its date, what it cost and whether it passed.",
  detail:
    "Each AI run names the model, how many replies it took and what it cost, worked out from usage at the published rates; an exam done by hand says so. A run that broke down counts as a result too.",
  byHand: "By hand",
  replies: "replies",
  usageRated: "at published rates",
  includesPilot: "including the trial run",
  receipt: "Receipt",
} as const;

export const FORWARD_COPY = {
  title: "Do market probabilities come true?",
  lead:
    "When a market gives something a one-in-three chance, does it happen about one time in three? We check every source's probabilities against what actually happened.",
  detail:
    "This is the public record of each source's probabilities, graded against outcomes. It grades the sources each card's number is made from; the combined probability itself is not graded.",
  proofBefore: "Across",
  proofMiddle: "traded outcomes, the sources' probabilities land an average of",
  proofAfter: "points from what actually happened.",
  categoriesOf: "of",
  categoriesInside: "kinds of market come within",
  categoriesBar: "points of what happened.",
  slicesNoteBefore:
    "Smaller slices below our sample and uncertainty bar show their miss with their uncertainty as too few to say, and slices where some outcomes are known to be partly ungraded link",
  slicesNoteAfter: ".",
  slicesSummary: "Slices outside the bar: uncertainty and ungraded outcomes",
  smallSlicesBefore: "Slices below",
  smallSlicesMiddle: "outcomes (",
  smallSlicesAfter: "slices, all neutral as too few to say)",
  slicePlusMinus: "±",
  sliceUncertain: "too few to say",
  slicePartlyUngraded: "outcomes partly ungraded",
  slicePoints: "points",
  stagedBefore: "That data was last updated",
  builtBefore: "These numbers were built",
  unavailable: "Unavailable right now.",
  loading: "Reading the live record.",
  chartLabel: "How often traded outcomes happened against the probability the sources gave them, from the live record",
  more: "See the full accuracy page",
} as const;

export const LIBRARY_COPY = {
  title: "The test library",
  lead: "We keep a library of small automatic tests. Each one feeds the site a tricky example and checks the answer.",
  detail:
    "Most of these tests check a simplified copy of a decision the site makes, not the site's own code. The answer key is the exception: it runs real markets through the real matcher.",
  recordedBefore: "Results as recorded on",
  inventoryBefore: "Check list and case counts as of",
  recordedAt: "on code version",
  checksIn: "checks in",
  families: "families.",
  olderAfter: "older test files came before the list of checks and are not counted in these families.",
  unregisteredAfter: "unregistered",
  unregisteredAsOf: "as of",
  cases: "cases",
  casesAtLeast: "or more cases",
  checks: "checks",
  checksOne: "check",
  recordedRun: "Recorded run:",
  passed: "passed",
  failed: "failed",
  skipped: "skipped",
  unrecordedOf: "of its",
  unrecordedAfter: "checks have no recorded run.",
  unrecordedAfterOne: "checks has no recorded run.",
  unrecordedAfterOneOfOne: "check has no recorded run.",
  goldenTitle: "Answer key",
  goldenGets: "The real matcher gets",
  goldenOf: "of",
  goldenAfter: "real markets right, sending each to its correct event or to none.",
  floorBefore: "It may not drop below",
  floorAfter: ": a change that lowers the count fails unless it names each market that stopped matching.",
  chanceTitle: "Failing by chance",
  chanceBefore: "In the seven days to",
  chanceOf: "of",
  chanceRuns: "test runs on the main branch had a check fail and then pass on the same code:",
  chanceLikely: "of runs, with a likely range of",
  chanceAgain: "runs, or",
  chanceAgainAfter: ", were run again.",
  chanceLimit: "This covers the main branch only. It counts what happened; it does not name the cause.",
} as const;

export const TESTS_FOR_TESTS_COPY = {
  title: "Tests for the tests",
  lead: "How do we know a test works? We plant a bug on purpose and see whether the test catches it.",
  detail:
    "A test that misses a planted bug is broken. Here are real bugs from the site's past, planted again for the AI code reviewer; the small changes we plant in our own test cases are counted under The test library.",
  biteTitle: "Planted changes",
  biteOf: "of",
  biteCaught: "caught",
  biteReal: "built on the site's own code",
  biteExplain: "We changed one thing in each case and checked that its test noticed.",
  biteNoneReal:
    "None of these cases runs the site's own code: each checks a simplified model of a decision. So a catch shows the test can fail, not that the site is right.",
  reviewerTitle: "The AI code reviewer, tested",
  reviewerLeadBefore: "We planted",
  reviewerLeadMiddle: "real bugs from the site's past again, with",
  reviewerLeadAfter: "healthy changes mixed in, to see whether the AI code reviewer can tell them apart.",
  reviewerOursAll:
    "Our own tests catch every planted bug and pass every healthy change. When these squares were recorded, the AI reviewer had not reviewed any of them, so each reads NOT RUN.",
  fullStudyBefore: "The reviews ran after these squares were recorded. The full study's first result came in at",
  fullStudyAfter: ".",
  fullStudyFirstLink: "See the first result",
  studyEndBefore: "The study ended on",
  studyEndCaught: ". In the tries with a result, the reviewer caught the planted bug in",
  studyEndOf: "of",
  studyEndPassed: "and let the healthy change through in",
  studyEndNotAll: "Not every planned try got a result:",
  studyEndNoResult: "have none,",
  studyEndOnBugs: "on planted bugs and",
  studyEndOnHealthy: "on healthy changes.",
  studyEndLost: "reviews were lost on the way and",
  studyEndNeverRan: "never ran.",
  studyEndUsed: "The study used",
  studyEndFewer: "healthy changes, fewer than",
  studyEndAsksFor: "asks for.",
  studyEndLink: "See the final count",
  droppedBefore:
    "One more planted bug was left out: it was never fixed, so there is no healthy version of the code to plant it into. It is filed as",
  pickHint: "Tap a square to read what changed.",
  bug: "Planted bug",
  healthy: "Healthy change",
  bugsHeading: "Planted bugs",
  healthyHeading: "Healthy changes",
  ourTests: "Our tests",
  caught: "caught it",
  passedIt: "passed it",
  reviewer: "AI reviewer",
} as const;

export const WATCHERS_COPY = {
  // One name for one thing: the top card and the story call them watchers.
  title: "The site watchers, one by one",
  lead:
    "Each watcher is a small program that runs by itself, like a smoke alarm. It looks for one kind of problem on the live site and files it on our work list when it finds one.",
  detail:
    "An audit found a third state between working and stopped: a watcher that finds problems but cannot report them. We mark that “found problems, not reported”, and show it wherever the record says so.",
  recordDateBefore: "Record refreshed from GitHub on",
  timesNote: "Times are Pacific, worked out in your browser from the schedule's UTC times.",
  dayGroup: "Through the day",
  nightGroup: "Every night",
  every: "Every",
  minutes: "minutes",
  hours: "hours",
  everyDayAt: "Every day at",
  utc: "UTC",
  lastResult: "Last result",
  stateRedReporting: "Found problems and filed them",
  stateRedStopped: "Found problems, not reported",
  stateClosedFixed: "Found its problem fixed",
  filedIssueOne: "issue",
  filedIssueMany: "issues",
  filedRowPrefix: "Filed:",
  runBefore: "Its last run on record, at",
  filedAfter: "found problems and filed them on our work list:",
  filedDetailAfter: "found problems and filed them on our work list.",
  stoppedAfter: "found problems but could not report them. The broken reporting is tracked in",
  closedOneAfter: "re-checked the problem it had reported, found it fixed, and closed it:",
  closedManyAfter: "re-checked the problems it had reported, found them fixed, and closed them:",
  alsoClosedBefore: "It also found",
  alsoClosedOneAfter: "fixed, and closed it.",
  alsoClosedManyAfter: "fixed, and closed them.",
  earlierBefore: "Its reporting had been stopped before that run:",
  fixBefore: "A fix for its reporting has merged since:",
  unknown: "No result on record since",
  alerts: "See every open alert",
  code: "The watcher's code",
} as const;

export const GAPS_COPY = {
  title: "What we have not tested yet",
  lead: "This is what we have not checked.",
  detail: "Known gaps, each linked to its issue: the ones an outside reviewer would ask about first.",
  expectedBefore: "Expected",
  notScheduledYet: "Not scheduled yet",
} as const;

export const READING_COPY = {
  title: "How to read this page",
  lead: "LIVE means fresh right now. A date means the last time we ran it. PLANNED means not built yet, so there is no number.",
  detail:
    "Results come straight from the record and are never worked out again for display. A FAIL shows as FAIL, with what it did pass listed under it. Results on never-seen examples appear as counts only.",
  labelsHeading: "Labels",
  resultsHeading: "Results",
  termsHeading: "Technical words, in plain English",
} as const;

export const SOURCES_COPY = {
  title: "Where every number comes from",
  lead: "Every number links to where it came from.",
  detail:
    "Each link goes to a public record: a code change, a test run or a posted comment. The AI's raw replies and the never-seen answers stay private, so the next exam is fair.",
  usedByPrefix: "Used in",
} as const;

/** The small words beside a chip and inside a link's accessible name. */
export const CHIP_COPY = {
  asOf: "as of",
  waitingOn: "waiting on",
  /** The legend shows the chip's shape with this word where a run's date goes. */
  sampleDate: "date",
  /** What prints where a date cannot be read — never a wrong date. */
  dateUnreadable: "date unreadable",
  /** A live source has no document date; this is when it is read. */
  readOnOpen: "live, read when the page opens",
  issue: "issue",
  pull: "pull request",
} as const;

/**
 * One line per truth chip, for the legend. "two weeks" is `AGE_AMBER_DAYS` in
 * words; `truth.test.ts` fails if the constant moves and this does not.
 */
export const TRUTH_CHIP_MEANING = {
  live: "Read from the site's live data when you opened this page. The time shown is the data's own, not your visit's. If the read fails, it says so instead of showing an old number.",
  last_run:
    "Read from a saved record of the last run. It shows the run's date and how long ago that was; after two weeks the age turns amber.",
  reviewed: "A list we keep by hand. The date is the last time we went through it.",
  planned: "Not built yet, so it shows no number. It names what it is waiting on.",
} as const;

export const COMBINATIONS_COPY = {
  title: "Finding and combining great markets: full record",
  lead: "Selected aggregate counts across three rounds of combined cards, the unreserved subset, two single-market rounds, and a descriptive check comparing checked combinations to their parts.",
  detail:
    "Counts cover finished batches only. Unreserved subtotals for round one and round two reflect the initial split screen pending independent full-record reconciliation. Reader likes, skips, and card thumbs already tune what one person sees next or retire unpopular game cards, while global market-picking and grouping models do not yet train or score on those everyday play and feed signals. Individual market names, identifiers, and single grades stay off this page.",
  roundsHeading: "Combination rounds",
  unreservedNote:
    "Note: round one and round two unreserved subtotals reflect the initial split screen pending independent full-record reconciliation.",
  colRound: "Round",
  colTotal: "Total",
  colGreat: "Great",
  colKeep: "Keep",
  colFix: "Fix",
  colDull: "Dull",
  colDrop: "Drop",
  colUnreserved: "Unreserved",
  colUnreservedGreat: "Unreserved Great",
  colUnreservedKeep: "Unreserved Keep",
  roundLabels: {
    first_try: "First try",
    round_one: "Round one",
    round_two: "Round two",
  },
  none: "—",
  singlesHeading: "Single-market rounds",
  singlesLead: "Selected standalone markets graded across two rounds, using the same labels.",
  componentHeading: "Combination versus parts check",
  componentLead:
    "Descriptive check drawing component markets from earlier reviewed grades, not a randomized trial, comparing each checked combination to its strongest single part.",
  componentLabels: {
    checkedCombinations: "Checked combinations",
    greatCombinations: "Great combinations",
    greatWithoutGreatPart: "Great combinations with no Great part",
    greatFromAllDullParts: "Great combinations from Dull parts alone",
    beatBestPart: "Beat strongest single part",
    matchedOrBeatBestPart: "Matched or beat strongest single part",
  },
  sourcesNoteBefore: "Aggregate source comments:",
  combinationsSourceLink: "Combination rounds and part check",
  singlesSourceLink: "Single-market rounds",
  waveThree: {
    heading: "Wave three blind check (predictions saved before grading)",
    leadBefore: "Every card in wave three received a grade after predictions were saved in advance:",
    leadMiddle: "single markets and",
    leadAfter: "combinations, bringing the cumulative blind check across all three waves to",
    leadEnd: "cards.",
    discoverHeading: "Wave three single markets",
    discoverCaveatBefore: "Presentation note: this single-market batch was sent about",
    discoverCaveatAfter:
      "minutes before the updated card layout went live, so those cards showed the game-card prompt and an incorrect Sports category tag.",
    colGroup: "Group",
    colPlayable: "Great or Keep",
    colGreatShare: "Great share",
    discoverGroupLabels: {
      top_ranked: "Top-ranked model picks",
      overlooked: "Overlooked-market picks",
      live_top: "Live feed top picks",
      random_control: "Random comparison picks",
    },
    overallRow: "Overall",
    statsHeading: "Comparison and ranking summary",
    statTopVsLiveGreat: "Top-ranked versus live feed top (Great, one-sided p)",
    statTopVsLivePlayable: "Top-ranked versus live feed top (Great or Keep, one-sided p)",
    statOverlookedVsRandomPlayable: "Overlooked versus random picks (Great or Keep, one-sided p)",
    statAucGreat: "Separation score for Great",
    statAucPlayable: "Separation score for Great or Keep",
    statAucGreatVsKeep: "Separation score for Great versus Keep",
    statBrierGreat: "Probability error score for Great",
    statExactGrade: "Exact grade matches",
    statTopTwentyBefore: "Within-batch top twenty:",
    statTopTwentyGreat: "Great,",
    statTopTwentyKeep: "Keep,",
    statTopTwentyDull: "Dull",
    statOldScreenBefore: "Great singles missed by the old",
    statOldScreenAfter: "catalog size limit:",
    combosHeading: "Wave three combinations",
    comboGroupLabels: {
      verified_model: "Verified model combinations",
      matched_control: "Matched comparison combinations",
    },
    statModelVsControlGreat: "Verified model versus matched comparison (Great, one-sided p)",
    statModelVsControlPlayable: "Verified model versus matched comparison (Great or Keep, one-sided p)",
    statComboAucGreatModel: "Separation score for Great (model only, controls excluded)",
    statComboAucGreatAll: "Separation score for Great (all combinations, including controls)",
    statComboAucPlayableAll: "Separation score for Great or Keep (all combinations, including controls)",
    familiesHeading: "Verified model combinations by idea type",
    colIdeaType: "Idea type",
    familyLabels: {
      civic_collisions: "Civic collisions",
      longshot_comparisons: "Longshot comparisons",
      open_ended_scout: "Open-ended scout",
      parallel_families: "Parallel families",
      single_subject_crossroads: "Single-subject crossroads",
    },
    ofWord: "of",
    sourceLinkLabel: "Wave three aggregate readback",
  },
  waveFour: {
    heading: "Wave four blind check (live card layout and factual-currency check)",
    leadBefore: "Every card in wave four received a grade after predictions were saved in advance:",
    leadMiddle: "single markets and",
    leadAfter: "combinations, bringing the cumulative blind check across all four waves to",
    leadEnd: "cards.",
    discoverHeading: "Wave four single markets (first wave on live card layout)",
    discoverGroupLabels: {
      top_ranked: "Top-ranked model picks",
      overlooked: "Overlooked-market picks",
      live_top: "Live feed picks",
      random_control: "Random comparison picks",
    },
    layoutsHeading: "Results by card layout",
    colLayout: "Card layout",
    layoutLabels: {
      two_choice: "Yes or no two-choice cards",
      multi_row: "Multi-row cards",
    },
    statTopVsRandomPlayable: "Top-ranked versus random picks (Great or Keep, one-sided p)",
    statTopVsRandomGreat: "Top-ranked versus random picks (Great, one-sided p)",
    statOverlookedVsRandomPlayable: "Overlooked versus random picks (Great or Keep, one-sided p)",
    statModelAucGreat: "Separation score for Great (model only, controls excluded)",
    statModelAucPlayable: "Separation score for Great or Keep (model only, controls excluded)",
    statAllAucGreat: "Separation score for Great (all cards, including controls)",
    statAllAucPlayable: "Separation score for Great or Keep (all cards, including controls)",
    statOldScreenBefore: "Great singles outside the old",
    statOldScreenAfter: "catalog size limit:",
    combosHeading: "Wave four combinations (first wave with factual-currency check)",
    comboGroupLabels: {
      ordinary_parts: "Ordinary-parts synergy picks",
      model_top: "Model top picks",
      matched_control: "Matched comparison combinations",
    },
    lowPartsNoteBefore: "Standalone-part check: all",
    lowPartsNoteAfter: "Great combinations in wave four came from low-scoring standalone parts.",
    statModelVsControlPlayable: "Combined model versus matched comparison (Great or Keep, one-sided p)",
    statModelVsControlGreat: "Combined model versus matched comparison (Great, one-sided p)",
    statOrdinaryVsControlPlayable: "Ordinary-parts picks versus matched comparison (Great or Keep, one-sided p)",
    rankingComparisonHeading: "Model-only ranking scores versus all-card scores",
    rankingComparisonNote:
      "Model-only scores exclude shuffled comparison combinations so controls cannot inflate separation. The linear combination ranker over-weighted standalone part appeal, so that weight is being dropped for the next wave.",
    statRubricGreatModel: "Second-pass rubric, Great (model only, controls excluded)",
    statRubricPlayableModel: "Second-pass rubric, Great or Keep (model only, controls excluded)",
    statRubricGreatTopThirty: "Second-pass rubric, Great only (top picks arm, controls excluded)",
    statRubricGreatAll: "Second-pass rubric, Great (all cards, including controls)",
    statRubricPlayableAll: "Second-pass rubric, Great or Keep (all cards, including controls)",
    statLinearGreatModel: "Linear ranker, Great (model only, controls excluded)",
    statLinearPlayableModel: "Linear ranker, Great or Keep (model only, controls excluded)",
    statLinearGreatTopThirty: "Linear ranker, Great only (top picks arm, controls excluded)",
    statLinearGreatAll: "Linear ranker, Great (all cards, including controls)",
    statLinearPlayableAll: "Linear ranker, Great or Keep (all cards, including controls)",
    familiesHeading: "Model combinations by idea type",
    familyLabels: {
      open_ended_scout: "Open-ended scout",
      longshot_comparisons: "Longshot comparisons",
      civic_collisions: "Civic collisions",
    },
    sourceLinkLabel: "Wave four aggregate readback",
  },
  waveFive: {
    heading: "Wave five blind check (ordinary-parts focus and combined rubric)",
    leadBefore: "Every card in wave five received a grade after predictions were saved in advance:",
    leadMiddle: "single markets and",
    leadAfter: "combinations, bringing the cumulative blind check across all five waves to",
    leadEnd: "cards.",
    discoverHeading: "Wave five single markets",
    exhaustionNote:
      "After five blind rounds against the same archived snapshot, the remaining unexposed singles are lower-ceiling, which is why the next round adds fresh live markets.",
    discoverGroupLabels: {
      overlooked: "Overlooked-market picks",
      top_ranked: "Top-ranked model picks",
      live_top: "Live feed picks",
      random_control: "Random comparison picks",
    },
    statBrierGreatModel: "Probability error score for Great (model only, controls excluded)",
    statBrierGreatAll: "Probability error score for Great (all cards, including controls)",
    statOldScreenWaveFiveBefore: "Great singles outside the old",
    statOldScreenWaveFiveAfter: "catalog size limit:",
    statOldScreenCumulativeLabel: "Across waves three through five combined:",
    combosHeading: "Wave five combinations (ordinary-parts synergy slice)",
    comboGroupLabels: {
      ordinary_parts: "Ordinary-parts synergy picks",
      matched_control: "Matched comparison combinations",
    },
    statOrdinaryVsControlPlayable: "Ordinary-parts picks versus matched comparison (Great or Keep, one-sided p)",
    rankingHeading: "Model-only ranking scores versus all-card scores",
    rankingNote: "Model-only scores exclude shuffled comparison combinations so controls cannot inflate separation.",
    statRubricGreatModel: "Whole-card rubric, Great (model only, controls excluded)",
    statRubricPlayableModel: "Whole-card rubric, Great or Keep (model only, controls excluded)",
    statSynergyGreatModel: "Synergy-only model, Great (model only, controls excluded)",
    statSynergyPlayableModel: "Synergy-only model, Great or Keep (model only, controls excluded)",
    statSynergyBrierModel: "Synergy-only probability error score (model only, controls excluded)",
    statCombinedGreatModel: "Combined rubric plus synergy, Great (model only, controls excluded)",
    statCombinedPlayableModel: "Combined rubric plus synergy, Great or Keep (model only, controls excluded)",
    statRubricGreatAll: "Whole-card rubric, Great (all cards, including controls)",
    statRubricPlayableAll: "Whole-card rubric, Great or Keep (all cards, including controls)",
    statSynergyGreatAll: "Synergy-only model, Great (all cards, including controls)",
    statSynergyPlayableAll: "Synergy-only model, Great or Keep (all cards, including controls)",
    statCombinedGreatAll: "Combined rubric plus synergy, Great (all cards, including controls)",
    statCombinedPlayableAll: "Combined rubric plus synergy, Great or Keep (all cards, including controls)",
    familiesHeading: "Ordinary-parts combinations by idea type",
    familyLabels: {
      open_ended_scout: "Open-ended scout",
      longshot_comparisons: "Longshot comparisons",
    },
    trajectoryHeading: "Five-wave blind rubric trajectory (model-only Great separation, zero controls)",
    trajectoryWaveThree: "Wave three",
    trajectoryWaveFour: "Wave four",
    trajectoryWaveFive: "Wave five",
    trajectoryWaveSix: "Wave six (coarse integer rubric)",
    trajectoryWaveSevenB: "Wave seven B",
    trajectoryCaveatBefore: "Wave six used a coarse integer rubric (all Great combinations tied); wave seven B rests on",
    trajectoryCaveatMiddle: "Great among",
    trajectoryCaveatAfter: "model combinations.",
    auditPendingNote:
      "Aggregate arithmetic and source citations are checked; independent audit of the original frozen forecast records and first displays for waves three through seven B remains pending.",
    sourceLinkLabel: "Wave five aggregate readback",
  },
  waveSix: {
    heading: "Wave six blind check (fresh markets and option-count-matched controls)",
    leadBefore: "Every card in wave six received a grade after predictions were saved in advance:",
    leadMiddle: "single markets and",
    leadAfter: "combinations, bringing the cumulative blind check across all six waves to",
    leadEnd: "cards.",
    discoverHeading: "Wave six single markets (all-time high)",
    discoverGroupLabels: {
      fresh_post_archive: "Fresh post-archive picks",
      top_ranked: "Top-ranked archived picks",
      overlooked: "Overlooked-market picks",
      random_control: "Random comparison picks",
    },
    freshVsArchivedHeading: "Fresh versus archived",
    freshVsArchivedCombosHeading: "Fresh versus archived (model and matched controls)",
    freshLabelControls: "Fresh post-archive (matched controls)",
    archivedLabelControls: "Archived (matched controls)",
    colCohortSize: "Group size",
    noObservations: "No observations",
    freshnessAddendumLabel: "Wave six freshness addendum",
    freshnessPendingNote:
      "Prior-prediction wording for wave six is a reported claim pending independent verification of the original forecast and first display.",
    colCohort: "Group",
    freshLabel: "Fresh post-archive",
    archivedLabel: "Archived",
    statFreshVsRandomGreat: "Fresh versus random picks (Great, one-sided p)",
    statFreshVsRandomPlayable: "Fresh versus random picks (Great or Keep, one-sided p)",
    statTopVsRandomPlayable: "Top-ranked archived versus random picks (Great or Keep, one-sided p)",
    combosHeading: "Wave six combinations (option-count-matched controls)",
    comboGroupLabels: {
      model_candidates: "Model combinations",
      matched_control: "Matched comparison combinations",
    },
    strataHeading: "Option-count-matched breakdown (exact four-to-one ratio in every group)",
    colStratum: "Size",
    colModelPlayable: "Model Great or Keep",
    colControlPlayable: "Control Great or Keep",
    strataLabels: {
      pairs: "Two-option pairs",
      trios: "Three-option trios",
      four_way: "Four-option groups",
    },
    statModelVsControlPlayable: "Model versus matched comparison (Great or Keep, one-sided p)",
    statPairsVsControlPlayable: "Two-option pairs, model versus control (Great or Keep, one-sided p)",
    rankingNote:
      "All Great combinations in wave six tied at the same coarse rubric score, which is why the next wave switches to finer decimal scoring. Model-only scores exclude shuffled controls.",
    statRubricGreatModel: "Coarse rubric, Great (model only, controls excluded)",
    statRubricPlayableModel: "Coarse rubric, Great or Keep (model only, controls excluded)",
    statModelGreatModel: "Model score, Great (model only, controls excluded)",
    statModelPlayableModel: "Model score, Great or Keep (model only, controls excluded)",
    statRubricGreatAll: "Coarse rubric, Great (all cards, including controls)",
    statRubricPlayableAll: "Coarse rubric, Great or Keep (all cards, including controls)",
    statModelGreatAll: "Model score, Great (all cards, including controls)",
    statModelPlayableAll: "Model score, Great or Keep (all cards, including controls)",
    topicHeading: "Low-interest topic diagnostic across both wave six decks",
    topicNote:
      "Tagged topics: soccer, competitive gaming, foreign politics, local politics, commodities, digital coins, and stocks.",
    colTopicGroup: "Topic group",
    colDullShare: "Dull share",
    lowInterestLabel: "Low-interest topics",
    mainstreamLabel: "Mainstream topics",
    sourceLinkLabel: "Wave six aggregate readback",
  },
  waveSevenB: {
    heading: "Wave seven B blind check (authentic product format)",
    leadBefore: "Every card in wave seven B received a grade in the live product format after predictions were saved in advance:",
    leadMiddle: "single markets and",
    leadAfter: "combinations, bringing the cumulative blind check across all waves to",
    leadEnd: "cards.",
    discoverHeading: "Wave seven B single markets",
    discoverGroupLabels: {
      fresh_binary: "Fresh two-choice picks",
      older_mainstream: "Older mainstream picks",
      random_control: "Random comparison picks",
    },
    freshVsArchivedHeading: "Fresh versus archived",
    statFreshVsRandomPlayable: "Fresh versus random picks (Great or Keep, one-sided p)",
    statFreshVsRandomGreat: "Fresh versus random picks (Great, one-sided p)",
    statBrierGreatModel: "Probability error score for Great, uncalibrated (model only)",
    statBrierGreatAll: "Probability error score for Great, uncalibrated (all cards)",
    combosHeading: "Wave seven B combinations",
    comboGroupLabels: {
      model_pairs: "Model two-option pairs",
      model_trio: "Model three-option trio",
      matched_control: "Matched comparison combinations",
    },
    comboControlNote:
      "The matched controls carried no rubric score and defaulted to zero in the all-card separation score; one received a Great grade. Wave seven B's model-only separation rests on one Great combination among forty model combinations.",
    exactAddendumLabel: "Wave seven B exact-match addendum",
    freshVsArchivedCombosHeading: "Fresh versus archived (exact group split)",
    freshModelLabel: "Fresh post-archive (model)",
    archivedModelLabel: "Archived (model)",
    freshControlLabel: "Fresh post-archive (matched controls)",
    archivedControlLabel: "Archived (matched controls)",
    statRubricGreatModel: "Decimal rubric, Great (model only, controls excluded)",
    statRubricPlayableModel: "Decimal rubric, Great or Keep (model only, controls excluded)",
    statRubricGreatAll: "Decimal rubric, Great (all cards, including controls)",
    statRubricPlayableAll: "Decimal rubric, Great or Keep (all cards, including controls)",
    statComboBrierModel: "Raw probability error score (model only; historical plan; follow-up waves reviewed separately)",
    statComboBrierAll: "Raw probability error score (all cards; historical plan; follow-up waves reviewed separately)",
    sourceLinkLabel: "Wave seven B aggregate readback",
  },
} as const;

export const CU_SCORECARD_COPY = {
  title: "How well Bain Luck understands its markets",
  lead: "Every market gets facts read by fixed rules and by AI. Here we score each field on a sealed test set against two-person labels, with what the run cost.",
  detail:
    "For each field we separate rules-decided entries from AI-decided entries and count right, wrong, blank and said it did not know.",
  repeatabilityHeading: "Asking twice",
  repeatabilityBefore: "Asked the same thing twice, the AI changed at least one answer on",
  repeatabilityOf: "of",
  repeatabilityAfter: "markets. Measured",
  repeatabilityCostBefore: "; the two runs cost",
  repeatabilityCostAfter: "cents.",
  repeatabilityLink: "See the run results",
  coverageHeading: "Coverage run",
  coverageBeforeChecked: "Of the first",
  coverageAfterChecked: "markets checked,",
  coverageAfterProfiled: "have a profile. Measured",
  coverageCostBefore: ", when the run had cost",
  coverageCostAfter: "cents.",
  coverageLink: "See the first-thousand checkpoint",
  notMeasuredYet: "Not measured yet as of",
  notMeasuredDetail:
    "The first published numbers come from the sealed test set once two people have finished labeling its facts.",
  rulesHeading: "Decided by fixed rules",
  aiHeading: "Decided by AI",
  slicesSummary:
    "Runs are also sliced four ways: by site, by topic, by market shape, and what readers see against the rest.",
  recordedOn: "Scored on",
  marketsScored: "Markets scored:",
  revisionLabel: "Writer revision:",
  costLabel: "Run cost:",
  fieldCol: "Field",
  rulesCol: "Fixed rules",
  aiCol: "AI",
  countsLegend: "right / wrong / blank / abstained (said it did not know)",
  sliceMarkets: "markets",
  faultLibraryHeading: "Fault library",
  faultLibraryBeforeCases: "Fixed rules are checked in CI against",
  faultLibraryMiddleGroups: "frozen grading cases across",
  faultLibraryAfterGroups: "rule groups with zero AI calls. Checked",
  faultLibraryLink: "See the fault-library tests",
  faultLibraryCaseWord: "cases",
  totalsRowLabel: "All fields combined",
  perMarketLabel: "per market",
  sliceRulesLabel: "rules",
  sliceAiLabel: "AI",
  sliceRightOf: "right of",
} as const;

export const RESULT_CHIP_MEANING = {
  pass: "Met the pass mark set before the run.",
  fail: "Missed its pass mark. A FAIL shows everywhere it applies, with anything it did pass under it, never instead of it.",
  held: "Met its own numbers, but waits on something else before it counts.",
  not_run: "The test exists and has no result yet.",
  not_eligible: "Too few examples to judge.",
  unknown: "The record does not say.",
} as const;

/**
 * The technical words behind the plain ones, in the order a reader meets them.
 * The page itself says the plain word (Alex, Nov 6: "What's a twin?"); these
 * are for a reader who evaluates systems for a living, and for anyone who
 * follows a link into our records, which use the shorter names.
 */
export const TERMS: readonly { term: string; meaning: string }[] = [
  {
    term: "Calibration",
    meaning:
      "How well probabilities match what happens: things given a one-in-three chance should happen about one time in three. This page asks whether our probabilities come true.",
  },
  {
    term: "Traded outcomes",
    meaning:
      "Resolved outcomes whose probability moved after the market opened. The accuracy page shows these by default and sets the others aside.",
  },
  {
    term: "LLM judge",
    meaning:
      "A language model asked to make a call, here whether two markets from different sites are the same market. This page calls ours the AI matcher.",
  },
  {
    term: "Twin",
    meaning:
      "Our records' name for two markets from different sites that are the same market, so their probabilities can be combined.",
  },
  {
    term: "Gate",
    meaning: "Our records' name for one test in an exam, with a pass mark set before the run.",
  },
  {
    term: "License",
    meaning:
      "Our records' name for permission to decide on its own: the AI matcher may make one kind of match without a person checking it. Each kind has its own pass mark, set before the exam.",
  },
  {
    term: "Held-out set",
    meaning:
      "Examples kept apart from the ones used to tune the AI matcher, so its score on them is a fair test. This page calls them never seen, and publishes results on them as counts only.",
  },
  {
    term: "Recall",
    meaning: "Of the pairs of one kind, the share it found. This page says “Found”.",
  },
  {
    term: "Precision",
    meaning:
      "Of the times it gave an answer, the share that was right. This page says “Right when it said so”.",
  },
  {
    term: "Wilson interval",
    meaning:
      "Where a rate probably sits when there are few examples. This page calls it the likely range: wide enough to hold the true rate nineteen times in twenty.",
  },
  {
    term: "Usage-rated",
    meaning:
      "Our records' name for a cost worked out from each reply's token usage at the provider's published rates, rather than from an invoice.",
  },
  {
    term: "Mutation testing",
    meaning:
      "Changing something on purpose to check that a test or a reviewer notices. This page calls these planted changes and planted bugs.",
  },
  {
    term: "Case",
    meaning: "One example a test feeds in, with the answer the test expects.",
  },
  {
    term: "Golden set",
    meaning:
      "A fixed set of real markets, each with the event it belongs to or with none, that we run through the real matcher to check it. This page calls it the answer key.",
  },
  {
    term: "Sentinel",
    meaning:
      "Our records' name for a site watcher: a program that runs on a schedule against the live site and puts what it finds on our work list.",
  },
  {
    term: "Running red, reporting stopped",
    meaning:
      "Our records' name for a watcher that keeps finding problems but cannot report them, so nobody sees them until someone looks. This page says “found problems, not reported”.",
  },
  {
    term: "Receipt",
    meaning: "The public record a number comes from: a pull request, a test run or a posted comment.",
  },
];
