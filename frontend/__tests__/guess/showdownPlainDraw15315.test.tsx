/** @jest-environment jsdom */
/**
 * #15315 Step 4 / Ruling 742 — Pure Luck uses one plain 0–100 draw per Showdown
 * slider card without reading card answers, and winChances simulates coming
 * Pure Luck cards the same way.
 */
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

jest.mock("@/lib/guess/showdown", () => {
  const actual = jest.requireActual("@/lib/guess/showdown");
  return {
    ...actual,
    placeChancesByCards: jest.fn(actual.placeChancesByCards),
    winChancesPlainDraw: jest.fn(actual.winChancesPlainDraw),
  };
});

import ShowdownPage from "@/app/guess/showdown/page";
import {
  drawPureLuckGuess,
  drawPureLuckRound,
  placeChancesByCards,
  PURE_LUCK,
  SHOWDOWN_CARDS,
  shownChance,
  winChances,
  winChancesPlainDraw,
} from "@/lib/guess/showdown";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

async function flushUi(rounds = 6): Promise<void> {
  for (let i = 0; i < rounds; i += 1) {
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
  }
}

describe("#15315 Step 4 / Ruling 742 — Showdown plain draw for Pure Luck", () => {
  const origFetch = globalThis.fetch;
  let host: HTMLDivElement;
  let root: Root | null = null;

  beforeEach(() => {
    window.localStorage.clear();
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
    jest.restoreAllMocks();
  });

  it("drawPureLuckGuess covers [0, 100] and never depends on card answers", () => {
    expect(drawPureLuckGuess(() => 0)).toBe(0);
    expect(drawPureLuckGuess(() => 0.5)).toBe(50);
    expect(drawPureLuckGuess(() => 0.999999)).toBe(100);

    let seed = 17;
    const rng = () => {
      seed = (seed * 16807) % 2147483647;
      return seed / 2147483647;
    };
    const first = drawPureLuckRound(SHOWDOWN_CARDS, rng);
    seed = 17;
    const second = drawPureLuckRound(SHOWDOWN_CARDS, rng);
    expect(first).toEqual(second);
    expect(first).toHaveLength(SHOWDOWN_CARDS);
    for (const val of first) {
      expect(Number.isInteger(val)).toBe(true);
      expect(val).toBeGreaterThanOrEqual(0);
      expect(val).toBeLessThanOrEqual(100);
    }
  });

  it("winChancesPlainDraw draws Pure Luck's coming guesses randomly rather than holding 50%", () => {
    // Bank answers are all 50; if Pure Luck still fixed 50% it would miss by 0
    // on every card and beat a player who missed by 10 every time (100% Pure Luck).
    // Under Ruling 742 plain draw [0, 100], most Pure Luck draws miss 50 by > 10.
    const seats = [
      { name: "Maya", misses: [10], isLuck: false },
      { name: PURE_LUCK, misses: [10], isLuck: true },
    ];
    let seed = 42;
    const rng = () => {
      seed = (seed * 16807) % 2147483647;
      return seed / 2147483647;
    };
    const probs = winChancesPlainDraw(seats, 9, [50, 50, 50, 50], rng, 1000);
    expect(probs[0]).toBeGreaterThan(80);
    expect(probs[1]).toBeLessThan(20);
  });

  it("Showdown UI shows Pure Luck's drawn number on the card and scores Pure Luck from that draw", async () => {
    const servedCards = Array.from({ length: 24 }, (_, idx) => ({
      id: `srv-step4-${idx}`,
      topic: "Sports",
      prompt: `Sample card ${idx + 1}`,
      sub: "Settled sample card",
      answer: 50,
    }));
    globalThis.fetch = jest.fn(async () => ({
      ok: true,
      status: 200,
      json: async () => ({
        cards: servedCards,
        read_at: "2024-11-15T12:00:00Z",
      }),
    })) as unknown as typeof fetch;

    const spy = jest.spyOn(Math, "random").mockImplementation(() => 0.12);
    // drawPureLuckGuess(() => 0.12) => floor(0.12 * 101) = 12
    await act(async () => {
      root?.render(<ShowdownPage />);
    });
    await flushUi();

    await act(async () => {
      host.querySelector<HTMLButtonElement>('[data-testid="showdown-start"]')?.click();
    });
    await flushUi();

    expect(host.querySelector('[data-testid="showdown-luck-guess"]')).toBeNull();
    expect(host.textContent).not.toContain("12%");
    expect(
      host.querySelector('[data-testid="pure-luck-face"]')?.getAttribute("data-pose"),
    ).toBe("picking");

    await act(async () => {
      host.querySelector<HTMLButtonElement>('[data-testid="showdown-show"]')?.click();
    });
    await flushUi();

    const boardText = host.querySelector('[data-testid="showdown-board"]')?.textContent ?? "";
    expect(boardText).toContain("12%off by 38");
    spy.mockRestore();
  });

  it("shows one hundred percent across all seats at two, three and six player tables", async () => {
    const cards = Array.from({ length: 20 }, (_, i) => ({
      id: `srv-${i + 1}`,
      topic: "Sports",
      prompt: `Fixture ${i + 1}`,
      sub: "",
      answer: 50,
    }));
    globalThis.fetch = jest.fn(async () => ({
      ok: true,
      json: async () => ({ read_at: "2025-01-07T12:00:00Z", cards }),
    })) as unknown as typeof fetch;
    const actualMod = jest.requireActual("@/lib/guess/showdown");
    const odds = jest.mocked(placeChancesByCards);
    try {
      for (const humans of [2, 3, 6]) {
        window.localStorage.clear();
        const rawFirst = Array.from({ length: humans + 1 }, (_, i) => (i === 0 ? 99.4 : 0.6 / humans));
        const rawSecond = Array.from({ length: humans + 1 }, (_, i) => (i === 1 ? 99.4 : 0.6 / humans));
        odds.mockReturnValue({ first: rawFirst, second: rawSecond });
        await act(async () => {
          root?.render(<ShowdownPage key={humans} />);
        });
        await flushUi();
        for (let seat = 2; seat < humans; seat += 1) {
          await act(async () => {
            host.querySelector<HTMLButtonElement>('[data-testid="showdown-add"]')!.click();
          });
        }
        await act(async () => {
          host.querySelector<HTMLButtonElement>('[data-testid="showdown-start"]')!.click();
        });
        await act(async () => {
          host.querySelector<HTMLButtonElement>('[data-testid="showdown-show"]')!.click();
        });
        const rows = Array.from(host.querySelectorAll('[data-testid="showdown-board"] tbody tr'));
        expect(rows).toHaveLength(humans + 1);
        const shownSecond = rows.map((row) =>
          parseInt(row.querySelector('[data-testid^="showdown-second-"]')!.textContent!, 10),
        );
        const shownFirst = rows.map((row) =>
          parseInt(row.querySelector('[data-testid^="showdown-second-"]')!.previousElementSibling!.textContent!, 10),
        );
        expect(shownFirst.every((pct) => pct >= 1 && pct <= 99)).toBe(true);
        expect(shownFirst.reduce((total, pct) => total + pct, 0)).toBe(100);
        expect(shownSecond.every((pct) => pct >= 1 && pct <= 99)).toBe(true);
        expect(shownSecond.reduce((total, pct) => total + pct, 0)).toBe(100);
      }
    } finally {
      odds.mockImplementation(actualMod.placeChancesByCards);
    }
  });

  it("gives equal human seats identical win chances regardless of seat order or seed", () => {
    let state = 55 >>> 0;
    const rng = () => {
      state = (Math.imul(state, 1664525) + 1013904223) >>> 0;
      return state / 4294967296;
    };
    const seats = [
      { name: "Player 1", misses: Array(9).fill(3), isLuck: false },
      { name: "Player 2", misses: Array(9).fill(3), isLuck: false },
      { name: PURE_LUCK, misses: Array(9).fill(35), isLuck: true },
    ];
    const probs = winChances(seats, 1, [0], rng, 4000);
    expect(probs[0]).toBe(probs[1]);
    expect(shownChance(probs[0], true)).toBe(50);
    expect(shownChance(probs[1], true)).toBe(50);

    const placeRng = () => {
      state = (Math.imul(state, 1664525) + 1013904223) >>> 0;
      return state / 4294967296;
    };
    const places = placeChancesByCards(seats, 1, [50], placeRng, 4000);
    expect(places.first[0]).toBe(places.first[1]);
    expect(places.second[0]).toBe(places.second[1]);
  });

  it("reopens the same Showdown with its sliders, locked score and house draw", async () => {
    const cards = Array.from({ length: 20 }, (_, i) => ({
      id: `fixture-${i}`,
      topic: "Sports",
      prompt: `Fixture ${i}`,
      sub: "Example",
      answer: 50,
    }));
    globalThis.fetch = jest.fn(async () => ({
      ok: true,
      json: async () => ({ cards, read_at: "2025-01-07T12:00:00Z" }),
    })) as unknown as typeof fetch;
    jest.spyOn(window, "scrollTo").mockImplementation(() => {});
    await act(async () => {
      root?.render(<ShowdownPage />);
    });
    await flushUi();
    const tap = (id: string) =>
      act(async () => {
        (host.querySelector(`[data-testid="${id}"]`) as HTMLButtonElement).click();
      });
    const edit = (id: string, value: string) =>
      act(async () => {
        const input = host.querySelector<HTMLInputElement>(`#${id}`)!;
        Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(input, value);
        input.dispatchEvent(new Event("input", { bubbles: true }));
      });
    await edit("showdown-name-0", "Jules");
    await tap("showdown-start");
    await tap("showdown-step-up-0");
    await tap("showdown-show");
    await tap("showdown-next");
    await tap("showdown-step-down-1");
    const current = host.querySelector('[data-testid="showdown-card"] h2')!.textContent;
    expect(host.querySelector('[data-testid="showdown-luck-picking"]')).not.toBeNull();
    expect(host.querySelector('[data-testid="showdown-luck-guess"]')).toBeNull();
    const board = host.querySelector('[data-testid="showdown-board"]')!.textContent;
    async function reopen() {
      await act(async () => {
        root?.render(null);
      });
      await act(async () => {
        root?.render(<ShowdownPage />);
      });
      await flushUi();
    }
    cards.forEach((card) => {
      card.prompt = "Replacement";
      card.answer = 80;
    });
    await reopen();
    expect(host.querySelector('[data-testid="showdown-count"]')?.textContent).toContain("2 of 10");
    expect(host.querySelector('[data-testid="showdown-card"] h2')?.textContent).toBe(current);
    expect(host.querySelector('[data-testid="showdown-guess-1"]')?.textContent).toBe("49%");
    expect(host.querySelector('[data-testid="showdown-luck-picking"]')).not.toBeNull();
    expect(host.querySelector('[data-testid="showdown-luck-guess"]')).toBeNull();
    expect(host.querySelector('[data-testid="showdown-board"]')?.textContent).toBe(board);
    await tap("showdown-show");
    const revealBoard = host.querySelector('[data-testid="showdown-board"]')?.textContent ?? "";
    expect(revealBoard).toMatch(/\d+%off by \d+/);
    await reopen();
    expect(host.querySelector('[data-testid="showdown-answer"]')?.textContent).toBe("50%");
    expect(host.querySelector('[data-testid="showdown-board"]')?.textContent).toBe(revealBoard);
    for (let i = 2; i <= 10; i += 1) {
      await tap("showdown-next");
      if (i < 10) await tap("showdown-show");
    }
    expect(host.querySelector('[data-testid="showdown-final"]')).not.toBeNull();
    await reopen();
    expect(host.querySelector('[data-testid="showdown-setup"]')).not.toBeNull();
  });

  it("reports the difference between the two win percentages people actually saw", async () => {
    const cards = Array.from({ length: 20 }, (_, i) => ({
      id: `srv-${i + 1}`,
      topic: "Sports",
      prompt: `Fixture ${i + 1}`,
      sub: "",
      answer: 50,
    }));
    globalThis.fetch = jest.fn(async () => ({
      ok: true,
      json: async () => ({ read_at: "2025-01-07T12:00:00Z", cards }),
    })) as unknown as typeof fetch;
    const actualMod = jest.requireActual("@/lib/guess/showdown");
    const odds = jest.mocked(placeChancesByCards);
    odds
      .mockReturnValueOnce({ first: [20.49, 49.51, 30], second: [40, 30, 30] })
      .mockReturnValueOnce({ first: [23.51, 46.49, 30], second: [40, 30, 30] });
    try {
      await act(async () => {
        root?.render(<ShowdownPage />);
      });
      await flushUi();
      await act(async () => {
        host.querySelector<HTMLButtonElement>('[data-testid="showdown-start"]')!.click();
      });
      await act(async () => {
        host.querySelector<HTMLButtonElement>('[data-testid="showdown-show"]')!.click();
      });
      const rows = Array.from(host.querySelectorAll('[data-testid="showdown-board"] tbody tr'));
      const row = rows.find((tr) => tr.firstElementChild?.textContent === "Player 1");
      const firstChanceCell = row?.querySelector('[data-testid^="showdown-second-"]')?.previousElementSibling;
      expect(firstChanceCell?.textContent).toBe("24%up 4");
    } finally {
      odds.mockImplementation(actualMod.placeChancesByCards);
    }
  });
});
