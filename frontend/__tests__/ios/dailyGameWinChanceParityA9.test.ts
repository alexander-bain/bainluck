import fs from "fs";
import path from "path";

import { coinEntry, emptyEntry, fullGuess, optionCount, isTap, totalPoints } from "@/lib/guess/engine";
import type { GamePack, PlayerEntry } from "@/lib/guess/types";
import { winChances } from "@/lib/guess/winChance";

interface WinChanceParityCase {
  name: string;
  useCoinTaps: boolean;
  upTo: number;
  guesses: (number | null)[];
  expectedPlayerPoints: number;
  expectedPureLuckPoints: number;
  expectedPlayerWinChance: number | null;
  expectedPureLuckWinChance: number | null;
  expectedLabel: string | null;
}

interface WinChanceParityFixture {
  source: string;
  scenarios: WinChanceParityCase[];
}

function formatChanceLabel(value: number): string {
  if (value >= 0.995) return "99%+ chance to win";
  if (value < 0.005) return "<1% chance to win";
  return `${Math.round(value * 100)}% chance to win`;
}

function computeScenarios(pack: GamePack): WinChanceParityCase[] {
  const total = pack.cards.length;
  // Mirror DailyGameWinChanceA9Tests.swift:81 — legacy parity fixture scenarios
  // hold `useCoinSliders` absent/false (`coinSliders` tested separately below).
  const packWithoutCoinSliders: GamePack = { ...pack, coinSliders: undefined };
  const packWithoutCoinTaps: GamePack = { ...packWithoutCoinSliders, coinTaps: undefined };

  const strongGuesses = pack.cards.map((c) => fullGuess(c));
  const weakGuesses = pack.cards.map((c) => {
    if (isTap(c)) return (fullGuess(c) + 1) % optionCount(c);
    if (c.kind === "chance") return c.answer >= 50 ? 0 : 100;
    return 0;
  });
  const mixedGuesses = pack.cards.map((c, idx) => {
    if (idx % 3 === 0) return strongGuesses[idx];
    if (c.kind === "chance") return Math.max(0, Math.min(100, c.answer + (idx % 2 === 0 ? 8 : -11)));
    return weakGuesses[idx];
  });

  const defs: Array<{ name: string; useCoinTaps: boolean; guesses: (number | null)[]; checkpoints: number[] }> = [
    { name: "strong", useCoinTaps: true, guesses: strongGuesses, checkpoints: [1, 5, 10, 14, 15] },
    { name: "weak", useCoinTaps: true, guesses: weakGuesses, checkpoints: [1, 5, 10, 14, 15] },
    { name: "mixed", useCoinTaps: true, guesses: mixedGuesses, checkpoints: [1, 3, 7, 12, 14, 15] },
    { name: "fallback_no_cointaps", useCoinTaps: false, guesses: mixedGuesses, checkpoints: [1, 5, 12, 14] },
  ];

  const out: WinChanceParityCase[] = [];
  for (const def of defs) {
    const activePack = def.useCoinTaps ? packWithoutCoinSliders : packWithoutCoinTaps;
    const coin = coinEntry(activePack);
    for (const upTo of def.checkpoints) {
      const player: PlayerEntry = {
        ...emptyEntry(activePack, "You", "here"),
        guesses: def.guesses,
      };
      const playerPts = totalPoints(activePack, player, upTo);
      const coinPts = totalPoints(activePack, coin, upTo);
      const chances = upTo > 0 && upTo < total ? winChances(activePack, [player, coin], upTo) : null;
      out.push({
        name: `${def.name}_after_${upTo}`,
        useCoinTaps: def.useCoinTaps,
        upTo,
        guesses: def.guesses,
        expectedPlayerPoints: playerPts,
        expectedPureLuckPoints: coinPts,
        expectedPlayerWinChance: chances ? chances[0] : null,
        expectedPureLuckWinChance: chances ? chances[1] : null,
        expectedLabel: chances ? formatChanceLabel(chances[0]) : null,
      });
    }
  }
  return out;
}

describe("Row A9 Daily Game win chance parity against ServerBuilt/guess_today.json", () => {
  const serverFixturePath = path.resolve(
    __dirname,
    "..",
    "..",
    "..",
    "ios",
    "Bain Luck",
    "BainLuckTests",
    "Fixtures",
    "ServerBuilt",
    "guess_today.json",
  );
  const parityFixturePath = path.resolve(
    __dirname,
    "..",
    "..",
    "..",
    "ios",
    "Bain Luck",
    "BainLuckTests",
    "Fixtures",
    "daily_game_win_chance_a9_fixture.json",
  );

  it("matches website winChances, coinEntry, and totalPoints across all scenarios", () => {
    const edition = JSON.parse(fs.readFileSync(serverFixturePath, "utf8")) as { pack: GamePack };
    const actual = computeScenarios(edition.pack);
    const committed = JSON.parse(fs.readFileSync(parityFixturePath, "utf8")) as WinChanceParityFixture;

    expect(committed.scenarios).toEqual(actual);
    expect(actual.some((s) => s.expectedLabel === "99%+ chance" || s.expectedLabel === "<1% chance" || s.expectedLabel?.includes("% chance"))).toBe(true);
    for (const row of actual) {
      if (row.expectedLabel !== null) {
        expect(row.expectedLabel).not.toBe("0% chance");
        expect(row.expectedLabel).not.toBe("100% chance");
      }
    }
  });

  it("scores Pure Luck from server-built coinSliders when present (matching DailyGameWinChanceA9Tests)", () => {
    const edition = JSON.parse(fs.readFileSync(serverFixturePath, "utf8")) as { pack: GamePack };
    if (!edition.pack.coinSliders || edition.pack.coinSliders.length === 0) return;

    const withSliders = coinEntry(edition.pack);
    const baseline = coinEntry({ ...edition.pack, coinSliders: undefined });
    edition.pack.cards.forEach((c, idx) => {
      const drawn = edition.pack.coinSliders?.[idx];
      if (!isTap(c) && typeof drawn === "number") {
        expect(withSliders.guesses[idx]).toBe(drawn);
      }
    });
    expect(totalPoints(edition.pack, withSliders)).not.toBe(
      totalPoints(edition.pack, baseline),
    );
  });
});
