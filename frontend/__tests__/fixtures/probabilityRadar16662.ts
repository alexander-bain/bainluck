import type {
  ProbabilityRadar,
  RadarBar,
  RadarBiasBucket,
  RadarStep,
  RadarTasteTopic,
  RadarTopicAccuracy,
} from "@/lib/probabilityRadar";

/**
 * Made-up radars for the tests and pictures of #16662, in the shape the server
 * sends. Every name, market and number is invented.
 */

const accuracy = (key: string, label: string, percent: number, picks: number, enough = true): RadarTopicAccuracy => ({
  key,
  label,
  picks,
  percent,
  vs_luck: percent - 50,
  enough,
});

const bucket = (
  key: string,
  label: string,
  range: string,
  points: number,
  picks: number,
  enough = true,
): RadarBiasBucket => ({
  key,
  label,
  range,
  picks,
  points,
  lean: points >= 3 ? "high" : points <= -3 ? "low" : "close",
  enough,
});

const taste = (key: string, label: string, fun: number, cards: number, enough = true): RadarTasteTopic => ({
  key,
  label,
  cards,
  fun,
  percent: Math.round((100 * fun) / cards),
  enough,
});

/** The bars of a takeaway about how often somebody is right. */
const againstACoin = (percent: number): RadarBar[] => [
  { label: "You", percent, word: "right" },
  { label: "A coin flip", percent: 50, word: "right" },
];

const TWO_MORE_PAIRS: RadarStep = { kind: "grade", left: 2, button: "Grade 2 more pairs", href: "/grade" };
const TODAYS_DAILY: RadarStep = { kind: "daily", left: 1, button: "Play today's Daily", href: "/guess" };

/**
 * Edition 2, four of six pairs toward Edition 3. The issue's own example, and what a server
 * from before the lead, the strengths and the blind spots sends.
 */
export const EDITION_2: ProbabilityRadar = {
  edition: {
    number: 2,
    unlocked_at: "2031-03-04T18:00:00+00:00",
    takeaway: {
      title: "You're best at movies, TV and music.",
      bars: againstACoin(75),
      basis: "From 12 guesses on movies, TV and music.",
    },
    scout: {
      text: "You know your films better than a coin does. Long shots are another matter: you guess them 14 points too high.",
      written_by: "model",
    },
    accuracy: {
      overall: { picks: 44, percent: 61, vs_luck: 11, enough: true },
      topics: [
        accuracy("screen", "Movies, TV and music", 75, 12),
        accuracy("tech", "Space and tech", 67, 6),
        accuracy("sports", "Sports", 48, 23),
        accuracy("odd", "Odd stuff", 67, 3, false),
      ],
    },
    bias: [
      bucket("long_shots", "Long shots", "under 25%", 14, 9),
      bucket("underdogs", "Underdogs", "25% to 49%", 2, 11),
      bucket("likely", "Likely things", "50% to 74%", -4, 8),
      bucket("favorites", "Favorites", "75% and up", -12, 7),
    ],
    taste: {
      pairs: 12,
      cards: 24,
      percent: 50,
      topics: [taste("world", "World and money", 9, 11), taste("screen", "Movies, TV and music", 2, 4), taste("sports", "Sports", 1, 6), taste("tech", "Space and tech", 0, 3, false)],
    },
    delta_line: "Since Edition 1, you went from 39% to 48% right on sports.",
    counts: { game_rounds: 6, daily_rounds: 4, game_picks: 52, graded_pairs: 12 },
  },
  progress: {
    edition: 3,
    earned: false,
    percent: 67,
    steps: [TWO_MORE_PAIRS, TODAYS_DAILY],
    count: "2 pairs to go",
    line: "You get fresh numbers every 6 pairs.",
  },
  refresh: false,
  wheelhouse: [
    { market_id: 9101, title: "Who wins Best Picture at the Larkmoor Awards?", answer: "Paper Kingdom", percent: 41, topic_label: "Movies, TV and music", href: "/futures/9101" },
    { market_id: 9102, title: "Will Velta Cloud launch its moon lander this year?", answer: null, percent: 38, topic_label: "Space and tech", href: "/futures/9102" },
    { market_id: 9103, title: "Who wins the Larkmoor mayoral race?", answer: "Mara Quill", percent: 57, topic_label: "World and money", href: "/futures/9103" },
  ],
};

