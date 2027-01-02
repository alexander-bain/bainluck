/**
 * @jest-environment jsdom
 */

import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { SWRConfig } from "swr";

jest.mock("@/hooks", () => ({
  usePageTracking: () => {},
  useScrollDepth: () => {},
  useEngagementTime: () => {},
}));
jest.mock("next/link", () => ({
  __esModule: true,
  default: ({ children, href, ...rest }: { children: React.ReactNode; href: unknown }) =>
    React.createElement("a", { href: String(href), ...rest }, children),
}));

import EvalsPage from "@/app/evals/page";
import { LIVE_SUMMARY_SOURCE } from "@/components/evals/useEvalsLiveSummary";
import type { EvalsLiveSummaryResponse } from "@/lib/api";
import { calibrationFixture } from "@/lib/evals/fixtures/calibration";
import { loadWatchers } from "@/lib/evals/watchers";

const STATIC_SPEED_SOURCE_HREF =
  "https://github.com/alexander-bain/bainluck/issues/14074#issuecomment-7996165510";
const STATIC_COVERAGE_SOURCE_HREF =
  "https://github.com/alexander-bain/bainluck/issues/14070#issuecomment-7349529917";
const STATIC_CARD_QUALITY_SOURCE_HREF =
  "https://github.com/alexander-bain/bainluck/issues/12619#issuecomment-7663966972";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let root: Root | null = null;
let host: HTMLElement | null = null;
let originalFetch: typeof global.fetch | undefined;

function jsonResponse(body: unknown, status = 200): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    statusText: status === 200 ? "OK" : "Not Found",
    headers: { get: (k: string) => (k.toLowerCase() === "content-type" ? "application/json" : null) },
    json: async () => body,
    text: async () => JSON.stringify(body),
  } as unknown as Response;
}

function stubHttpFetch(liveSummaryResponder: () => Response) {
  global.fetch = jest.fn(async (input: RequestInfo | URL) => {
    const url = typeof input === "string" ? input : input instanceof URL ? input.toString() : input.url;
    if (url.includes("/api/evals/live-summary")) {
      return liveSummaryResponder();
    }
    if (url.includes("/api/calibration")) {
      return jsonResponse(calibrationFixture(), 200);
    }
    return jsonResponse({ detail: "Not found" }, 404);
  }) as unknown as typeof global.fetch;
}

async function mountUnmockedPage(): Promise<HTMLElement> {
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
  await act(async () => {
    root?.render(
      <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
        <EvalsPage />
      </SWRConfig>
    );
  });
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 20));
  });
  return host;
}

beforeEach(() => {
  originalFetch = global.fetch;
  jest.useFakeTimers({
    now: new Date("2024-07-15T19:00:00Z"),
    doNotFake: [
      "nextTick",
      "queueMicrotask",
      "setImmediate",
      "clearImmediate",
      "setTimeout",
      "clearTimeout",
      "setInterval",
      "clearInterval",
      "requestAnimationFrame",
      "cancelAnimationFrame",
      "requestIdleCallback",
      "cancelIdleCallback",
      "performance",
      "hrtime",
    ],
  });
});

afterEach(async () => {
  await act(async () => root?.unmount());
  host?.remove();
  root = null;
  host = null;
  jest.useRealTimers();
  if (originalFetch) {
    global.fetch = originalFetch;
  }
});

