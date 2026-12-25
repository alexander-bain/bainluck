import fs from "fs";
import path from "path";

import { COIN_NAME } from "@/lib/guess/engine";
import * as rodeo from "@/lib/guess/rodeo";
import {
  averageMiss,
  dealRound,
  luckPool,
  seatName,
  shownChance,
  standingsByAverage,
  unseenCount,
  winChances,
  winners,
  type Seat,
} from "@/lib/guess/showdown";

/** Deterministic 32-bit LCG in [0, 1) shared verbatim with `RodeoAndShowdownRules14919Tests.swift`. */
function makeRng(seed: number): () => number {
  let state = seed >>> 0;
  return () => {
    state = (Math.imul(state, 1664525) + 1013904223) >>> 0;
    return state / 4294967296;
  };
}

interface ParityFixture {
  missAndSafeCases: Array<{ answer: number; guess: number; expectedMiss: number; expectedSafe: boolean }>;
  oneDecimalCases: Array<{ input: number; expected: string }>;
  rodeoScenarios: Array<{
    name: string;
    plays: rodeo.RodeoPlay[];
    bankIds: string[];
    alsoSeenIds: string[];
    savedBest: number;
    rngSeed: number;
    expectedHandicap: number | null;
    expectedLuckHandicap: number | null;
    expectedYardstickLine: string | null;
    expectedByTopic: rodeo.TopicLine[];
    expectedLean: rodeo.LeanLine | null;
    expectedByRange: rodeo.RangeLine[];
    expectedInsightLines: string[];
    expectedCurrentRun: number;
    expectedResume: rodeo.RodeoResume;
  }>;
  seatNameCases: Array<{ typed: string; seat: number; expected: string }>;
  showdownStandingCases: Array<{
    name: string;
    seats: Seat[];
    expectedStandings: ReturnType<typeof standingsByAverage>;
    expectedWinners: string[];
  }>;
  showdownDealCases: Array<{
    name: string;
    bankIds: string[];
    seenIds: string[];
    rngSeed: number;
    expectedRound: number[];
    expectedUnseenCount: number;
  }>;
  showdownWinChanceCases: Array<{
    name: string;
    seats: Seat[];
    remaining: number;
    answers: number[];
    rngSeed: number;
    rounds: number;
    expectedPool: number[];
    expectedChances: number[];
    expectedShownRemainTrue: number[];
    expectedShownRemainFalse: number[];
  }>;
}

const picksAtRandom = (fixture: ParityFixture): boolean =>
  fixture.rodeoScenarios.some((s) => s.expectedYardstickLine?.includes("picking at random"));

/**
 * #15557: the app's half may reach master before the website's. While only the
 * stored file, which the app's tests read, has Pure Luck picking at random, the
 * lines that this changes come from that file, and every other line is still
 * compared. Once `rodeo.ts` picks at random too, the website's own lines are
 * used and the whole file is compared again.
 */
function untilTheWebsitePicksToo(website: ParityFixture, stored: ParityFixture): ParityFixture {
  if (picksAtRandom(website) || !picksAtRandom(stored)) return website;
  return {
    ...website,
    rodeoScenarios: website.rodeoScenarios.map((scenario, i) => ({
      ...scenario,
      expectedLuckHandicap: stored.rodeoScenarios[i]?.expectedLuckHandicap ?? null,
      expectedYardstickLine: stored.rodeoScenarios[i]?.expectedYardstickLine ?? null,
      expectedInsightLines: scenario.expectedInsightLines.map((line) =>
        line.replace("Screen and music", "Movies, TV and music"),
      ),
    })),
  };
}

