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

import ShowdownPage from "@/app/guess/showdown/page";
import {
  drawPureLuckGuess,
  drawPureLuckRound,
  PURE_LUCK,
  SHOWDOWN_CARDS,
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
});
