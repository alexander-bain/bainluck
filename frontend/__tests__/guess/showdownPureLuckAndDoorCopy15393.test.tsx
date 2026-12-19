/** @jest-environment jsdom */
/**
 * Guards:
 * - #15393: Pure Luck's drawn guess for the current Showdown card is kept
 *   hidden (name + picking face only, no number in text or spoken labels) until
 *   the world's number is revealed, and scoring stays unchanged.
 * - #15394 row 2: Showdown's Play door and page metadata match how Showdown
 *   ranks seats (most cards won, total miss tiebreak).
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

import { PURE_LUCK_LABELS } from "@/app/guess/PureLuckFace";
import { metadata as showdownMetadata } from "@/app/guess/showdown/layout";
import ShowdownPage from "@/app/guess/showdown/page";
import { SHOWDOWN_WAY } from "@/app/guess/waysCopy";
import { PURE_LUCK, standingsByCards } from "@/lib/guess/showdown";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

async function flushUi(rounds = 6): Promise<void> {
  for (let i = 0; i < rounds; i += 1) {
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
  }
}

describe("#15393 & #15394 row 2 — hidden Pure Luck guess and Showdown door rule line", () => {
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

  it("#15393: hides Pure Luck's drawn number in text and spoken labels while guessing, then reveals it after show", async () => {
    const servedCards = Array.from({ length: 24 }, (_, idx) => ({
      id: `srv-hide-${idx}`,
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
        read_at: new Date(Date.now() - 86_400_000).toISOString(),
      }),
    })) as unknown as typeof fetch;

    // drawPureLuckGuess(() => 0.73) => floor(0.73 * 101) = 73
    const spy = jest.spyOn(Math, "random").mockImplementation(() => 0.73);
    await act(async () => {
      root?.render(<ShowdownPage />);
    });
    await flushUi();

    await act(async () => {
      host.querySelector<HTMLButtonElement>('[data-testid="showdown-start"]')?.click();
    });
    await flushUi();

    expect(host.querySelector('[data-testid="showdown-luck-guess"]')).toBeNull();
    const luckPickingRow = host.querySelector('[data-testid="showdown-luck-picking"]');
    expect(luckPickingRow).not.toBeNull();
    expect(host.textContent).toContain(PURE_LUCK);
    const face = luckPickingRow?.querySelector<HTMLImageElement>('[data-testid="pure-luck-face"]');
    expect(face?.getAttribute("data-pose")).toBe("picking");
    expect(face?.getAttribute("alt")).toBe(PURE_LUCK_LABELS.picking);

    expect(host.textContent).not.toContain("73%");
    expect(host.textContent).not.toContain("73");
    const spokenLabels = Array.from(host.querySelectorAll("[aria-label], [alt]")).map(
      (el) => `${el.getAttribute("aria-label") ?? ""} ${el.getAttribute("alt") ?? ""}`,
    );
    for (const label of spokenLabels) {
      expect(label).not.toContain("73");
    }

    await act(async () => {
      host.querySelector<HTMLButtonElement>('[data-testid="showdown-show"]')?.click();
    });
    await flushUi();

    const boardText = host.querySelector('[data-testid="showdown-board"]')?.textContent ?? "";
    expect(boardText).toContain("73%off by 23");
    // Player default guess 50 matched answer 50 (miss 0) while Pure Luck drew 73 (miss 23) -> wrong pose
    expect(
      host.querySelector('[data-testid="showdown-board"] [data-testid="pure-luck-face"]')?.getAttribute("data-pose"),
    ).toBe("wrong");
    spy.mockRestore();
  });

  it("#16085 follow-up: sets Pure Luck face to right on reveal when Pure Luck has the card's closest miss", async () => {
    const servedCards = Array.from({ length: 24 }, (_, idx) => ({
      id: `srv-win-${idx}`,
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
        read_at: new Date(Date.now() - 86_400_000).toISOString(),
      }),
    })) as unknown as typeof fetch;

    const winSpy = jest.spyOn(Math, "random").mockImplementation(() => 0.50);
    await act(async () => {
      root?.render(<ShowdownPage />);
    });
    await flushUi();
    await act(async () => {
      host.querySelector<HTMLButtonElement>('[data-testid="showdown-start"]')?.click();
    });
    await flushUi();
    await act(async () => {
      host.querySelector<HTMLButtonElement>('[data-testid="showdown-show"]')?.click();
    });
    await flushUi();
    expect(
      host.querySelector('[data-testid="showdown-board"] [data-testid="pure-luck-face"]')?.getAttribute("data-pose"),
    ).toBe("right");
    winSpy.mockRestore();
  });

  it("#15394 row 2: Play door and Showdown metadata match standingsByCards (most cards won)", () => {
    expect(SHOWDOWN_WAY.line).toMatch(/most cards/i);
    expect(SHOWDOWN_WAY.line).not.toMatch(/lowest average miss/i);
    expect(SHOWDOWN_WAY.line.length).toBeLessThanOrEqual(64);
    expect(showdownMetadata.description).toBe(SHOWDOWN_WAY.line);

    const standings = standingsByCards([
      { name: "Maya", misses: [1, 1, 80], isLuck: false },
      { name: "Devon", misses: [5, 5, 10], isLuck: false },
      { name: PURE_LUCK, misses: [30, 30, 30], isLuck: true },
    ]);
    // Maya has a higher total miss (82 vs Devon's 20) yet wins by taking more cards (2 vs 1).
    expect(standings.map((row) => ({ name: row.name, cardsWon: row.cardsWon, totalMiss: row.totalMiss }))).toEqual([
      { name: "Maya", cardsWon: 2, totalMiss: 82 },
      { name: "Devon", cardsWon: 1, totalMiss: 20 },
      { name: PURE_LUCK, cardsWon: 0, totalMiss: 90 },
    ]);
  });
});
