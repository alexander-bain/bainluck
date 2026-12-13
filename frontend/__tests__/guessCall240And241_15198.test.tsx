/** @jest-environment jsdom */
import fs from "node:fs";
import path from "node:path";
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

jest.mock("@/lib/analytics/core", () => ({
  trackEvent: jest.fn(),
}));

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

import CardReveal, { type RevealSlot } from "@/app/guess/CardReveal";
import ChanceGame from "@/app/guess/ChanceGame";
import {
  coinEntry,
  emptyEntry,
  fullGuess,
  packDuo,
  packMax,
  stepMax,
  totalPoints,
} from "@/lib/guess/engine";
import { GUESS_PACK } from "@/lib/guess/pack";
import { saveGame } from "@/lib/guess/storage";
import type {
  CardFlavor,
  ChanceCard,
  CountCard,
  DuoCard,
  FourCard,
  GamePack,
  LeaderCard,
  PlayerEntry,
  SideCard,
  VersusCard,
} from "@/lib/guess/types";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const FRONTEND_ROOT = path.resolve(__dirname, "..");

async function flushUi() {
  for (let i = 0; i < 6; i += 1) {
    await act(async () => {
      await Promise.resolve();
    });
  }
}

function cardBase(id: string, flavor: CardFlavor, prompt: string) {
  return {
    id,
    flavor,
    ours: false,
    topic: "Sports",
    emoji: "🎯",
    prompt,
    short: id,
    context: "Synthetic test fixture.",
  };
}

function makeSlots(guess: number): RevealSlot[] {
  return [
    { name: "You", guess, points: 20, dot: "bg-blue-600", house: false },
    { name: "Pure Luck", guess, points: 10, dot: "bg-emerald-600", house: true, pureLuckPose: "right" },
  ];
}

