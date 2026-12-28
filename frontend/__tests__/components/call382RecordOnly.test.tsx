/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot } from "react-dom/client";

jest.mock("next/navigation", () => ({
  useRouter: () => ({ push: jest.fn(), replace: jest.fn(), back: jest.fn() }),
  usePathname: () => "/grade/label",
  useSearchParams: () => new URLSearchParams(),
}));

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

let mockAuthState: {
  secret: string;
  mode: "secret" | "account";
  email: string | null;
  displayName: string | null;
  accessLevel: "reader" | "labeler" | "admin" | "owner" | null;
  clearSecret: jest.Mock;
} = {
  secret: "tok-admin",
  mode: "account",
  email: "admin@example.com",
  displayName: "Devon",
  accessLevel: "admin",
  clearSecret: jest.fn(),
};

jest.mock("@/components/admin/AdminAuthProvider", () => ({
  __esModule: true,
  default: ({ children }: { children: React.ReactNode }) =>
    React.createElement(React.Fragment, null, children),
  useAdminAuth: () => mockAuthState,
}));

jest.mock("@/components/AuthProvider", () => ({
  __esModule: true,
  useOptionalAuthContext: () => null,
}));

import UnifiedLabelPage from "@/app/grade/label/page";


async function flushEffects() {
  for (let i = 0; i < 6; i++) {
    await act(async () => {
      await Promise.resolve();
    });
  }
}

const jsonRes = (body: unknown, ok = true, status = 200) =>
  ({
    ok,
    status,
    json: async () => body,
    text: async () => JSON.stringify(body),
  }) as unknown as Response;

