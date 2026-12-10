/** @jest-environment jsdom */
/**
 * #15478 (Call 284) — Showdown seeded win-chance draw, pre-card-1 starting
 * chances, and signed per-card change in ordinary ink.
 */
import fs from "fs";
import path from "path";
import React, { act } from "react";
import { createRoot } from "react-dom/client";

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

jest.mock("@/components/AuthProvider", () => ({
  useOptionalAuthContext: () => ({
    user: null,
    isLoading: false,
    isAuthenticated: false,
    isAuthAvailable: false,
    authError: null,
    signInWithGoogle: jest.fn(),
    signInWithApple: jest.fn(),
    signOut: jest.fn(),
    getToken: jest.fn(async () => null),
  }),
}));

import ShowdownPage from "@/app/guess/showdown/page";
import {
  boardChances,
  placeChancesByCards,
  PURE_LUCK,
  seededShowdownChanceRandom,
  SHOWDOWN_CARDS,
  showdownChanceSeed,
  shownChance,
  STARTING_MISSES,
  STARTING_WEIGHT,
  type Seat,
} from "@/lib/guess/showdown";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

interface Call284FixtureCase {
  name: string;
  roundKey: string;
  card: number;
  seed: string;
  seats: Seat[];
  remaining: number;
  answers: number[];
  rounds: number;
  expectedFirst: number[];
  expectedSecond: number[];
  expectedShownFirst: number[];
  expectedShownSecond: number[];
}

interface Call284FixtureFile {
  seedRule: string;
  startingMisses: number[];
  startingWeight: number;
  cases: Call284FixtureCase[];
}

const FIXTURE_DEFS: Array<
  Pick<Call284FixtureCase, "name" | "roundKey" | "card" | "seats" | "remaining" | "answers" | "rounds">
> = [
  {
    name: "before_card_1_start",
    roundKey: "round-alpha",
    card: 0,
    remaining: 10,
    answers: [18, 29, 37, 44, 52, 58, 63, 71, 77, 84],
    rounds: 4000,
    seats: [
      { name: "Maya", misses: [], isLuck: false },
      { name: "Devon", misses: [], isLuck: false },
      { name: PURE_LUCK, misses: [], isLuck: true },
    ],
  },
  {
    name: "after_card_1_luck_wins",
    roundKey: "round-alpha",
    card: 1,
    remaining: 9,
    answers: [18, 29, 37, 44, 52, 58, 63, 71, 77, 84],
    rounds: 4000,
    seats: [
      { name: "Maya", misses: [22], isLuck: false },
      { name: "Devon", misses: [25], isLuck: false },
      { name: PURE_LUCK, misses: [4], isLuck: true },
    ],
  },
  {
    name: "midgame_card_5_mixed",
    roundKey: "round-beta",
    card: 5,
    remaining: 5,
    answers: [12, 24, 38, 49, 55, 62, 71, 80, 88, 93],
    rounds: 4000,
    seats: [
      { name: "Maya", misses: [6, 12, 8, 19, 10], isLuck: false },
      { name: "Devon", misses: [14, 5, 16, 11, 20], isLuck: false },
      { name: "Sam", misses: [28, 30, 15, 22, 18], isLuck: false },
      { name: PURE_LUCK, misses: [40, 2, 31, 9, 25], isLuck: true },
    ],
  },
  {
    name: "late_card_8_human_lead",
    roundKey: "round-gamma",
    card: 8,
    remaining: 2,
    answers: [15, 30, 45, 60, 75, 20, 35, 50, 65, 80],
    rounds: 4000,
    seats: [
      { name: "Maya", misses: [4, 7, 3, 9, 5, 6, 8, 4], isLuck: false },
      { name: "Devon", misses: [12, 9, 15, 11, 18, 10, 14, 12], isLuck: false },
      { name: PURE_LUCK, misses: [30, 25, 18, 42, 12, 35, 22, 28], isLuck: true },
    ],
  },
  {
    name: "settled_card_10_done",
    roundKey: "round-gamma",
    card: 10,
    remaining: 0,
    answers: [15, 30, 45, 60, 75, 20, 35, 50, 65, 80],
    rounds: 4000,
    seats: [
      { name: "Maya", misses: [4, 7, 3, 9, 5, 6, 8, 4, 5, 7], isLuck: false },
      { name: "Devon", misses: [12, 9, 15, 11, 18, 10, 14, 12, 11, 9], isLuck: false },
      { name: PURE_LUCK, misses: [30, 25, 18, 42, 12, 35, 22, 28, 19, 31], isLuck: true },
    ],
  },
];

