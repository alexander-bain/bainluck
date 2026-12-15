/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot } from "react-dom/client";

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

jest.mock("@/lib/discoverInteractions", () => ({
  setDiscoverLearningGate: jest.fn(),
}));

jest.mock("@/components/admin/AdminAuthProvider", () => ({
  __esModule: true,
  default: ({ children }: { children: React.ReactNode }) =>
    React.createElement(React.Fragment, null, children),
  useAdminAuth: () => ({
    secret: "tok-owner",
    mode: "account",
    email: "owner@example.com",
    displayName: "Maya",
    accessLevel: "owner",
    clearSecret: jest.fn(),
  }),
}));

import GradeSearchPage from "@/app/grade/search/page";
import { NO_CARDS_FOUND_COPY, REFUSED_CARDS_COPY } from "@/lib/searchEval";

async function flushEffects() {
  for (let i = 0; i < 6; i += 1) {
    await act(async () => {
      await Promise.resolve();
    });
  }
}

describe("Call 372: /grade/search end-to-end skip-to-end with withheld items", () => {
  const originalFetch = global.fetch;

  beforeEach(() => {
    (globalThis as unknown as { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT =
      true;
  });

  afterEach(() => {
    global.fetch = originalFetch;
  });

  test("skipping last withheld-cards item unlocks Totals with withheld end screen instead of All caught up", async () => {
    const fetchCalls: string[] = [];
    global.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      fetchCalls.push(url);
      if (url.includes("/api/admin/ranking/search-eval/scores")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            slate_id: "search-first-200-v1",
            include_held_back: false,
            weighted_headline: {
              right_first: 16,
              wrong_first: 1,
              nothing_shown_something_fit: 1,
              nothing_shown_nothing_fit: 0,
              unclear: 0,
              not_judged: 0,
              total_weight: 18,
            },
            per_group: {},
          }),
        } as Response;
      }
      if (url.includes("/api/admin/ranking/search-eval")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            total: 20,
            graded: 18,
            pass_day_pt: "2025-06-15",
            items: [
              {
                item_key: "bad-q",
                draw_index: 1,
                group: "top_20",
                count_band: "1-5",
                query: "<skipped>",
                cards: [],
              },
              {
                item_key: "19",
                draw_index: 2,
                group: "long_tail",
                count_band: "1-5",
                query: "crimson owls playoffs",
                cards: [
                  { card_id: "bad-1", kind: "market", id: 1, title: "<empty>" },
                  { card_id: "bad-2", kind: "market", id: 2, title: "Hockey Game <N/A>" },
                ],
              },
            ],
          }),
        } as Response;
      }
      return { ok: true, status: 200, json: async () => ({}) } as Response;
    }) as unknown as typeof fetch;

    const container = document.createElement("div");
    document.body.appendChild(container);
    const root = createRoot(container);
    await act(async () => {
      root.render(React.createElement(GradeSearchPage));
    });
    await flushEffects();

    expect(container.querySelector('[data-testid="search-eval-query"]')?.textContent).toBe(
      "crimson owls playoffs",
    );
    expect(container.querySelector('[data-testid="search-eval-refused-queries"]')?.textContent).toContain(
      "1 search was withheld",
    );
    expect(container.textContent).toContain(REFUSED_CARDS_COPY);
    expect(container.textContent).not.toContain(NO_CARDS_FOUND_COPY);
    expect(container.textContent).not.toContain("Nothing here fits");

    // Keyboard shortcuts (1, N, C) must not submit a grade while cards are withheld.
    await act(async () => {
      window.dispatchEvent(new KeyboardEvent("keydown", { key: "n" }));
      window.dispatchEvent(new KeyboardEvent("keydown", { key: "c" }));
      window.dispatchEvent(new KeyboardEvent("keydown", { key: "1" }));
    });
    await flushEffects();
    expect(fetchCalls.some((u) => u.includes("/grade"))).toBe(false);

    // Click "Next search" to skip the last withheld-cards item.
    const nextBtn = container.querySelector(
      '[data-testid="search-eval-skip-refused"]',
    ) as HTMLButtonElement | null;
    expect(nextBtn).not.toBeNull();
    await act(async () => {
      nextBtn?.click();
    });
    await flushEffects();

    const withheldEnd = container.querySelector('[data-testid="search-eval-withheld-complete"]');
    expect(withheldEnd).not.toBeNull();
    expect(container.textContent).toContain("Graded searches complete (2 withheld)");
    expect(container.textContent).toContain("Totals cover only the 18 graded searches.");
    expect(container.textContent).not.toContain("All caught up");
    expect(container.textContent).not.toContain(
      "Every search in this 200-search set has an answer saved.",
    );

    // "View totals" unlocks cleanly since all non-withheld searches are answered.
    const viewTotalsBtn = Array.from(container.querySelectorAll("button")).find((b) =>
      b.textContent?.includes("View totals"),
    );
    await act(async () => {
      viewTotalsBtn?.click();
    });
    await flushEffects();
    expect(fetchCalls.some((u) => u.includes("/api/admin/ranking/search-eval/scores"))).toBe(true);
    expect(container.querySelector('[data-testid="search-eval-totals"]')).not.toBeNull();
    expect(
      container.querySelector('[data-testid="search-eval-totals-withheld-note"]')?.textContent,
    ).toContain("Totals cover 18 graded searches (2 withheld with no usable words).");

    await act(async () => {
      root.unmount();
    });
    container.remove();
  });
});