export function buildRodeoAndShowdownParityFixture(): ParityFixture {
  const missAndSafeCases = [
    { answer: 50, guess: 50 },
    { answer: 64, guess: 44 },
    { answer: 64, guess: 43 },
    { answer: 18, guess: 38 },
    { answer: 18, guess: 39 },
  ].map(({ answer, guess }) => {
    const miss = rodeo.missOf({ answer, guess });
    return { answer, guess, expectedMiss: miss, expectedSafe: rodeo.isSafe(miss) };
  });

  const oneDecimalInputs = [0, 1, 7.5, 11.44, 11.45, 16.749, 24.05, 99.95];
  const oneDecimalCases = oneDecimalInputs.map((input) => ({ input, expected: rodeo.oneDecimal(input) }));

  const bankIds = Array.from({ length: 14 }, (_, i) => `ex-${i + 1}`);
  const scenarioDefs: Array<{
    name: string;
    plays: rodeo.RodeoPlay[];
    alsoSeenIds: string[];
    savedBest: number;
    rngSeed: number;
  }> = [
    { name: "empty", plays: [], alsoSeenIds: ["ex-1", "ex-2"], savedBest: 0, rngSeed: 101 },
    {
      name: "single_ahead",
      plays: [{ cardId: "ex-1", topic: "Sports", answer: 80, guess: 72 }],
      alsoSeenIds: [],
      savedBest: 0,
      rngSeed: 202,
    },
    {
      name: "single_level",
      plays: [{ cardId: "ex-1", topic: "World and money", answer: 65, guess: 35 }],
      alsoSeenIds: ["ex-3"],
      savedBest: 4,
      rngSeed: 303,
    },
    {
      name: "multi_topic_insights_high_and_ranges",
      plays: [
        { cardId: "ex-1", topic: "Sports", answer: 48, guess: 52 },
        { cardId: "ex-2", topic: "Sports", answer: 45, guess: 50 },
        { cardId: "ex-3", topic: "Sports", answer: 52, guess: 55 },
        { cardId: "ex-4", topic: "World and money", answer: 12, guess: 34 },
        { cardId: "ex-5", topic: "World and money", answer: 15, guess: 32 },
        { cardId: "ex-6", topic: "World and money", answer: 18, guess: 35 },
        { cardId: "ex-7", topic: "Space and tech", answer: 86, guess: 70 },
        { cardId: "ex-8", topic: "Space and tech", answer: 88, guess: 73 },
        { cardId: "ex-9", topic: "Space and tech", answer: 84, guess: 68 },
      ],
      alsoSeenIds: ["ex-10", "ex-11"],
      savedBest: 2,
      rngSeed: 404,
    },
    {
      name: "low_bias_and_tie_topic_order",
      plays: [
        { cardId: "ex-1", topic: "Sports", answer: 70, guess: 55 },
        { cardId: "ex-2", topic: "Screen and music", answer: 75, guess: 60 },
        { cardId: "ex-3", topic: "Space and tech", answer: 85, guess: 70 },
        { cardId: "ex-4", topic: "World and money", answer: 90, guess: 75 },
        { cardId: "ex-5", topic: "Sports", answer: 60, guess: 45 },
      ],
      alsoSeenIds: [],
      savedBest: 3,
      rngSeed: 505,
    },
    {
      name: "window_22_cards_trims_to_last_20",
      plays: Array.from({ length: 22 }, (_, i) => ({
        cardId: `ex-${(i % 14) + 1}`,
        topic: rodeo.RODEO_TOPICS[i % rodeo.RODEO_TOPICS.length],
        answer: i < 2 ? 10 : 50 + (i % 5) * 4,
        guess: i < 2 ? 45 : 46 + (i % 4) * 3,
      })),
      alsoSeenIds: [],
      savedBest: 15,
      rngSeed: 606,
    },
  ];

  const rodeoScenarios = scenarioDefs.map((def) => {
    const rng = makeRng(def.rngSeed);
    const seen = [...def.plays.map((p) => p.cardId), ...def.alsoSeenIds];
    const resume: rodeo.RodeoResume = {
      run: rodeo.currentRun(def.plays),
      best: Math.max(def.savedBest, rodeo.currentRun(def.plays)),
      order: rodeo.dealUnplayedFirst(bankIds, seen, rng),
    };
    return {
      name: def.name,
      plays: def.plays,
      bankIds,
      alsoSeenIds: def.alsoSeenIds,
      savedBest: def.savedBest,
      rngSeed: def.rngSeed,
      expectedHandicap: rodeo.handicap(def.plays),
      expectedLuckHandicap: rodeo.luckHandicap(def.plays),
      expectedYardstickLine: rodeo.yardstickLine(def.plays),
      expectedByTopic: rodeo.byTopic(def.plays),
      expectedLean: rodeo.leanOf(def.plays),
      expectedByRange: rodeo.byRange(def.plays),
      expectedInsightLines: rodeo.insightLines(def.plays),
      expectedCurrentRun: rodeo.currentRun(def.plays),
      expectedResume: resume,
    };
  });

  const seatNameCases = [
    { typed: "", seat: 0 },
    { typed: "   ", seat: 2 },
    { typed: "  Maya  ", seat: 0 },
    { typed: "  123456789012345 ", seat: 1 },
  ].map((c) => ({ ...c, expected: seatName(c.typed, c.seat) }));

  const showdownStandingDefs: Array<{ name: string; seats: Seat[] }> = [
    {
      name: "empty_misses_preserve_order",
      seats: [
        { name: "Maya", misses: [], isLuck: false },
        { name: "Devon", misses: [], isLuck: false },
        { name: COIN_NAME, misses: [], isLuck: true },
      ],
    },
    {
      name: "tie_preserves_seat_order",
      seats: [
        { name: "Maya", misses: [10, 14], isLuck: false },
        { name: "Devon", misses: [12, 12], isLuck: false },
        { name: COIN_NAME, misses: [20, 8], isLuck: true },
      ],
    },
  ];
  const showdownStandingCases = showdownStandingDefs.map((d) => ({
    name: d.name,
    seats: d.seats,
    expectedStandings: standingsByAverage(d.seats),
    expectedWinners: winners(d.seats),
  }));

  const showdownDealDefs = [
    { name: "fresh_bank", bankIds, seenIds: [], rngSeed: 707 },
    { name: "most_seen", bankIds, seenIds: bankIds.slice(0, 11), rngSeed: 808 },
  ];
  const showdownDealCases = showdownDealDefs.map((d) => ({
    name: d.name,
    bankIds: d.bankIds,
    seenIds: d.seenIds,
    rngSeed: d.rngSeed,
    expectedRound: dealRound(d.bankIds, d.seenIds, makeRng(d.rngSeed)),
    expectedUnseenCount: unseenCount(d.bankIds, d.seenIds),
  }));

  const showdownWinChanceDefs = [
    {
      name: "final_tie_zero_remaining",
      seats: showdownStandingDefs[1].seats,
      remaining: 0,
      answers: [20, 45, 72, 81],
      rngSeed: 901,
      rounds: 4000,
    },
    {
      name: "midgame_3_seats_with_empty_start",
      seats: [
        { name: "Maya", misses: [4, 6, 8], isLuck: false },
        { name: "Devon", misses: [], isLuck: false },
        { name: COIN_NAME, misses: [14, 18, 22], isLuck: true },
      ],
      remaining: 7,
      answers: [18, 35, 62, 74, 88],
      rngSeed: 902,
      rounds: 4000,
    },
    {
      name: "empty_pool_fallback_25",
      seats: [
        { name: "Maya", misses: [10, 12, 14, 16], isLuck: false },
        { name: COIN_NAME, misses: [20, 22, 24, 26], isLuck: true },
      ],
      remaining: 6,
      answers: [],
      rngSeed: 903,
      rounds: 2000,
    },
  ];
  const showdownWinChanceCases = showdownWinChanceDefs.map((d) => {
    const pool = luckPool(d.answers);
    const chances = winChances(d.seats, d.remaining, pool, makeRng(d.rngSeed), d.rounds);
    return {
      name: d.name,
      seats: d.seats,
      remaining: d.remaining,
      answers: d.answers,
      rngSeed: d.rngSeed,
      rounds: d.rounds,
      expectedPool: pool,
      expectedChances: chances,
      expectedShownRemainTrue: chances.map((p) => shownChance(p, true)),
      expectedShownRemainFalse: chances.map((p) => shownChance(p, false)),
    };
  });

  return {
    missAndSafeCases,
    oneDecimalCases,
    rodeoScenarios,
    seatNameCases,
    showdownStandingCases,
    showdownDealCases,
    showdownWinChanceCases,
  };
}

