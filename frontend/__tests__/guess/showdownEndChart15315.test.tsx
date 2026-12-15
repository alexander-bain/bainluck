/** @jest-environment jsdom */
/**
 * #15315 Step 5 — A chart at the end of the Showdown:
 * each seat's chance to win after each card, one line per seat, ten points,
 * no smoothing (using GameCharts LineChart).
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
import { SHOWDOWN_CARDS } from "@/lib/guess/showdown";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

async function flushUi(rounds = 4): Promise<void> {
  for (let i = 0; i < rounds; i += 1) {
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
  }
}

describe("#15315 Step 5 — Showdown end chart of win chance after each card", () => {
  const origFetch = globalThis.fetch;
  let host: HTMLDivElement;
  let root: Root | null = null;

  beforeEach(() => {
    window.localStorage.clear();
    window.scrollTo = jest.fn();
    host = document.createElement("div");
    document.body.appendChild(host);
    root = createRoot(host);

    const servedCards = Array.from({ length: 24 }, (_, idx) => ({
      id: `srv-step5-${idx}`,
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
  });

  it("renders an unsmoothed 10-point polyline per seat at the end of a 10-card Showdown", async () => {
    await act(async () => {
      root?.render(<ShowdownPage />);
    });
    await flushUi();

    const inputs = host.querySelectorAll<HTMLInputElement>('[data-testid="showdown-setup"] input');
    await act(async () => {
      const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set;
      setter?.call(inputs[0], "Maya");
      inputs[0].dispatchEvent(new Event("input", { bubbles: true }));
      inputs[0].dispatchEvent(new Event("change", { bubbles: true }));
      setter?.call(inputs[1], "Devon");
      inputs[1].dispatchEvent(new Event("input", { bubbles: true }));
      inputs[1].dispatchEvent(new Event("change", { bubbles: true }));
    });

    await act(async () => {
      host.querySelector<HTMLButtonElement>('[data-testid="showdown-start"]')?.click();
    });
    await flushUi();

    // No end chart before all 10 cards are finished.
    expect(host.querySelector('[data-testid="showdown-end-chart"]')).toBeNull();

    for (let card = 0; card < SHOWDOWN_CARDS; card += 1) {
      await act(async () => {
        host.querySelector<HTMLButtonElement>('[data-testid="showdown-show"]')?.click();
      });
      await flushUi(2);
      await act(async () => {
        host.querySelector<HTMLButtonElement>('[data-testid="showdown-next"]')?.click();
      });
      await flushUi(2);
    }

    expect(host.querySelector('[data-testid="showdown-final"]')).not.toBeNull();
    const chart = host.querySelector('[data-testid="showdown-end-chart"]');
    expect(chart).not.toBeNull();
    expect(chart!.textContent).toContain("Chance of winning, card by card");
    expect(chart!.textContent).toContain("Maya");
    expect(chart!.textContent).toContain("Devon");
    expect(chart!.textContent).toContain("Pure Luck");
    expect(chart!.textContent).toContain("start");
    expect(chart!.textContent).toContain("card 5");
    expect(chart!.textContent).toContain("card 10");

    // Unsmoothed polylines: one per seat (Maya, Devon, Pure Luck), 11 points each (before card 1 + 10 cards), no Bezier paths.
    const polylines = Array.from(chart!.querySelectorAll("polyline"));
    expect(polylines).toHaveLength(3);
    expect(chart!.querySelectorAll("path")).toHaveLength(0);
    for (const line of polylines) {
      const points = (line.getAttribute("points") ?? "").trim().split(/\s+/);
      expect(points).toHaveLength(SHOWDOWN_CARDS + 1);
    }
    const dashed = polylines.filter((p) => p.getAttribute("stroke-dasharray") === "5 4");
    expect(dashed).toHaveLength(1);
  });
});
