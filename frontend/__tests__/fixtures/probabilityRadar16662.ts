import type { ProbabilityRadar, RadarBiasBucket, RadarTasteTopic, RadarTopicAccuracy } from "@/lib/probabilityRadar";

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

const SCREEN = accuracy("screen", "Movies, TV and music", 75, 12);
const LONG_SHOTS = bucket("long_shots", "Long shots", "under 25%", 14, 9);
const WORLD = taste("world", "World and money", 9, 11);

/** Edition 2, four of six pairs toward Edition 3. The issue's own example. */
export const EDITION_2: ProbabilityRadar = {
  edition: {
    number: 2,
    unlocked_at: "2031-03-04T18:00:00+00:00",
    scout: {
      text: "You read Movies, TV and music better than a coin, at 75% over 12 calls. Long shots pull you 14 points above the world's number. World and money cards are your idea of fun.",
      written_by: "model",
    },
    accuracy: {
      overall: { picks: 44, percent: 61, vs_luck: 11, enough: true },
      topics: [
        SCREEN,
        accuracy("tech", "Space and tech", 67, 6),
        accuracy("sports", "Sports", 48, 23),
        accuracy("odd", "Odd stuff", 67, 3, false),
      ],
    },
    bias: [
      LONG_SHOTS,
      bucket("underdogs", "Underdogs", "25% to 49%", 2, 11),
      bucket("likely", "Likely things", "50% to 74%", -4, 8),
      bucket("favorites", "Favorites", "75% and up", -12, 7),
    ],
    taste: {
      pairs: 12,
      cards: 24,
      percent: 50,
      topics: [WORLD, taste("screen", "Movies, TV and music", 2, 4), taste("sports", "Sports", 1, 6), taste("tech", "Space and tech", 0, 3, false)],
    },
    headline: { sharpest: SCREEN, lean: LONG_SHOTS, favorite: WORLD },
    delta_line: "Since Edition 1: your Sports accuracy moved +9 points (39% to 48%).",
    counts: { game_rounds: 6, daily_rounds: 4, game_picks: 52, graded_pairs: 12 },
  },
  progress: {
    edition: 3,
    earned: false,
    percent: 67,
    steps: [
      { kind: "grade", left: 2, words: "grade 2 more pairs", href: "/grade" },
      { kind: "daily", left: 1, words: "finish today's Daily", href: "/guess" },
    ],
    line: "Edition 3 is 67% unlocked. Grade 2 more pairs or finish today's Daily to refresh your scout report.",
  },
  refresh: false,
  wheelhouse: [
    { market_id: 9101, title: "Who wins Best Picture at the Larkmoor Awards?", answer: "Paper Kingdom", percent: 41, topic_label: "Movies, TV and music", href: "/futures/9101" },
    { market_id: 9102, title: "Will Velta Cloud launch its moon lander this year?", answer: null, percent: 38, topic_label: "Space and tech", href: "/futures/9102" },
    { market_id: 9103, title: "Who wins the Larkmoor mayoral race?", answer: "Mara Quill", percent: 57, topic_label: "World and money", href: "/futures/9103" },
  ],
};

/** A friend who has graded four pairs and played nothing: no edition yet. */
export const LOCKED_FRIEND: ProbabilityRadar = {
  edition: null,
  progress: {
    edition: 1,
    earned: false,
    percent: 67,
    steps: [
      { kind: "grade", left: 2, words: "grade 2 more pairs", href: "/grade" },
      { kind: "daily", left: 1, words: "finish today's Daily", href: "/guess" },
    ],
    line: "Edition 1 is 67% unlocked. Grade 2 more pairs or finish today's Daily to unlock your scout report.",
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
    steps: [{ kind: "daily", left: 1, words: "finish today's Daily", href: "/guess" }],
    line: "Edition 1 is 0% unlocked. Finish today's Daily to unlock your scout report.",
  },
  refresh: false,
  wheelhouse: [],
};

/** Edition 1 after one Daily: few picks, nothing proven, the plain report. */
export const EDITION_1_THIN: ProbabilityRadar = {
  edition: {
    number: 1,
    unlocked_at: "2031-03-04T18:00:00+00:00",
    scout: {
      text: "So far you have called 75% of 4 picks right, where pure luck gets 50%. More picks will sharpen every number here.",
      written_by: "plain",
    },
    accuracy: {
      overall: { picks: 4, percent: 75, vs_luck: 25, enough: false },
      topics: [accuracy("sports", "Sports", 100, 2, false), accuracy("screen", "Movies, TV and music", 50, 2, false)],
    },
    bias: [bucket("likely", "Likely things", "50% to 74%", 6, 2, false)],
    taste: { pairs: 0, cards: 0, percent: null, topics: [] },
    headline: { sharpest: null, lean: null, favorite: null },
    delta_line: null,
    counts: { game_rounds: 1, daily_rounds: 1, game_picks: 5, graded_pairs: 0 },
  },
  progress: {
    edition: 2,
    earned: false,
    percent: 0,
    steps: [{ kind: "game", left: 10, words: "make 10 more game picks in the Rodeo or a Showdown", href: "/guess/rodeo" }],
    line: "Edition 2 is 0% unlocked. Make 10 more game picks in the Rodeo or a Showdown to refresh your scout report.",
  },
  refresh: false,
  wheelhouse: [],
};
