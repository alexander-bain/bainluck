import fs from "fs";
import path from "path";

import { coinEntry, coinGuess, stepScore, totalPoints } from "@/lib/guess/engine";
import type { GamePack, PackCard } from "@/lib/guess/types";

interface ParityExpected {
  answers: number[];
  points: number;
  step_points: number[];
}

interface ParityFixture15560 {
  issue: number;
  pack: {
    code: string;
    steps: Array<{ name: string; how?: string }>;
    cards: PackCard[];
    coinTaps?: (number | null)[];
    coinSliders?: (number | null)[];
  };
  expected: {
    with_draws: ParityExpected;
    missing_taps: ParityExpected;
    missing_sliders: ParityExpected;
    missing_both: ParityExpected;
  };
}

describe("#15560 — Pure Luck fallback parity against shared server fixture", () => {
  const fixturePath = path.resolve(
    __dirname,
    "..",
    "..",
    "..",
    "shared",
    "guess",
    "pure_luck_fallback_parity_15560.json",
  );
  const raw = JSON.parse(fs.readFileSync(fixturePath, "utf8")) as ParityFixture15560;

  const basePack: GamePack = {
    id: "",
    code: raw.pack.code,
    asOf: "",
    perRound: 5,
    steps: raw.pack.steps.map((s) => ({ name: s.name, how: s.how ?? "" })),
    topics: [],
    cards: raw.pack.cards,
    coinTaps: raw.pack.coinTaps,
    coinSliders: raw.pack.coinSliders,
  };

  const cases: Array<{
    name: keyof ParityFixture15560["expected"];
    pack: GamePack;
  }> = [
    { name: "with_draws", pack: basePack },
    { name: "missing_taps", pack: { ...basePack, coinTaps: undefined } },
    { name: "missing_sliders", pack: { ...basePack, coinSliders: undefined } },
    { name: "missing_both", pack: { ...basePack, coinTaps: undefined, coinSliders: undefined } },
  ];

  it.each(cases)("matches server answers, points, and step_points for $name", ({ name, pack }) => {
    const expected = raw.expected[name];
    const perCard = pack.cards.map((_, idx) => coinGuess(pack, idx));
    const entry = coinEntry(pack);
    const total = totalPoints(pack, entry);
    const stepPoints = pack.steps.map((_, stepIdx) => stepScore(pack, entry, stepIdx).points);

    expect(perCard).toEqual(expected.answers);
    expect(entry.guesses).toEqual(expected.answers);
    expect(total).toBe(expected.points);
    expect(stepPoints).toEqual(expected.step_points);
  });

  it("uses pack.id as seed base when pack.code is empty", () => {
    const withEmptyCode = coinEntry({ ...basePack, id: basePack.code, code: "", coinTaps: undefined, coinSliders: undefined });
    expect(withEmptyCode.guesses).toEqual(raw.expected.missing_both.answers);
  });
});
