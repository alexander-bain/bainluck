/** @jest-environment jsdom */
/**
 * Guards for #15396 rows 19 and 28 (web Showdown distinct names and narrow name wrapping).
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

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

async function flushUi(rounds = 6): Promise<void> {
  for (let i = 0; i < rounds; i += 1) {
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
  }
}

describe("#15396 rows 19 and 28 — Showdown distinct names and narrow name wrapping", () => {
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

  it("keeps every human and the house distinguishable after blanks are filled", async () => {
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
    const deal = host.querySelector<HTMLButtonElement>('[data-testid="showdown-start"]')!;
    expect(deal.disabled).toBe(false);
    await edit("showdown-name-0", " player 2 ");
    expect(deal.disabled).toBe(true);
    expect(host.querySelector('[role="status"]')?.textContent).toMatch(/different name/i);
    await edit("showdown-name-0", "Jules");
    await edit("showdown-name-1", "jules");
    expect(deal.disabled).toBe(true);
    await edit("showdown-name-1", "pure luck");
    expect(deal.disabled).toBe(true);
    await edit("showdown-name-1", "");
    expect(deal.disabled).toBe(false);
    await tap("showdown-start");
    expect(host.querySelector("#showdown-slider-0")?.getAttribute("aria-label")).toContain("Jules");
    expect(host.querySelector("#showdown-slider-1")?.getAttribute("aria-label")).toContain("Player 2");
  });

  it("lets a long seat name wrap inside the standings at phone width", async () => {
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
    await edit("showdown-name-0", "WilliamSmith");
    await tap("showdown-start");
    await tap("showdown-show");
    const target = Array.from(host.querySelectorAll<HTMLTableCellElement>('[data-testid="showdown-board"] tbody tr td:first-child'))
      .find((cell) => cell.textContent === "WilliamSmith")!;
    expect(getComputedStyle(target).overflowWrap).toBe("anywhere");
    expect(host.querySelector('[data-testid="showdown-board"] thead')?.textContent).toContain("Chance");
  });
});