describe("Unmocked GET /api/evals/live-summary reader-to-UI contract (#14083 / #17039)", () => {
  const watchersBase = loadWatchers();

  it("flows a full live HTTP 200 payload through real fetchEvalsLiveSummary -> hook -> TopScreen with dynamic week dates", async () => {
    // 2024-07-08T14:00:00Z = Jul 8, 7:00 AM PT (PDT); 2024-07-15T14:00:00Z = Jul 15, 7:00 AM PT
    const payload: EvalsLiveSummaryResponse = {
      as_of: "2024-07-15T18:30:00Z",
      watchers: {
        total: 12,
        working: 11,
        overdue: 1,
        stopped: 0,
        unknown: 0,
        items: [
          {
            id: "grid-sentinel-daily",
            state: "closed_fixed",
            run_at: "2024-07-15T18:10:00Z",
            receipt: {
              label: "Grid sentinel run",
              href: "https://github.com/alexander-bain/bainluck/issues/14083",
            },
            issues: [],
            closed: [99999],
          },
        ],
      },
      speed: {
        seven_day: {
          share_pct: 1.4,
          over_two_sec: 140,
          reads: 10000,
          max_day_share_pct: 2.3,
          window_start: "2024-07-08T14:00:00Z",
          window_end: "2024-07-15T14:00:00Z",
        },
        discover: { share_pct: 0.9 },
        search: { share_pct: 0.3 },
        related_markets: { share_pct: 1.8 },
      },
      coverage: {
        shown: 320,
        listed: 325,
        held: 325,
        games: 14,
        as_of: "2024-07-15T18:20:00Z",
      },
      card_quality: {
        as_of: "2024-07-15T18:00:00Z",
        writer: { thumbs_up_pct: 92.4, thumbs_up: 462, ratings: 500 },
        scheduled: { thumbs_up_pct: 88.0, thumbs_up: 220, ratings: 250 },
      },
    };
    stubHttpFetch(() => jsonResponse(payload, 200));

    const page = await mountUnmockedPage();

    const coverageRow = page.querySelector('[data-evals-program-row="at-least-once"]');
    expect(coverageRow?.getAttribute("data-truth-scope")).toBe("live");
    expect(coverageRow?.textContent).toContain("320 of 325");
    expect(
      coverageRow?.querySelector('[data-evals-figure][data-as-of="2024-07-15T18:20:00Z"]')?.getAttribute("data-source"),
    ).toBe(LIVE_SUMMARY_SOURCE.href);

    const speedRow = page.querySelector('[data-evals-program-row="pages-open-fast"]');
    expect(speedRow?.getAttribute("data-truth-scope")).toBe("live");
    expect(speedRow?.querySelector("[data-truth-chip]")?.getAttribute("data-truth")).toBe("live");
    const times = Array.from(speedRow?.querySelectorAll("time") ?? []).map((el) => el.textContent);
    expect(times).toEqual(["Jul 8, 7:00 AM PT", "Jul 15, 7:00 AM PT"]);
    expect(speedRow?.textContent).not.toContain("Dec 16, 5:48 AM PT");
    expect(speedRow?.textContent).not.toContain("Dec 23, 5:48 AM PT");

    const cardRow = page.querySelector('[data-evals-program-row="card-quality"]');
    expect(cardRow?.getAttribute("data-truth-scope")).toBe("live");
    expect(cardRow?.textContent).toContain("92.4%");
    expect(cardRow?.textContent).toContain("88.0%");

    const codeRow = page.querySelector('[data-evals-program-row="code-checks"]');
    expect(codeRow?.textContent).toContain("11 of 12 site watchers working");
    expect(codeRow?.textContent).toContain("(1 overdue)");
    expect(codeRow?.textContent).toContain("12 reporting");

    // Watcher list inside the record fold receives the merged item verdict.
    const mergedRow = page.querySelector('[data-watcher-id="grid-sentinel-daily"]');
    if (mergedRow) {
      expect(mergedRow.getAttribute("data-watcher-state")).toBe("closed_fixed");
    }
  });

  it("keeps original static fallback source and date when fresh as_of arrives with speed: { seven_day: null }", async () => {
    const partialPayload: EvalsLiveSummaryResponse = {
      as_of: "2024-07-15T18:30:00Z",
      speed: { seven_day: null },
      coverage: null,
      card_quality: null,
      watchers: null,
    };
    stubHttpFetch(() => jsonResponse(partialPayload, 200));

    const page = await mountUnmockedPage();

    const speedRow = page.querySelector('[data-evals-program-row="pages-open-fast"]');
    expect(speedRow?.getAttribute("data-truth-scope")).toBe("last_run");
    const speedChip = speedRow?.querySelector("[data-truth-chip]");
    expect(speedChip?.getAttribute("data-truth")).toBe("last_run");
    expect(speedChip?.textContent).toContain("LAST RUN · DEC 23");
    expect(speedRow?.querySelectorAll('[data-truth="live"]').length).toBe(0);

    const speedFigures = Array.from(speedRow?.querySelectorAll("[data-evals-figure]") ?? []);
    expect(speedFigures.length).toBeGreaterThanOrEqual(7);
    for (const fig of speedFigures) {
      expect(fig.getAttribute("data-truth")).toBe("last_run");
      expect(fig.getAttribute("data-as-of")).not.toBe(partialPayload.as_of);
      expect(fig.getAttribute("data-source")).toBe(STATIC_SPEED_SOURCE_HREF);
    }
    const times = Array.from(speedRow?.querySelectorAll("time") ?? []).map((el) => el.textContent);
    expect(times).toEqual(["Dec 16, 5:48 AM PT", "Dec 23, 5:48 AM PT"]);

    const coverageRow = page.querySelector('[data-evals-program-row="at-least-once"]');
    expect(coverageRow?.getAttribute("data-truth-scope")).toBe("last_run");
    expect(coverageRow?.querySelector("[data-evals-figure]")?.getAttribute("data-source")).toBe(
      STATIC_COVERAGE_SOURCE_HREF,
    );
    expect(coverageRow?.querySelector("[data-truth-chip]")?.textContent).toContain("LAST RUN · DEC 2");

    const cardRow = page.querySelector('[data-evals-program-row="card-quality"]');
    expect(cardRow?.getAttribute("data-truth-scope")).toBe("last_run");
    expect(cardRow?.querySelector("[data-evals-figure]")?.getAttribute("data-source")).toBe(
      STATIC_CARD_QUALITY_SOURCE_HREF,
    );
    expect(cardRow?.querySelector("[data-truth-chip]")?.textContent).toContain("LAST RUN · DEC 12");

    const codeRow = page.querySelector('[data-evals-program-row="code-checks"]');
    if (watchersBase) {
      const watchScope = codeRow?.querySelectorAll("[data-truth-scope]")[1];
      expect(watchScope?.getAttribute("data-truth-scope")).toBe("reviewed");
    }
  });

  it("isolates live vs fallback truth per sub-figure when only discover speed is populated", async () => {
    const mixedPayload: EvalsLiveSummaryResponse = {
      as_of: "2024-07-15T18:30:00Z",
      speed: {
        seven_day: null,
        discover: { share_pct: 1.1 },
        search: null,
        related_markets: null,
      },
    };
    stubHttpFetch(() => jsonResponse(mixedPayload, 200));

    const page = await mountUnmockedPage();
    const speedRow = page.querySelector('[data-evals-program-row="pages-open-fast"]');
    // No blanket LIVE scope over mixed live + static figures.
    expect(speedRow?.getAttribute("data-truth-scope")).toBeNull();

    const discoverFig = speedRow?.querySelector('[data-evals-figure][data-value="1.1"]');
    expect(discoverFig?.getAttribute("data-truth")).toBe("live");
    expect(discoverFig?.getAttribute("data-as-of")).toBe("2024-07-15T18:30:00Z");
    expect(discoverFig?.getAttribute("data-source")).toBe(LIVE_SUMMARY_SOURCE.href);

    const sevenDayFig = speedRow?.querySelector('[data-evals-figure][data-value="3.6"]');
    expect(sevenDayFig?.getAttribute("data-truth")).toBe("last_run");
    expect(sevenDayFig?.getAttribute("data-as-of")).not.toBe(mixedPayload.as_of);
    expect(sevenDayFig?.getAttribute("data-source")).toBe(STATIC_SPEED_SOURCE_HREF);

    const searchFig = speedRow?.querySelector('[data-evals-figure][data-value="0.7"]');
    expect(searchFig?.getAttribute("data-truth")).toBe("last_run");
    expect(searchFig?.getAttribute("data-source")).toBe(STATIC_SPEED_SOURCE_HREF);

    const relatedFig = speedRow?.querySelector('[data-evals-figure][data-value="22.6"]');
    expect(relatedFig?.getAttribute("data-truth")).toBe("last_run");
    expect(relatedFig?.getAttribute("data-source")).toBe(STATIC_SPEED_SOURCE_HREF);
  });

  it("falls back cleanly to committed records on HTTP 404", async () => {
    stubHttpFetch(() => jsonResponse({ detail: "Not found" }, 404));

    const page = await mountUnmockedPage();
    // Calibration ("comes-true") comes from /api/calibration (200), while all 4 live-summary rows stay non-live.
    for (const rowId of ["at-least-once", "code-checks", "pages-open-fast", "card-quality"]) {
      const row = page.querySelector(`[data-evals-program-row="${rowId}"]`);
      expect(row?.querySelectorAll('[data-truth="live"]').length).toBe(0);
    }

    const speedRow = page.querySelector('[data-evals-program-row="pages-open-fast"]');
    expect(speedRow?.getAttribute("data-truth-scope")).toBe("last_run");
    expect(speedRow?.querySelector("[data-evals-figure]")?.getAttribute("data-source")).toBe(
      STATIC_SPEED_SOURCE_HREF,
    );
  });

  it("reconciles live execution health with items: [] (no stale alarms/verdicts) and matches #17038", async () => {
    // 1. All 12 recovered/healthy with items: [] (matches #17038 e447d00f78 wire format).
    const allHealthy: EvalsLiveSummaryResponse = {
      as_of: "2024-07-15T19:00:00Z",
      watchers: {
        total: 12,
        reporting: 12,
        working: 12,
        overdue: 0,
        stopped: 0,
        unknown: 0,
        execution_health: { working: 12, overdue: 0, stopped: 0, unknown: 0 },
        items: [],
      },
    };
    stubHttpFetch(() => jsonResponse(allHealthy, 200));

    const healthyPage = await mountUnmockedPage();
    const hHeader = healthyPage.querySelector('[data-evals-top-card="watchers"]');
    const hCount = hHeader?.querySelector("[data-watchers-working]");
    expect(hCount?.getAttribute("data-watchers-working")).toBe("12");
    expect(hCount?.getAttribute("data-watchers-overdue")).toBe("0");
    expect(hCount?.getAttribute("data-watchers-reporting")).toBe("12");
    // Alarm dots reflect live 12/12 healthy, NOT the static file's 9 overdue / 3 unknown.
    expect(hHeader?.querySelectorAll('[data-watcher-dot="fixed"]')).toHaveLength(12);
    expect(hHeader?.querySelectorAll('[data-watcher-dot="overdue"]')).toHaveLength(0);
    expect(hHeader?.querySelectorAll('[data-watcher-dot="unknown"]')).toHaveLength(0);
    expect(hHeader?.textContent).toContain("completed its last run cleanly");
    expect(hHeader?.textContent).not.toContain("overdue");
    expect(hHeader?.textContent).not.toContain("found its problem fixed");
    expect(hHeader?.textContent).not.toContain("found problems and filed them");
    expect(hHeader?.querySelector("[data-watchers-history-note]")?.textContent).toContain(
      "Historical issue record is dated separately",
    );

    const hCodeRow = healthyPage.querySelector('[data-evals-program-row="code-checks"]');
    expect(hCodeRow?.textContent).toContain("12 of 12");
    expect(hCodeRow?.textContent).not.toContain("overdue");

    await act(async () => root?.unmount());
    host?.remove();

    // 2. 11 working / 1 overdue with items: [] (no issue evidence fabricated).
    const oneOverdue: EvalsLiveSummaryResponse = {
      as_of: "2024-07-15T19:00:00Z",
      watchers: {
        total: 12,
        reporting: 12,
        working: 11,
        overdue: 1,
        stopped: 0,
        unknown: 0,
        execution_health: { working: 11, overdue: 1, stopped: 0, unknown: 0 },
        items: [],
      },
    };
    stubHttpFetch(() => jsonResponse(oneOverdue, 200));

    const overduePage = await mountUnmockedPage();
    const oHeader = overduePage.querySelector('[data-evals-top-card="watchers"]');
    const oCount = oHeader?.querySelector("[data-watchers-working]");
    expect(oCount?.getAttribute("data-watchers-working")).toBe("11");
    expect(oCount?.getAttribute("data-watchers-overdue")).toBe("1");
    expect(oCount?.getAttribute("data-watchers-reporting")).toBe("12");
    expect(oHeader?.querySelectorAll('[data-watcher-dot="fixed"]')).toHaveLength(11);
    expect(oHeader?.querySelectorAll('[data-watcher-dot="overdue"]')).toHaveLength(1);
    expect(oHeader?.querySelectorAll('[data-watcher-dot="unknown"]')).toHaveLength(0);
    expect(oHeader?.textContent).toContain("1 overdue");
    expect(oHeader?.textContent).toContain("12 reporting");
    expect(oHeader?.textContent).not.toContain("found problems and filed them");
    expect(oHeader?.textContent).not.toContain("found its problem fixed");

    const oCodeRow = overduePage.querySelector('[data-evals-program-row="code-checks"]');
    expect(oCodeRow?.textContent).toContain("11 of 12");
    expect(oCodeRow?.textContent).toContain("1 overdue");
    expect(oCodeRow?.textContent).toContain("12 reporting");
  });

  it.each([
    {
      name: "writer rated, scheduled null (#17038 format)",
      writer: { thumbs_up_pct: 66.7, thumbs_up: 28, ratings: 42 },
      scheduled: null,
      ratedPct: "66.7%",
      unratedKey: "scheduled",
    },
    {
      name: "scheduled rated, writer null (#17038 format)",
      writer: null,
      scheduled: { thumbs_up_pct: 75.0, thumbs_up: 15, ratings: 20 },
      ratedPct: "75.0%",
      unratedKey: "writer",
    },
  ])("renders unrated in the same live window rather than 0.0% or Dec 12 saved rate ($name)", async ({ writer, scheduled, ratedPct, unratedKey }) => {
    const payload: EvalsLiveSummaryResponse = {
      as_of: "2024-07-15T19:00:00Z",
      card_quality: {
        as_of: "2024-07-15T18:50:00Z",
        writer,
        scheduled,
      },
    };
    stubHttpFetch(() => jsonResponse(payload, 200));

    const page = await mountUnmockedPage();
    const cardRow = page.querySelector('[data-evals-program-row="card-quality"]');
    expect(cardRow?.getAttribute("data-truth-scope")).toBe("live");
    expect(cardRow?.textContent).toContain(ratedPct);
    expect(cardRow?.textContent).not.toContain("0.0%");
    expect(cardRow?.textContent).not.toContain("DEC 12");
    const unrated = cardRow?.querySelector(`[data-card-quality-unrated="${unratedKey}"]`);
    expect(unrated?.textContent).toContain("unrated (0 ratings)");
  });
});