/** The same account once the server says the specific things: all of the additive parts. */
export const EDITION_RICH: ProbabilityRadar = {
  ...EDITION_2,
  edition: {
    ...EDITION_2.edition!,
    lead: {
      title: "You're strong on awards shows. You guess long shots too high.",
      bars: againstACoin(88),
      basis: "Right on 7 of 8. Long shots: 14 points too high on average, over 9 guesses.",
    },
    specific_edges: [
      { key: "area:awards", label: "Awards shows", line: "Right on 7 of 8", picks: 8 },
      { key: "shape:duel", label: "Head to head", line: "Right on 9 of 12", picks: 12 },
      { key: "band:favorites", label: "Favorites", line: "6 points off on average · 9 guesses", picks: 9 },
    ],
    blind_spots: [
      { key: "band:long_shots", label: "Long shots", line: "14 points too high on average · 9 guesses", picks: 9 },
      { key: "area:basketball", label: "Basketball", line: "Right on 3 of 11", picks: 11 },
    ],
  },
  wheelhouse: [
    { ...EDITION_2.wheelhouse[0], why: "Up 9 points in the last day. You got 7 of 8 right on awards shows." },
    { ...EDITION_2.wheelhouse[1], percent: 12, why: "You guess long shots 14 points too high on average. This is one." },
    { ...EDITION_2.wheelhouse[2], why: "You called 9 of 11 cards on world affairs fun." },
  ],
};

/** A friend who has graded four pairs and played nothing: no edition yet. */
export const LOCKED_FRIEND: ProbabilityRadar = {
  edition: null,
  progress: {
    edition: 1,
    earned: false,
    percent: 67,
    steps: [TWO_MORE_PAIRS, TODAYS_DAILY],
    count: "2 pairs to go",
    line: "Grade 6 pairs to get it.",
  },
  refresh: false,
  wheelhouse: [],
};

/** A reader the grading page is not open to: only the game is offered. */
export const LOCKED_READER: ProbabilityRadar = {
  edition: null,
  progress: {
    edition: 1,
    earned: false,
    percent: 0,
    steps: [TODAYS_DAILY],
    count: "1 game to go",
    line: "Finish one game to get it.",
  },
  refresh: false,
  wheelhouse: [],
};

/** Edition 1 after one Daily: few picks, nothing proven, the plain report. */
export const EDITION_1_THIN: ProbabilityRadar = {
  edition: {
    number: 1,
    unlocked_at: "2031-03-04T18:00:00+00:00",
    takeaway: {
      title: "You're just getting started.",
      bars: againstACoin(75),
      basis: "From 4 guesses so far.",
    },
    scout: {
      text: "You're just getting started. You got 75% right so far, and a coin flip gets 50%.",
      written_by: "plain",
    },
    accuracy: {
      overall: { picks: 4, percent: 75, vs_luck: 25, enough: false },
      topics: [accuracy("sports", "Sports", 100, 2, false), accuracy("screen", "Movies, TV and music", 50, 2, false)],
    },
    bias: [bucket("likely", "Likely things", "50% to 74%", 6, 2, false)],
    taste: { pairs: 0, cards: 0, percent: null, topics: [] },
    delta_line: null,
    counts: { game_rounds: 1, daily_rounds: 1, game_picks: 5, graded_pairs: 0 },
  },
  progress: {
    edition: 2,
    earned: false,
    percent: 0,
    steps: [{ kind: "game", left: 10, button: "Play the Rodeo", href: "/guess/rodeo" }],
    count: "10 guesses to go",
    line: "You get fresh numbers every 10 guesses.",
  },
  refresh: false,
  wheelhouse: [],
};