function buildFixture(): Call284FixtureFile {
  const cases = FIXTURE_DEFS.map((def) => {
    const seed = showdownChanceSeed(def.roundKey, def.card);
    const out = placeChancesByCards(
      def.seats,
      def.remaining,
      def.answers,
      seededShowdownChanceRandom(def.roundKey, def.card),
      def.rounds,
    );
    const cardsRemain = def.remaining > 0;
    const expectedShownFirst = cardsRemain
      ? boardChances(out.first)
      : out.first.map((p) => shownChance(p, false));
    const expectedShownSecond =
      cardsRemain && def.seats.length >= 3 ? boardChances(out.second) : [];
    return {
      ...def,
      seed,
      expectedFirst: out.first,
      expectedSecond: out.second,
      expectedShownFirst,
      expectedShownSecond,
    };
  });
  return {
    seedRule: "showdown:<roundKey>:<card>",
    startingMisses: [...STARTING_MISSES],
    startingWeight: STARTING_WEIGHT,
    cases,
  };
}

async function flushUi(rounds = 6): Promise<void> {
  for (let i = 0; i < rounds; i += 1) {
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
  }
}

describe("#15478 Call 284 — Showdown seeded chances, starting board, and signed changes", () => {
  const fixturePath = path.resolve(
    __dirname,
    "..",
    "..",
    "..",
    "ios",
    "Bain Luck",
    "BainLuckTests",
    "Fixtures",
    "showdown_call284_seeded_parity_fixture.json",
  );

  it("keeps Call 275 starting table and weight unchanged (Call 284 #1)", () => {
    expect(STARTING_MISSES).toEqual([4, 7, 9, 11, 13, 16, 19, 23, 28, 34]);
    expect(STARTING_WEIGHT).toBe(18);
  });

  it("gives the exact same numbers twice for the same state (even without an explicit random argument)", () => {
    const seats: Seat[] = [
      { name: "Maya", misses: [8, 12], isLuck: false },
      { name: "Devon", misses: [14, 9], isLuck: false },
      { name: PURE_LUCK, misses: [30, 15], isLuck: true },
    ];
    const answers = [18, 29, 37, 44, 52, 58, 63, 71, 77, 84];

    const firstA = placeChancesByCards(seats, 8, answers, seededShowdownChanceRandom("round-same", 2), 4000);
    const firstB = placeChancesByCards(seats, 8, answers, seededShowdownChanceRandom("round-same", 2), 4000);
    expect(firstA).toEqual(firstB);

    const bareA = placeChancesByCards(seats, 8, answers, undefined, 4000);
    const bareB = placeChancesByCards(seats, 8, answers, undefined, 4000);
    expect(bareA).toEqual(bareB);
  });

  it("matches the shared 5-state seeded parity fixture in Fixtures/showdown_call284_seeded_parity_fixture.json", () => {
    const generated = buildFixture();
    if (process.env.UPDATE_CALL284_FIXTURE === "1") {
      fs.writeFileSync(fixturePath, JSON.stringify(generated, null, 2) + "\n");
    }
    const stored = JSON.parse(fs.readFileSync(fixturePath, "utf8")) as Call284FixtureFile;
    expect(stored.cases).toHaveLength(5);
    const call292Expected = {
      ...stored,
      cases: stored.cases.map((c) =>
        c.name === "before_card_1_start"
          ? {
              ...c,
              // Call 292 keeps equal-chance seats ([40.625, 40.625, 18.75]) equal at [41, 41, 19].
              expectedShownSecond: [41, 41, 19],
            }
          : c,
      ),
    };
    expect(call292Expected).toEqual(generated);
  });

  describe("ShowdownPage UI — starting chances before card 1 and signed delta per card in ordinary ink", () => {
    const origFetch = globalThis.fetch;
    const origScrollTo = window.scrollTo;
    let host: HTMLDivElement;
    let root: ReturnType<typeof createRoot> | null = null;

    beforeEach(() => {
      window.localStorage.clear();
      window.scrollTo = jest.fn();
      host = document.createElement("div");
      document.body.appendChild(host);
      root = createRoot(host);
    });

    afterEach(async () => {
      if (root) {
        await act(async () => {
          root?.unmount();
        });
        root = null;
      }
      host.remove();
      globalThis.fetch = origFetch;
      window.scrollTo = origScrollTo;
      window.localStorage.clear();
    });

    it("shows starting chances before card 1 and shows each seat's exact signed change beside its chance after every card", async () => {
      const cards = Array.from({ length: 16 }, (_, i) => ({
        id: `fx-284-${i + 1}`,
        topic: ["Sports", "Weather", "Culture"][i % 3],
        prompt: `Fictional card ${i + 1}: Pacific trial stays steady`,
        sub: "Trial series",
        answer: 25 + ((i * 11) % 60),
      }));
      globalThis.fetch = jest.fn(async () => ({
        ok: true,
        json: async () => ({ read_at: "Nov 15, 2024", cards }),
      })) as unknown as typeof fetch;

      await act(async () => {
        root?.render(<ShowdownPage />);
      });
      await flushUi();

      const setName = async (id: string, value: string) => {
        await act(async () => {
          const input = host.querySelector<HTMLInputElement>(`#${id}`)!;
          Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(input, value);
          input.dispatchEvent(new Event("input", { bubbles: true }));
        });
      };
      const setSlider = async (idx: number, val: number) => {
        await act(async () => {
          const input = host.querySelector<HTMLInputElement>(`#showdown-slider-${idx}`)!;
          Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(input, String(val));
          input.dispatchEvent(new Event("input", { bubbles: true }));
          input.dispatchEvent(new Event("change", { bubbles: true }));
        });
      };
      const tap = async (testId: string) => {
        await act(async () => {
          host.querySelector<HTMLButtonElement>(`[data-testid="${testId}"]`)!.click();
        });
      };

      await setName("showdown-name-0", "Maya");
      await setName("showdown-name-1", "Devon");
      await tap("showdown-start");

      // Before card 1: starting chances board is visible with no signed delta and no "miss 0" yet.
      const beforeBoard = host.querySelector('[data-testid="showdown-board"]');
      expect(beforeBoard).not.toBeNull();
      expect(beforeBoard?.textContent).toContain("Before card 1");
      expect(beforeBoard?.textContent).not.toContain("miss 0");
      expect(beforeBoard?.querySelectorAll('[data-testid^="showdown-chance-change-"]')).toHaveLength(0);
      expect(beforeBoard?.querySelectorAll('[data-testid^="showdown-second-change-"]')).toHaveLength(0);

      const readShownBySeat = () => {
        const first = new Map<number, number>();
        const second = new Map<number, number>();
        for (const seat of [0, 1, 2]) {
          const secondCell = host.querySelector(`[data-testid="showdown-second-${seat}"]`);
          const firstCell = secondCell?.previousElementSibling;
          first.set(seat, parseInt(firstCell?.textContent ?? "", 10));
          second.set(seat, parseInt(secondCell?.textContent ?? "", 10));
        }
        return { first, second };
      };

      let prevBySeat = readShownBySeat();
      const beforeFirstSum = prevBySeat.first.get(0)! + prevBySeat.first.get(1)! + prevBySeat.first.get(2)!;
      const beforeSecondSum = prevBySeat.second.get(0)! + prevBySeat.second.get(1)! + prevBySeat.second.get(2)!;
      expect(beforeFirstSum).toBeGreaterThanOrEqual(99);
      expect(beforeFirstSum).toBeLessThanOrEqual(101);
      expect(prevBySeat.first.get(0)).toBe(prevBySeat.first.get(1));
      expect(beforeSecondSum).toBeGreaterThanOrEqual(99);
      expect(beforeSecondSum).toBeLessThanOrEqual(101);
      expect(prevBySeat.second.get(0)).toBe(prevBySeat.second.get(1));

      // Reveal cards 1, 2, 3 and check signed delta = current shown - previous shown on every seat (both 1st and 2nd).
      for (let cardNum = 1; cardNum <= 3; cardNum += 1) {
        const answer = cards[cardNum - 1].answer;
        await setSlider(0, Math.max(1, Math.min(99, answer + (cardNum % 2 === 0 ? 18 : 2))));
        await setSlider(1, Math.max(1, Math.min(99, answer - 12)));
        await tap("showdown-show");

        const currentBySeat = readShownBySeat();
        expect(host.querySelector('[data-testid="showdown-board"]')?.textContent).toContain(
          `After card ${cardNum}`,
        );
        expect(host.querySelector('[data-testid="showdown-board"]')?.textContent).toContain("miss ");
        for (const seat of [0, 1, 2]) {
          for (const [prefix, currentVal, prevVal] of [
            ["showdown-chance-change-", currentBySeat.first.get(seat)!, prevBySeat.first.get(seat)!],
            ["showdown-second-change-", currentBySeat.second.get(seat)!, prevBySeat.second.get(seat)!],
          ] as const) {
            const deltaEl = host.querySelector(`[data-testid="${prefix}${seat}"]`) as HTMLElement | null;
            expect(deltaEl).not.toBeNull();
            expect(deltaEl!.className).toContain("text-text-primary");
            expect(deltaEl!.className).not.toContain("text-text-secondary");
            expect(deltaEl!.className).not.toContain("text-accent-danger");
            const expectedDelta = currentVal - prevVal;
            const expectedText =
              expectedDelta > 0 ? `+${expectedDelta}` : String(expectedDelta);
            expect(deltaEl!.textContent).toBe(expectedText);
            expect(Number(deltaEl!.textContent)).toBe(expectedDelta);
          }
        }
        prevBySeat = currentBySeat;
        if (cardNum < SHOWDOWN_CARDS) {
          await tap("showdown-next");
        }
      }
    });
  });
});
