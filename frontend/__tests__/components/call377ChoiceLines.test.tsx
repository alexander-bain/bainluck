/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot } from "react-dom/client";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let mockSearch = "morning=1";
const stableSearchParams = new URLSearchParams("morning=1");
const stableRouter = { push: jest.fn(), replace: jest.fn(), back: jest.fn() };
const stableAuthState = {
  secret: "test-secret",
  mode: "session" as const,
  email: "maya@example.com",
  displayName: "Maya",
  accessLevel: "owner" as const,
  clearSecret: jest.fn(),
};

jest.mock("next/navigation", () => ({
  useRouter: () => stableRouter,
  usePathname: () => "/grade",
  useSearchParams: () => (mockSearch === "morning=1" ? stableSearchParams : new URLSearchParams(mockSearch)),
}));

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

jest.mock("@/components/admin/AdminAuthProvider", () => ({
  __esModule: true,
  default: ({ children }: { children: React.ReactNode }) =>
    React.createElement(React.Fragment, null, children),
  useAdminAuth: () => stableAuthState,
}));

jest.mock("@/components/DiscoverCard", () => ({
  __esModule: true,
  default: () => React.createElement("div", { "data-testid": "mock-discover-card" }, "Mock Card"),
}));

jest.mock("@/app/grade/label/page", () => ({
  __esModule: true,
  default: () => React.createElement("div", null, "Mock Unified Inbox"),
}));

import GradePage from "@/app/grade/page";
import GradeContainersDeckPage from "@/app/grade/containers/page";
import GradeContainersV2Page from "@/app/grade/containers-v2/page";
import GradeSetsV2Page from "@/app/grade/sets-v2/page";
import GradeScoutPage from "@/app/grade/scout/page";

async function flushEffects() {
  for (let i = 0; i < 10; i++) {
    await act(async () => {
      await Promise.resolve();
    });
  }
}

function renderComponent(el: React.ReactElement) {
  const container = document.createElement("div");
  document.body.appendChild(container);
  const root = createRoot(container);
  return {
    container,
    render: async () => {
      await act(async () => {
        root.render(el);
      });
      await flushEffects();
    },
    unmount: () => {
      act(() => {
        root.unmount();
      });
      container.remove();
    },
  };
}

function assertButtonHasLine(container: HTMLElement, title: string, line: string) {
  const buttons = Array.from(container.querySelectorAll("button"));
  const match = buttons.find((b) => {
    const spans = Array.from(b.querySelectorAll("span"));
    return spans.some((s) => s.textContent?.trim() === title);
  });
  expect(match).toBeTruthy();
  expect(match!.textContent).toContain(line);
}