describe("#15198 — score scale (Call 240) and chance reveal label (Call 241)", () => {
  let host: HTMLDivElement;
  let root: Root | null = null;

  beforeEach(() => {
    host = document.createElement("div");
    document.body.appendChild(host);
    localStorage.clear();
  });

  afterEach(async () => {
    if (root) {
      await act(async () => {
        root!.unmount();
      });
      root = null;
    }
    host.remove();
  });

  test("Call 240: packMax sums stepMax across all steps (225 on standard pack) and never prints total without 'of N'", async () => {
    const sumFromSteps =
      stepMax(GUESS_PACK, 0) + stepMax(GUESS_PACK, 1) + stepMax(GUESS_PACK, 2);
    expect(packMax(GUESS_PACK)).toBe(sumFromSteps);
    expect(packMax(GUESS_PACK)).toBe(225);

    const me: PlayerEntry = {
      ...emptyEntry(GUESS_PACK, "You", "here"),
      guesses: GUESS_PACK.cards.map((c) => fullGuess(c)),
    };
    const myTotal = totalPoints(GUESS_PACK, me);
    const coinTotal = totalPoints(GUESS_PACK, coinEntry(GUESS_PACK));

    saveGame({
      packId: GUESS_PACK.id,
      phase: "results",
      index: GUESS_PACK.cards.length - 1,
      turn: 0,
      here: [me],
      link: [],
    });

    root = createRoot(host);
    await act(async () => {
      root!.render(<ChanceGame pack={GUESS_PACK} isLegacyPack={false} isToday={true} />);
    });
    await flushUi();

    const totals = host.querySelector('[data-testid="results-totals-line"]')?.textContent ?? "";
    expect(totals).toContain(`You ${myTotal} of ${packMax(GUESS_PACK)}, Pure Luck ${coinTotal}.`);
    expect(totals).not.toMatch(new RegExp(`^You ${myTotal},`));
  });

  test("Call 240: custom pack max computed dynamically from stepMax (never hardcoded 225)", async () => {
    const miniPack: GamePack = {
      id: "mini-pack-2025-11-15",
      code: "mp",
      asOf: "2025-11-15",
      perRound: 1,
      steps: [
        { name: "Easy", how: "Tap one" },
        { name: "Medium", how: "Tap one" },
        { name: "Hard", how: "Slide it" },
      ],
      topics: ["Sports", "Tech", "Politics"],
      cards: [
        { ...cardBase("c1", "side", "Over 50%?"), kind: "side", extras: [], answer: 62 },
        { ...cardBase("c2", "four", "What percent?"), kind: "four", extras: [], options: [10, 30, 60, 80], answer: 60 },
        { ...cardBase("c3", "straight", "Chance?"), kind: "chance", extras: [], answer: 70 },
      ],
    };
    expect(packMax(miniPack)).toBe(10 + 15 + 20);

    const me: PlayerEntry = {
      ...emptyEntry(miniPack, "You", "here"),
      guesses: miniPack.cards.map((c) => fullGuess(c)),
    };
    saveGame({
      packId: miniPack.id,
      phase: "results",
      index: 2,
      turn: 0,
      here: [me],
      link: [],
    });

    root = createRoot(host);
    await act(async () => {
      root!.render(<ChanceGame pack={miniPack} isLegacyPack={false} isToday={true} />);
    });
    await flushUi();

    const totals = host.querySelector('[data-testid="results-totals-line"]')?.textContent ?? "";
    expect(totals).toContain(`You ${totalPoints(miniPack, me)} of 45, Pure Luck`);
  });

  test("Call 241: every reveal under 'The world says' appends 'chance' and CountReveal stays 'of max'", async () => {
    const chanceCard: ChanceCard = {
      ...cardBase("r-chance", "straight", "Chance test?"),
      kind: "chance",
      extras: [],
      answer: 65,
    };
    const sideCard: SideCard = {
      ...cardBase("r-side", "side", "Side test?"),
      kind: "side",
      extras: [],
      answer: 72,
    };
    const fourCard: FourCard = {
      ...cardBase("r-four", "four", "Four test?"),
      kind: "four",
      extras: [],
      options: [15, 35, 65, 85],
      answer: 65,
    };
    const duoCard: DuoCard = {
      ...cardBase("r-duo", "duo", "Duo test?"),
      kind: "duo",
      parts: [
        { label: "Team North", short: "North", emoji: "🏒", answer: 61 },
        { label: "Team South", short: "South", emoji: "⚽", answer: 38 },
      ],
      roastFar: "{n} missed {part}.",
    };
    const versusCard: VersusCard = {
      ...cardBase("r-versus", "versus", "Versus test?"),
      kind: "versus",
      options: [
        { label: "Option A", short: "A", emoji: "🔵", percent: 65 },
        { label: "Option B", short: "B", emoji: "🔴", percent: 35 },
      ],
    };
    const leaderCard: LeaderCard = {
      ...cardBase("r-leader", "leader", "Leader test?"),
      kind: "leader",
      options: [
        { label: "Contender One", short: "One", emoji: "🏆", percent: 54 },
        { label: "Contender Two", short: "Two", emoji: "🥈", percent: 26 },
        { label: "Contender Three", short: "Three", emoji: "🥉", percent: 12 },
        { label: "Contender Four", short: "Four", emoji: "🎲", percent: 8 },
      ],
      independent: true,
    };
    const countCard: CountCard = {
      ...cardBase("r-count", "count", "How many?"),
      kind: "count",
      answer: 3,
      max: 10,
      step: 5,
      noun: "picks",
    };

    root = createRoot(host);

    for (const [card, guess, expected] of [
      [chanceCard, 60, "65% chance"],
      [sideCard, 1, "72% chance"],
      [fourCard, 2, "65% chance"],
    ] as const) {
      await act(async () => {
        root!.render(<CardReveal card={card} slots={makeSlots(guess)} />);
      });
      const numEl = host.querySelector('[data-testid="world-number"]');
      expect(numEl?.textContent).toBe(expected);
      expect(numEl?.className).toContain("text-text-primary");
    }

    await act(async () => {
      root!.render(<CardReveal card={duoCard} slots={makeSlots(packDuo(55, 40))} />);
    });
    expect(host.querySelector('[data-testid="world-number-1"]')?.textContent).toBe("61% chance");
    expect(host.querySelector('[data-testid="world-number-2"]')?.textContent).toBe("38% chance");

    await act(async () => {
      root!.render(<CardReveal card={versusCard} slots={makeSlots(0)} />);
    });
    expect(host.textContent).toContain("65% chance");
    expect(host.textContent).toContain("35% chance");

    await act(async () => {
      root!.render(<CardReveal card={leaderCard} slots={makeSlots(0)} />);
    });
    expect(host.textContent).toContain("54% chance");
    expect(host.textContent).toContain("26% chance");

    await act(async () => {
      root!.render(<CardReveal card={countCard} slots={makeSlots(3)} />);
    });
    expect(host.querySelector('[data-testid="world-number"]')?.textContent).toBe("3");
    expect(host.textContent).toContain("The world counts");
  });

  test("three GA4 hooks remain untouched on guess pages", () => {
    for (const rel of [
      "app/guess/GuessPageClient.tsx",
      "app/guess/start/StartPageClient.tsx",
      "app/guess/rodeo/page.tsx",
      "app/guess/showdown/page.tsx",
    ]) {
      const p = path.join(FRONTEND_ROOT, rel);
      const src = fs.readFileSync(p, "utf8");
      expect(src).toContain("usePageTracking(");
      expect(src).toContain("useScrollDepth(");
      expect(src).toContain("useEngagementTime(");
    }
  });
});
