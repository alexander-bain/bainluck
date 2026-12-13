/** @jest-environment jsdom */
/**
 * Guards for #15396 rows 26, 33, and 37 (web Rodeo unlocked seen handoff, reshuffle anti-repeat, and 300+ run length).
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

import RodeoPage from "@/app/guess/rodeo/page";
import ShowdownPage from "@/app/guess/showdown/page";
import { RODEO_KEPT_PLAYS } from "@/lib/guess/rodeo";
import { loadRodeo, saveRodeo } from "@/lib/guess/rodeoStorage";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

async function flushUi(rounds = 6): Promise<void> {
  for (let i = 0; i < rounds; i += 1) {
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
  }
}

describe("#15396 rows 26, 33, 37 — Rodeo deck, repeat, and full-run fixes", () => {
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

  it("keeps an unlocked Rodeo card out of the first Showdown while fresh cards remain", async () => {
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
    } as Response)) as typeof fetch;
    jest.spyOn(window, "scrollTo").mockImplementation(() => {});
    jest.spyOn(Math, "random").mockReturnValue(0.9999);
    await act(async () => {
      root?.render(<RodeoPage />);
    });
    await flushUi();
    const seenPrompt = host.querySelector('[data-testid="rodeo-card"] h2')!.textContent;
    expect(seenPrompt).toBe(cards[0].prompt);
    await act(async () => {
      host.querySelector<HTMLButtonElement>('[data-testid="rodeo-step-up"]')!.click();
    });
    await act(async () => {
      root?.render(<ShowdownPage />);
    });
    await flushUi();
    expect(loadRodeo().plays).toEqual([]);
    await act(async () => {
      host.querySelector<HTMLButtonElement>('[data-testid="showdown-start"]')!.click();
    });
    expect(host.querySelector('[data-testid="showdown-card"] h2')?.textContent).toBe(cards[1].prompt);
    expect(host.querySelector('[data-testid="showdown-card"] h2')?.textContent).not.toBe(seenPrompt);
  });

  it("rotates a full bank without handing back the answer just revealed", async () => {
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
    } as Response)) as typeof fetch;
    jest.spyOn(window, "scrollTo").mockImplementation(() => {});
    const random = jest.spyOn(Math, "random").mockReturnValue(0.999);
    await act(async () => {
      root?.render(<RodeoPage />);
    });
    await flushUi();
    const tap = (id: string) =>
      act(async () => {
        host.querySelector<HTMLButtonElement>(`[data-testid="${id}"]`)!.click();
      });
    const prompt = () => host.querySelector('[data-testid="rodeo-card"] h2')!.textContent;
    const firstCycle = new Set<string | null>();
    for (let i = 0; i < cards.length - 1; i += 1) {
      firstCycle.add(prompt());
      await tap("rodeo-lock");
      await tap("rodeo-next");
    }
    const justPlayed = prompt();
    firstCycle.add(justPlayed);
    expect(firstCycle.size).toBe(cards.length);
    await tap("rodeo-lock");
    random.mockReturnValueOnce(0);
    await tap("rodeo-next");
    expect(prompt()).not.toBe(justPlayed);
    const nextCycle = new Set<string | null>();
    for (let i = 0; i < cards.length; i += 1) {
      nextCycle.add(prompt());
      await tap("rodeo-lock");
      await tap("rodeo-next");
    }
    expect(nextCycle).toEqual(firstCycle);
  });

  it("keeps the safe run count when older handicap rows have fallen away", async () => {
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
    } as Response)) as typeof fetch;
    jest.spyOn(window, "scrollTo").mockImplementation(() => {});
    const plays = Array.from({ length: RODEO_KEPT_PLAYS }, (_, i) => ({
      cardId: `prior-${i}`,
      topic: "Sports" as const,
      answer: 50,
      guess: 50,
    }));
    saveRodeo({ plays, best: plays.length });
    await act(async () => {
      root?.render(<RodeoPage />);
    });
    await flushUi();
    const click = (id: string) =>
      act(async () => {
        host.querySelector<HTMLButtonElement>(`[data-testid="${id}"]`)!.click();
      });
    const length = () => host.querySelector('[data-testid="rodeo-run"]')?.textContent;
    expect(length()).toBe(String(plays.length));
    await click("rodeo-lock");
    await click("rodeo-next");
    expect(length()).toBe(String(plays.length + 1));
    const reopen = async () => {
      await act(async () => {
        root?.render(null);
      });
      await act(async () => {
        root?.render(<RodeoPage />);
      });
      await flushUi();
    };
    await reopen();
    expect(length()).toBe(String(plays.length + 1));
    const slider = host.querySelector<HTMLInputElement>('[data-testid="rodeo-slider"]')!;
    await act(async () => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(slider, "1");
      slider.dispatchEvent(new Event("input", { bubbles: true }));
    });
    await click("rodeo-lock");
    await click("rodeo-next");
    await reopen();
    expect(length()).toBe("0");
  });
});