describe("Call 377 item 6 choice descriptions", () => {
  const origFetch = global.fetch;

  beforeEach(() => {
    localStorage.clear();
    mockSearch = "morning=1";
  });

  afterEach(() => {
    global.fetch = origFetch;
    jest.restoreAllMocks();
  });

  test("Morning (?morning=1) renders Shareable, Interesting, and Neither one-line meanings", async () => {
    const capturedAt = new Date().toISOString();
    global.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/admin/ranking/grade-deck")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            switch_on: true,
            slate_id: capturedAt.slice(0, 10),
            surface: "morning_opening",
            captured_at: capturedAt,
            ranker_version: "v1",
            items: [
              {
                position: 1,
                item_key: "ev:5001",
                title: "Meadowlark Cup Winner",
                probability: 0.62,
                card: { type: "event", data: {} },
              },
            ],
          }),
        } as Response;
      }
      if (url.includes("/api/admin/ranking/grades")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({ tally: [{ grader: "Maya", count: 0, today: 0 }] }),
        } as Response;
      }
      return { ok: true, status: 200, json: async () => ({}) } as Response;
    }) as unknown as typeof fetch;

    localStorage.setItem("bainluck_grader_name", "Maya");
    window.history.replaceState(null, "", "/grade?morning=1");
    const view = renderComponent(React.createElement(GradePage));
    await view.render();

    const startBtn = Array.from(view.container.querySelectorAll("button")).find(
      (b) => b.textContent?.trim() === "Start",
    );
    expect(startBtn).toBeTruthy();
    await act(async () => {
      startBtn!.click();
    });
    await flushEffects();

    assertButtonHasLine(view.container, "Shareable", "You would send this to someone.");
    assertButtonHasLine(view.container, "Interesting", "You would stop and read it.");
    assertButtonHasLine(view.container, "Neither", "You would scroll past.");
    const card = view.container.querySelector('[data-testid="mock-discover-card"]');
    const firstBtn = Array.from(view.container.querySelectorAll("button")).find((b) =>
      b.textContent?.includes("Shareable"),
    );
    expect(card && firstBtn).toBeTruthy();
    expect(card!.compareDocumentPosition(firstBtn!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    view.unmount();
  });

  test("Containers, Containers v2, Sets v2, and Scout each show Call 373 Keep/Fix/Drop lines", async () => {
    global.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/containers/preview/kit-pages")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            status: "ready",
            deck_id: "kit-v2-test",
            snapshot_at: new Date().toISOString(),
            coverage_partial: false,
            pages: [
              {
                kit_page_version: 1,
                state: "preview",
                slug: "meadowlark-cup",
                family_fingerprint: "ffp-1",
                page_fingerprint: "pfp-1",
                title: "Meadowlark Cup",
                subtitle: "League leaders",
                kicker: "CHAMPIONSHIP",
                variants: ["hero"],
                sections: [],
              },
            ],
          }),
        } as Response;
      }
      if (url.includes("/api/admin/ranking/scout-deck")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            status: "ready",
            deck_date: new Date().toISOString().slice(0, 10),
            staged_count: 1,
            decoy_count: 1,
            total_count: 2,
            sealed_key_sha256: "sealed-sha",
            message: null,
            items: [
              {
                item_id: "scout-1",
                title: "Meadowlark Cup Semifinals",
                kicker: "WEEKLY",
                category: "Sports",
                summary: "Preview summary",
                look: "bars",
                member_count: 1,
                members: [
                  {
                    title: "Owls win",
                    leading_outcome: "Yes",
                    probability: 0.61,
                    change_24h: 0.02,
                    image_url: null,
                  },
                ],
              },
            ],
          }),
        } as Response;
      }
      if (url.includes("/api/admin/ranking-judgments")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({ judgments: [], count: 0 }),
        } as Response;
      }
      return { ok: true, status: 200, json: async () => ({}) } as Response;
    }) as unknown as typeof fetch;

    const pages: Array<[React.ComponentType, string]> = [
      [GradeContainersDeckPage, "img"],
      [GradeContainersV2Page, "h1, h2"],
      [GradeSetsV2Page, "article"],
      [GradeScoutPage, "article"],
    ];
    for (const [Comp, subjectSelector] of pages) {
      const view = renderComponent(React.createElement(Comp));
      await view.render();
      assertButtonHasLine(view.container, "Keep", "Good as it is.");
      assertButtonHasLine(
        view.container,
        "Fix",
        "Good subject, wrong words. Say what to change in the note.",
      );
      assertButtonHasLine(view.container, "Drop", "Wrong or broken. Not worth fixing.");

      // Phone height guard: graded subject renders above the answers panel so choices never push it off screen.
      const subject = view.container.querySelector(subjectSelector);
      const answers = view.container.querySelector('[data-testid="grade-answers-panel"]');
      expect(subject).not.toBeNull();
      expect(answers).not.toBeNull();
      const orderMask = subject!.compareDocumentPosition(answers!);
      expect(orderMask & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();

      view.unmount();
    }
  });

  test("Containers, Containers v2, Sets v2, and Scout scroll to top on answer, Next, and Prev", async () => {
    let scrollYValue = 0;
    Object.defineProperty(window, "scrollY", {
      configurable: true,
      get: () => scrollYValue,
      set: (val: number) => {
        scrollYValue = val;
      },
    });
    const scrollToSpy = jest.fn((xOrOpts?: number | ScrollToOptions, y?: number) => {
      if (typeof xOrOpts === "object" && xOrOpts !== null) {
        scrollYValue = xOrOpts.top ?? 0;
      } else {
        scrollYValue = typeof y === "number" ? y : 0;
      }
    });
    window.scrollTo = scrollToSpy as unknown as typeof window.scrollTo;

    global.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/containers/preview/kit-pages")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            status: "ready",
            deck_id: "kit-v2-test",
            snapshot_at: new Date().toISOString(),
            coverage_partial: false,
            pages: [
              {
                kit_page_version: 1,
                state: "preview",
                slug: "meadowlark-cup",
                family_fingerprint: "ffp-1",
                page_fingerprint: "pfp-1",
                title: "Meadowlark Cup",
                subtitle: "League leaders",
                kicker: "CHAMPIONSHIP",
                variants: ["hero"],
                sections: [],
              },
              {
                kit_page_version: 1,
                state: "preview",
                slug: "oakridge-classic",
                family_fingerprint: "ffp-2",
                page_fingerprint: "pfp-2",
                title: "Oakridge Classic",
                subtitle: "Standings",
                kicker: "CHAMPIONSHIP",
                variants: ["hero"],
                sections: [],
              },
            ],
          }),
        } as Response;
      }
      if (url.includes("/api/admin/ranking/scout-deck")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            status: "ready",
            deck_date: new Date().toISOString().slice(0, 10),
            staged_count: 1,
            decoy_count: 1,
            total_count: 2,
            sealed_key_sha256: "sealed-sha",
            message: null,
            items: [
              {
                item_id: "scout-1",
                title: "Meadowlark Cup Semifinals",
                kicker: "WEEKLY",
                category: "Sports",
                summary: "Preview summary",
                look: "bars",
                member_count: 1,
                members: [
                  {
                    title: "Owls win",
                    leading_outcome: "Yes",
                    probability: 0.61,
                    change_24h: 0.02,
                    image_url: null,
                  },
                ],
              },
              {
                item_id: "scout-2",
                title: "Oakridge Hawks Outlook",
                kicker: "WEEKLY",
                category: "Sports",
                summary: "Preview summary 2",
                look: "bars",
                member_count: 1,
                members: [
                  {
                    title: "Hawks advance",
                    leading_outcome: "Yes",
                    probability: 0.54,
                    change_24h: 0.01,
                    image_url: null,
                  },
                ],
              },
            ],
          }),
        } as Response;
      }
      if (url.includes("/api/admin/ranking-judgments")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({ judgments: [], count: 0 }),
        } as Response;
      }
      return { ok: true, status: 200, json: async () => ({}) } as Response;
    }) as unknown as typeof fetch;

    const pages: Array<[React.ComponentType, string, string]> = [
      [GradeContainersDeckPage, "Next →", "← Prev"],
      [GradeContainersV2Page, "Next →", "← Previous"],
      [GradeSetsV2Page, "Next →", "← Prev"],
      [GradeScoutPage, "Next →", "← Prev"],
    ];

    for (const [Comp, nextLabel, prevLabel] of pages) {
      scrollToSpy.mockClear();
      scrollYValue = 0;
      const view = renderComponent(React.createElement(Comp));
      await view.render();

      scrollYValue = 2700;
      const nextBtn = Array.from(view.container.querySelectorAll("button")).find((b) =>
        b.textContent?.includes(nextLabel),
      ) as HTMLButtonElement;
      expect(nextBtn).toBeTruthy();
      await act(async () => {
        nextBtn.click();
      });
      await flushEffects();
      expect(scrollToSpy).toHaveBeenCalledWith(0, 0);
      expect(window.scrollY).toBe(0);

      scrollToSpy.mockClear();
      scrollYValue = 2700;
      const prevBtn = Array.from(view.container.querySelectorAll("button")).find((b) =>
        b.textContent?.includes(prevLabel),
      ) as HTMLButtonElement;
      expect(prevBtn).toBeTruthy();
      await act(async () => {
        prevBtn.click();
      });
      await flushEffects();
      expect(scrollToSpy).toHaveBeenCalledWith(0, 0);
      expect(window.scrollY).toBe(0);

      scrollToSpy.mockClear();
      scrollYValue = 2700;
      const keepBtn = Array.from(view.container.querySelectorAll("button")).find((b) =>
        Array.from(b.querySelectorAll("span")).some((s) => s.textContent?.trim() === "Keep"),
      ) as HTMLButtonElement;
      expect(keepBtn).toBeTruthy();
      await act(async () => {
        keepBtn.click();
      });
      await flushEffects();
      expect(scrollToSpy).toHaveBeenCalledWith(0, 0);
      expect(window.scrollY).toBe(0);

      view.unmount();
    }
  });
});