/**
 * #15557: Pure Luck's random pick and the printed topic name reach the app in
 * the app's own pull request. Until its stored file carries them, the lines
 * they change are set aside here, and `__tests__/guess/rodeoPureLuck15557.json`
 * holds the numbers and words both sides must print.
 */
function beforePureLuckPicks(fixture: ParityFixture): ParityFixture {
  return {
    ...fixture,
    rodeoScenarios: fixture.rodeoScenarios.map((scenario) => ({
      ...scenario,
      expectedLuckHandicap: null,
      expectedYardstickLine: null,
      expectedInsightLines: scenario.expectedInsightLines.map((line) =>
        line.replace("Movies, TV and music", "Screen and music"),
      ),
    })),
  };
}

describe("Rodeo & Showdown Swift/Web parity (#14919)", () => {
  const fixturePath = path.resolve(
    __dirname,
    "..",
    "..",
    "..",
    "ios",
    "Bain Luck",
    "BainLuckTests",
    "Fixtures",
    "rodeo_and_showdown_parity_14919_fixture.json",
  );

  it("matches Fixtures/rodeo_and_showdown_parity_14919_fixture.json", () => {
    const generated = untilTheWebsitePicksToo(
      buildRodeoAndShowdownParityFixture(),
      JSON.parse(fs.readFileSync(fixturePath, "utf8")) as ParityFixture,
    );
    if (process.env.UPDATE_RODEO_PARITY_FIXTURE === "1") {
      fs.writeFileSync(fixturePath, JSON.stringify(generated, null, 2) + "\n");
    }
    const stored = JSON.parse(fs.readFileSync(fixturePath, "utf8")) as ParityFixture;
    const appPicksAtRandom = stored.rodeoScenarios.some((scenario) =>
      scenario.expectedYardstickLine?.includes("picking at random"),
    );
    if (appPicksAtRandom) expect(stored).toEqual(generated);
    else expect(beforePureLuckPicks(stored)).toEqual(beforePureLuckPicks(generated));
    for (const sc of stored.showdownStandingCases) {
      for (let i = 0; i < sc.seats.length; i += 1) {
        const st = sc.expectedStandings.find((r) => r.seat === i)!;
        expect(st.average).toEqual(averageMiss(sc.seats[i].misses));
      }
    }
  });
});
