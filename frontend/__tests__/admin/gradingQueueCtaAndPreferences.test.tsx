/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { SWRConfig } from "swr";

jest.mock("@/components/admin/AdminAuthProvider", () => ({
  useAdminAuth: () => ({ secret: "owner-token" }),
}));

jest.mock("@/components/admin/PickResults", () => () => (
  <div data-testid="pick-results-stub">PickResults</div>
));

import CoverageView from "@/app/admin/_views/CoverageView";
import { accessLevelMeets, type AdminAccessLevel } from "@/lib/adminAccountSession";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let host: HTMLDivElement;
let root: Root;

const settle = async () => {
  for (let i = 0; i < 6; i += 1) {
    await act(async () => new Promise((r) => setTimeout(r, 0)));
  }
};

function mockFetch(batches: unknown[]) {
  global.fetch = jest.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    if (url.includes("/api/admin/ranking/label/batches")) {
      return {
        ok: true,
        status: 200,
        json: async () => ({ batches }),
      } as Response;
    }
    return {
      ok: true,
      status: 200,
      json: async () => ({
        window: "all",
        total_reviewed: 200,
        by_stratum: [],
        by_verdict: { love: 10, fine: 20, bad: 5, kill: 2, skip: 1 },
        by_category: {},
        reviewer_progress: [],
        queue_health: [
          {
            stratum: "top_feed_like",
            total_candidates: 200,
            reviewed: 14,
            unreviewed: 186,
            exhausted: false,
          },
        ],
        insufficient_strata: ["discover_round"],
        generated_at: "2026-12-24T21:00:00Z",
      }),
    } as Response;
  });
}

async function renderCoverage() {
  await act(async () => {
    root.render(
      <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
        <CoverageView />
      </SWRConfig>,
    );
  });
  await settle();
}

beforeEach(() => {
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
});

afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
  jest.restoreAllMocks();
});

describe("CoverageView grading queue CTAs and retired diagnostics", () => {
  it("shows caught-up state with action links and collapses retired diagnostics", async () => {
    mockFetch([
      {
        batch_id: "label-drafts-done-1",
        title: "Wave 11",
        total_items: 50,
        completed_count: 50,
      },
    ]);
    await renderCoverage();

    const queue = host.querySelector('[data-testid="your-grading-queue"]');
    expect(queue).not.toBeNull();
    expect(queue?.textContent).toContain("All caught up");
    expect(queue?.textContent).toContain("You’re all caught up");
    expect(queue?.querySelector('a[href="/grade"]')).not.toBeNull();
    expect(queue?.querySelector('a[href="/admin/access"]')).not.toBeNull();
    expect(queue?.querySelector('a[href="/grade/label"]')).not.toBeNull();

    const details = host.querySelector('[data-testid="retired-feed-diagnostics"]') as HTMLDetailsElement | null;
    expect(details).not.toBeNull();
    expect(details?.open).toBe(false);
    expect(details?.textContent).toContain("retired tool");
  });

  it("shows unfinished assigned batches with remaining count and direct Grade now link", async () => {
    mockFetch([
      {
        batch_id: "label-drafts-w12-open",
        title: "Wave 12",
        total_items: 50,
        completed_count: 42,
      },
      {
        batch_id: "label-drafts-skip-unavailable",
        title: "Unavailable batch",
        total_items: 10,
        completed_count: 0,
        unavailable_reason: "empty",
      },
      {
        batch_id: "label-drafts-skip-record",
        title: "Record only",
        total_items: 20,
        completed_count: 0,
        record_only: true,
      },
    ]);
    await renderCoverage();

    const queue = host.querySelector('[data-testid="your-grading-queue"]');
    expect(queue?.textContent).toContain("1 batch waiting");
    expect(queue?.textContent).toContain("Wave 12");
    expect(queue?.textContent).toContain("8 left (42 of 50 done)");
    expect(queue?.textContent).not.toContain("Unavailable batch");
    expect(queue?.textContent).not.toContain("Record only");
    const cta = queue?.querySelector('a[href="/grade/label?batch=label-drafts-w12-open"]');
    expect(cta).not.toBeNull();
    expect(cta?.textContent).toContain("Grade now");
  });
});

describe("Preferences role shortcut gating", () => {
  const cases: Array<[AdminAccessLevel | null, boolean, boolean]> = [
    [null, false, false],
    ["reader", false, false],
    ["labeler", true, false],
    ["admin", true, true],
    ["owner", true, true],
  ];
  it.each(cases)(
    "level=%s => grade=%s admin=%s",
    (level, expectGrade, expectAdmin) => {
      expect(accessLevelMeets(level, "labeler")).toBe(expectGrade);
      expect(accessLevelMeets(level, "admin")).toBe(expectAdmin);
    },
  );
});