describe("Call 382 item 1 (#14562): record-only sets sit apart between Waiting and Finished", () => {
  const originalFetch = global.fetch;

  beforeAll(() => {
    (globalThis as unknown as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
    window.scrollTo = jest.fn();
  });

  beforeEach(() => {
    window.localStorage.clear();
    jest.restoreAllMocks();
    mockAuthState = {
      secret: "tok-admin",
      mode: "account",
      email: "admin@example.com",
      displayName: "Devon",
      accessLevel: "admin",
      clearSecret: jest.fn(),
    };
  });

  afterEach(() => {
    global.fetch = originalFetch;
  });

  test("lists the active record-only sets under 'Nothing reads these yet' with Open badges while Waiting says 'Nothing waiting right now.'", async () => {
    global.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/admin/ranking/label/batches")) {
        return jsonRes({
          grader: "Devon",
          inbox_order: ["daily_top_n", "containers-v2", "game-nuggets"].map(
            (id, index) => ({ id, place: index + 1, start_here: false, record_only: index > 0 }),
          ),
          batches: [
            {
              batch_id: "daily_top_n",
              surface: "label_claim",
              question_kind: "claim_truth",
              title: "Daily Discover",
              short_label: "Daily Discover",
              intro: "Daily top items",
              example_count: 0,
              total_items: 10,
              completed_count: 10,
            },
          ],
        });
      }
      if (url.includes("/api/admin/ranking/grade-deck")) {
        return jsonRes({ switch_on: false, items: [] });
      }
      if (url.includes("/api/admin/ranking/pair")) {
        return jsonRes({ left: [], right: [] });
      }
      if (url.includes("/api/admin/ranking/grouping-deck")) {
        return jsonRes({ items: [] });
      }
      if (url.includes("/api/admin/ranking/scout-deck")) {
        return jsonRes({ items: [] });
      }
      if (url.includes("/api/admin/ranking/size-pairs")) {
        return jsonRes({ pass_threshold: 10, graded_ids: [], pairs: [] });
      }
      if (url.includes("surface=grade_sets_v2_deck")) {
        return jsonRes(
          Array.from({ length: 40 }, (_, i) => ({
            market_name: `Sets v2 card ${i + 1}`,
          })),
        );
      }
      if (url.includes("/api/containers/preview/kit-pages")) {
        return jsonRes({
          status: "ready",
          deck_id: "kit-v2-test",
          pages: [{ slug: "a", title: "A", kicker: "K", variants: [] }],
        });
      }
      if (url.includes("/api/admin/ranking/game-nuggets/deck")) {
        return jsonRes({
          slate_id: "s1",
          games: [{ event_id: 1, home_team: "Owls", away_team: "Stags", nugget_count: 5, graded_count: 0 }],
          summary: { graded_count: 0 },
        });
      }
      if (url.includes("/api/admin/ranking/screen-grades")) {
        return jsonRes({ week: "2026-w50", screens: [] });
      }
      if (url.includes("/api/admin/ranking/screens")) {
        return jsonRes({ week: "2026-w50", screens: [{ n: 1, image: "/a.png" }] });
      }
      if (url.includes("surface=grade_containers_v2")) return jsonRes([]);
      if (url.includes("surface=grade_containers_deck")) return jsonRes([]);
      if (url.includes("surface=grade_forms_deck")) return jsonRes([]);
      return jsonRes({}, false, 404);
    }) as unknown as typeof fetch;

    const container = document.createElement("div");
    document.body.appendChild(container);
    const root = createRoot(container);
    await act(async () => {
      root.render(React.createElement(UnifiedLabelPage));
    });
    await flushEffects();

    const waitingEl = container.querySelector('[data-testid="label-inbox-waiting"]');
    const finishedEl = container.querySelector('[data-testid="label-inbox-finished"]');
    const recordOnlyEl = container.querySelector('[data-testid="label-inbox-record-only"]');

    expect(waitingEl?.textContent).toContain("Nothing waiting right now.");
    expect(finishedEl?.textContent).toContain("Daily Discover");
    expect(recordOnlyEl).not.toBeNull();
    const past = recordOnlyEl?.closest("details");
    expect(past).toBeTruthy();
    expect(past?.open).toBe(false);
    expect(finishedEl?.closest("details")).toBe(past);
    expect(waitingEl?.closest("details")).toBeNull();
    past?.querySelector("summary")?.click();
    expect(past?.open).toBe(true);
    const chosen = finishedEl?.querySelector("button") as HTMLButtonElement;
    const action = container.querySelector("[data-summary-for]") as HTMLButtonElement;
    expect(action.textContent).toBe("View summaryDaily Discover");
    action.scrollIntoView = jest.fn();
    for (const count of [1, 2]) {
      chosen.focus();
      await act(async () => { chosen.click(); });
      await act(async () => { await new Promise(resolve => requestAnimationFrame(resolve)); });
      expect(document.activeElement).toBe(action);
      expect(action.dataset.summaryFor).toBe("daily_top_n");
      expect(action.scrollIntoView).toHaveBeenCalledTimes(count);
      expect(action.scrollIntoView).toHaveBeenCalledWith({ block: "center" });
    }
    expect(container.textContent).toContain("Nothing reads these yet");

    expect(container.textContent).not.toContain("Start here");
    const html = container.innerHTML;
    expect(html.indexOf("label-inbox-waiting")).toBeLessThan(html.indexOf("label-inbox-record-only"));
    expect(html.indexOf("label-inbox-record-only")).toBeLessThan(html.indexOf("label-inbox-finished"));

    const expectedRoutes: Record<string, string> = {
      "containers-v2": "/grade/containers-v2",
      "game-nuggets": "/grade/game-nuggets",
    };

    expect(recordOnlyEl?.textContent).toContain("Collections v2");
    expect(recordOnlyEl?.textContent).toContain("Game nuggets");
    expect(recordOnlyEl?.textContent).not.toContain("Container");

    for (const [id, href] of Object.entries(expectedRoutes)) {
      expect(waitingEl?.querySelector(`[data-testid="label-inbox-other-${id}"]`)).toBeNull();
      expect(finishedEl?.querySelector(`[data-testid="label-inbox-other-${id}"]`)).toBeNull();
      const row = recordOnlyEl?.querySelector(`[data-testid="label-inbox-other-${id}"]`);
      expect(row?.getAttribute("href")).toBe(href);
      expect(row?.textContent).toContain("Open");
      expect(row?.textContent).not.toContain("left");
    }

    await act(async () => {
      root.unmount();
    });
    container.remove();
  });

  test("errors from record-only probes never increment the waiting probe error banner", async () => {
    global.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/admin/ranking/label/batches")) {
        return jsonRes({ grader: "Devon", batches: [] });
      }
      if (url.includes("/api/containers/preview/kit-pages")) {
        return jsonRes({ detail: "boom" }, false, 500);
      }
      if (url.includes("/api/admin/ranking/game-nuggets/deck")) {
        return jsonRes({ detail: "boom" }, false, 500);
      }
      if (url.includes("/api/admin/ranking/screens")) {
        return jsonRes({ detail: "boom" }, false, 500);
      }
      if (url.includes("surface=grade_containers_deck") || url.includes("surface=grade_forms_deck")) {
        return jsonRes({ detail: "boom" }, false, 500);
      }
      if (url.includes("/api/admin/ranking/grade-deck")) {
        return jsonRes({ switch_on: false, items: [] });
      }
      if (url.includes("/api/admin/ranking/pair")) {
        return jsonRes({ left: [], right: [] });
      }
      if (url.includes("/api/admin/ranking/grouping-deck")) {
        return jsonRes({ items: [] });
      }
      if (url.includes("/api/admin/ranking/scout-deck")) {
        return jsonRes({ items: [] });
      }
      if (url.includes("/api/admin/ranking/size-pairs")) {
        return jsonRes({ pass_threshold: 10, graded_ids: [], pairs: [] });
      }
      if (url.includes("surface=grade_sets_v2_deck")) {
        return jsonRes(
          Array.from({ length: 40 }, (_, i) => ({
            market_name: `Sets v2 card ${i + 1}`,
          })),
        );
      }
      return jsonRes({}, false, 404);
    }) as unknown as typeof fetch;

    const container = document.createElement("div");
    document.body.appendChild(container);
    const root = createRoot(container);
    await act(async () => {
      root.render(React.createElement(UnifiedLabelPage));
    });
    await flushEffects();

    expect(container.querySelector('[data-testid="label-inbox-probe-error"]')).toBeNull();
    expect(container.querySelector('[data-testid="label-inbox-waiting"]')?.textContent).toContain(
      "Nothing waiting right now.",
    );

    await act(async () => {
      root.unmount();
    });
    container.remove();
  });
});
