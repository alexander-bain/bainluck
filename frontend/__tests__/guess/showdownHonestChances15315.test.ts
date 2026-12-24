/**
 * #15315 Step 7 (Call 275): Honest Showdown chances via STARTING_WEIGHT = 18.
 *
 * Measures calibration of `placeChancesByCards` directly against simulated rounds
 * across three player-skill worlds (equal, mixed, one_far_better) using fixed RNG
 * seeds, and keeps Swift `ShowdownRules14919.startingWeight` aligned.
 */
import fs from "fs";
import path from "path";

import {
  SHOWDOWN_CARDS,
  STARTING_WEIGHT,
  drawPureLuckGuess,
  placeChancesByCards,
  winnersByCards,
  type Seat,
} from "@/lib/guess/showdown";

// On a loaded hosted machine these tests need longer than jest's own 5 seconds (#14722).
jest.setTimeout(30_000);

function makeRng(seed: number): () => number {
  let state = seed >>> 0;
  return () => {
    state = (Math.imul(state, 1664525) + 1013904223) >>> 0;
    return state / 4294967296;
  };
}

function sampleHumanMiss(rng: () => number, answer: number, sigma: number): number {
  const u1 = Math.max(1e-9, rng());
  const u2 = rng();
  const z = Math.sqrt(-2 * Math.log(u1)) * Math.cos(2 * Math.PI * u2);
  const guess = Math.max(0, Math.min(100, Math.round(answer + z * sigma)));
  return Math.abs(guess - answer);
}

function bucketCalibrationError(records: ReadonlyArray<{ pred: number; won: number }>): number {
  const sorted = [...records].sort((a, b) => a.pred - b.pred);
  const buckets = 4;
  const size = Math.ceil(sorted.length / buckets);
  let ece = 0;
  for (let b = 0; b < buckets; b += 1) {
    const slice = sorted.slice(b * size, (b + 1) * size);
    if (slice.length === 0) continue;
    const avgP = slice.reduce((acc, r) => acc + r.pred, 0) / slice.length;
    const avgW = slice.reduce((acc, r) => acc + r.won, 0) / slice.length;
    ece += (slice.length / sorted.length) * Math.abs(avgP - avgW);
  }
  return ece;
}

const ANSWERS = [18, 29, 37, 44, 52, 58, 63, 71, 77, 84, 22, 48, 66, 79];
const CHECK_CARDS = [1, 2, 3, 5] as const;

const WORLDS: ReadonlyArray<{ name: string; sigmas: readonly number[] }> = [
  { name: "equal", sigmas: [18, 18] },
  { name: "mixed", sigmas: [12, 18, 25] },
  { name: "one_far_better", sigmas: [8, 28] },
];

describe("#15315 Step 7 (Call 275): honest Showdown chances", () => {
  test("STARTING_WEIGHT is 18 and matches ShowdownRules14919.startingWeight in Swift", () => {
    expect(STARTING_WEIGHT).toBe(18);
    const swiftPath = path.resolve(
      __dirname,
      "..",
      "..",
      "..",
      "ios",
      "Bain Luck",
      "Bain Luck",
      "Utilities",
      "ShowdownRules14919.swift",
    );
    const swiftSource = fs.readFileSync(swiftPath, "utf8");
    expect(swiftSource).toMatch(/static\s+let\s+startingWeight\s*=\s*18\.0\b/);
  });

  test("placeChancesByCards stays well-calibrated early across equal, mixed, and one_far_better worlds", () => {
    const gamesPerWorld = 240;
    const simRounds = 300;
    const worldErrors: Record<string, Record<number, number>> = {};

    for (let wIdx = 0; wIdx < WORLDS.length; wIdx += 1) {
      const world = WORLDS[wIdx];
      const gameRng = makeRng(15315 + wIdx * 1000);
      const simRng = makeRng(74300 + wIdx * 1000);
      const byCard: Record<number, Array<{ pred: number; won: number }>> = {
        1: [],
        2: [],
        3: [],
        5: [],
      };

      for (let g = 0; g < gamesPerWorld; g += 1) {
        const roundAnswers = Array.from(
          { length: SHOWDOWN_CARDS },
          () => ANSWERS[Math.floor(gameRng() * ANSWERS.length)],
        );
        const seats: Seat[] = world.sigmas.map((sigma, idx) => ({
          name: `Player ${idx + 1}`,
          misses: roundAnswers.map((ans) => sampleHumanMiss(gameRng, ans, sigma)),
          isLuck: false,
        }));
        seats.push({
          name: "Pure Luck",
          misses: roundAnswers.map((ans) => Math.abs(drawPureLuckGuess(gameRng) - ans)),
          isLuck: true,
        });

        const winnerNames = new Set(winnersByCards(seats).map((w) => w.name));
        const share = 100 / Math.max(1, winnerNames.size);

        for (const k of CHECK_CARDS) {
          const prefix: Seat[] = seats.map((seat) => ({
            ...seat,
            misses: seat.misses.slice(0, k),
          }));
          const chances = placeChancesByCards(
            prefix,
            SHOWDOWN_CARDS - k,
            ANSWERS,
            simRng,
            simRounds,
          ).first;
          for (let s = 0; s < world.sigmas.length; s += 1) {
            byCard[k].push({
              pred: chances[s],
              won: winnerNames.has(seats[s].name) ? share : 0,
            });
          }
        }
      }

      worldErrors[world.name] = {
        1: bucketCalibrationError(byCard[1]),
        2: bucketCalibrationError(byCard[2]),
        3: bucketCalibrationError(byCard[3]),
        5: bucketCalibrationError(byCard[5]),
      };
    }

    const card1Avg =
      (worldErrors.equal[1] + worldErrors.mixed[1] + worldErrors.one_far_better[1]) / 3;
    const allAvg =
      WORLDS.reduce(
        (sum, w) =>
          sum +
          CHECK_CARDS.reduce((inner, k) => inner + worldErrors[w.name][k], 0) / CHECK_CARDS.length,
        0,
      ) / WORLDS.length;

    // Weight 3 measured: card1Avg = 12.22 (equal = 18.3), overall = 7.27.
    expect(worldErrors.equal[1]).toBeLessThan(8.5);
    expect(card1Avg).toBeLessThan(8.0);
    expect(allAvg).toBeLessThan(6.0);
  });
});
