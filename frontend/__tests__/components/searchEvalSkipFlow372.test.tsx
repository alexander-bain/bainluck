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
                  { card_id: "bad-2", kind: "market", id: 2, title: "T.B.D." },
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

  test("Checker #15931: ignores N/C/U/S shortcuts while empty-search note panel is open even when Save button is focused", async () => {
    const submittedBodies: Array<Record<string, unknown>> = [];
    global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/admin/ranking/search-eval/grade")) {
        submittedBodies.push(JSON.parse(String(init?.body ?? "{}")) as Record<string, unknown>);
        return {
          ok: true,
          status: 200,
          json: async () => ({ status: "ok", item_key: "910", answer: "something_should_have_come_up" }),
        } as Response;
      }
      if (url.includes("/api/admin/ranking/search-eval")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            slate_id: "search-first-200-v1",
            pass_day_pt: "2025-12-13",
            total: 200,
            graded: 199,
            items: [
              {
                item_key: "910",
                draw_index: 200,
                group: "zero_result_single",
                count_band: "0",
                query: "meadowlark spring scrimmage",
                cards: [],
              },
            ],
          }),
        } as Response;
      }
      return { ok: true, status: 200, json: async () => ({}) } as Response;
    }) as jest.Mock;

    const container = document.createElement("div");
    document.body.appendChild(container);
    const root = createRoot(container);
    await act(async () => {
      root.render(<GradeSearchPage />);
    });
    await flushEffects();

    expect(container.textContent).toContain("99%");
    expect(container.textContent).not.toContain("100%");

    const openNoteBtn = container.querySelector('[data-testid="search-eval-something-fit"]') as HTMLButtonElement | null;
    expect(openNoteBtn).not.toBeNull();
    await act(async () => {
      openNoteBtn?.click();
    });
    await flushEffects();

    const noteInput = container.querySelector("#search-eval-missing-note") as HTMLInputElement;
    const saveBtn = container.querySelector('[data-testid="search-eval-something-fit-save"]') as HTMLButtonElement;
    expect(noteInput).not.toBeNull();
    expect(saveBtn).not.toBeNull();

    await act(async () => {
      const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set;
      setter?.call(noteInput, "Owls game was missing");
      noteInput.dispatchEvent(new Event("input", { bubbles: true }));
    });

    // Focus moves out of the text input onto Save; N/C/U/S must do nothing while the panel is open.
    await act(async () => {
      saveBtn.focus();
      for (const key of ["n", "N", "c", "C", "u", "U", "s", "S"]) {
        saveBtn.dispatchEvent(new KeyboardEvent("keydown", { key, bubbles: true }));
      }
    });
    await flushEffects();
    expect(submittedBodies).toHaveLength(0);
    expect(container.querySelector('[data-testid="search-eval-something-fit-panel"]')).not.toBeNull();

    // Clicking Save submits something_should_have_come_up with the typed note.
    await act(async () => {
      saveBtn.click();
    });
    await flushEffects();
    expect(submittedBodies).toEqual([
      {
        item_key: "910",
        answer: "something_should_have_come_up",
        chosen_card_id: null,
        note: "Owls game was missing",
      },
    ]);

    await act(async () => {
      root.unmount();
    });
    container.remove();
  });

  test("Checker #15931 follow-up: empty-search note prompt says optional and a blank note still saves", async () => {
    const submittedBodies: Array<Record<string, unknown>> = [];

    global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = (init?.method ?? "GET").toUpperCase();
      if (url.includes("/api/admin/ranking/search-eval/grade") && method === "POST") {
        submittedBodies.push(JSON.parse(String(init?.body ?? "{}")));
        return {
          ok: true,
          status: 200,
          json: async () => ({
            ok: true,
            item_key: "911",
            answer: "something_should_have_come_up",
            graded_count: 1,
            total: 200,
          }),
        } as Response;
      }
      if (url.includes("/api/admin/ranking/search-eval")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            total: 200,
            graded: 0,
            pass_day_pt: "2026-12-16",
            items: [
              {
                item_key: "911",
                draw_index: 1,
                group: "zero_result_single",
                count_band: "0",
                query: "meadowlark spring scrimmage",
                cards: [],
              },
            ],
          }),
        } as Response;
      }
      return { ok: true, status: 200, json: async () => ({}) } as Response;
    }) as jest.Mock;

    const container = document.createElement("div");
    document.body.appendChild(container);
    const root = createRoot(container);
    await act(async () => {
      root.render(<GradeSearchPage />);
    });
    await flushEffects();

    const openNoteBtn = container.querySelector('[data-testid="search-eval-something-fit"]') as HTMLButtonElement | null;
    expect(openNoteBtn).not.toBeNull();
    await act(async () => {
      openNoteBtn?.click();
    });
    await flushEffects();

    const notePanel = container.querySelector('[data-testid="search-eval-something-fit-panel"]');
    const noteInput = container.querySelector("#search-eval-missing-note") as HTMLInputElement;
    const saveBtn = container.querySelector('[data-testid="search-eval-something-fit-save"]') as HTMLButtonElement;
    expect(notePanel?.textContent).toMatch(/What should have come up\?\s*\(optional\)/i);
    expect(noteInput.placeholder).toMatch(/optional/i);
    expect(noteInput.value).toBe("");
    expect(saveBtn.disabled).toBe(false);

    await act(async () => {
      saveBtn.click();
    });
    await flushEffects();

    expect(submittedBodies).toEqual([
      {
        item_key: "911",
        answer: "something_should_have_come_up",
        chosen_card_id: null,
      },
    ]);

    await act(async () => {
      root.unmount();
    });
    container.remove();
  });
});
