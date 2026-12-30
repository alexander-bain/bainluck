/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

(globalThis as unknown as { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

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

let mockAuthState = {
  secret: "tok-owner",
  mode: "account" as const,
  email: "owner@example.com",
  displayName: "Alex",
  accessLevel: "owner" as "owner" | "admin" | "labeler",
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

jest.mock("@/lib/discoverInteractions", () => ({
  setDiscoverLearningGate: () => {},
}));

import UnifiedLabelPage from "@/app/grade/label/page";

function jsonRes(body: unknown, status = 200) {
  return {
    ok: status >= 200 && status < 300,
    status,
    headers: new Headers({ "content-type": "application/json" }),
    json: async () => body,
    text: async () => JSON.stringify(body),
  } as unknown as Response;
}

async function flush(rounds = 8) {
  for (let i = 0; i < rounds; i++) {
    await act(async () => {
      await Promise.resolve();
    });
  }
}

describe("Classic Inbox (/grade/label) owner archive flow for partial label-drafts-* batches", () => {
  let container: HTMLDivElement;
  let root: Root;
  const origFetch = globalThis.fetch;

  beforeEach(() => {
    mockAuthState = {
      secret: "tok-owner",
      mode: "account",
      email: "owner@example.com",
      displayName: "Alex",
      accessLevel: "owner",
      clearSecret: jest.fn(),
    };
    window.scrollTo = jest.fn();
    container = document.createElement("div");
    document.body.appendChild(container);
    root = createRoot(container);
  });

  afterEach(async () => {
    globalThis.fetch = origFetch;
    await act(async () => {
      root.unmount();
    });
    container.remove();
  });

  function makeBatches() {
    return [
      {
        batch_id: "label-drafts-old-partial",
        surface: "game_cards",
        question_kind: "keep_fix_drop",
        title: "Card drafts · old-partial",
        short_label: "Card drafts",
        intro: "Review drafts.",
        used_for: "Used for testing.",
        example_count: 0,
        total_items: 50,
        completed_count: 4,
      },
      {
        batch_id: "label-drafts-next-active",
        surface: "game_cards",
        question_kind: "keep_fix_drop",
        title: "Card drafts · next-active",
        short_label: "Card drafts",
        intro: "Review drafts.",
        used_for: "Used for testing.",
        example_count: 0,
        total_items: 50,
        completed_count: 0,
      },
      {
        batch_id: "label-drafts-already-done",
        surface: "game_cards",
        question_kind: "keep_fix_drop",
        title: "Card drafts · already-done",
        short_label: "Card drafts",
        intro: "Review drafts.",
        used_for: "Used for testing.",
        example_count: 0,
        total_items: 50,
        completed_count: 50,
      },
      {
        batch_id: "label-standard-batch",
        surface: "game_cards",
        question_kind: "keep_fix_drop",
        title: "Standard set",
        short_label: "Standard set",
        intro: "Review cards.",
        used_for: "Used for testing.",
        example_count: 0,
        total_items: 20,
        completed_count: 3,
      },
    ];
  }

  test("owner confirms 2-step archive on incomplete label-drafts- set with force=true and credentials include", async () => {
    let archived = false;
    const archiveCalls: Array<{ url: string; init?: RequestInit }> = [];

    globalThis.fetch = jest.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.includes("/api/admin/ranking/label/drafts/label-drafts-old-partial/archive")) {
        archiveCalls.push({ url, init });
        archived = true;
        return Promise.resolve(
          jsonRes({
            batch_id: "label-drafts-old-partial",
            archived: true,
            count: 50,
            saved_answers: 4,
            forced: true,
          }),
        );
      }
      if (url.includes("/api/admin/ranking/label/batches")) {
        const list = archived
          ? makeBatches().filter((b) => b.batch_id !== "label-drafts-old-partial")
          : makeBatches();
        return Promise.resolve(jsonRes({ grader: "user:1", batches: list }));
      }
      if (url.includes("/api/admin/ranking/search-eval")) {
        return Promise.resolve(jsonRes({ total: 0, graded: 0, items: [] }));
      }
      if (url.includes("/api/admin/ranking/label/progress")) {
        return Promise.resolve(
          jsonRes({
            personal: {
              label: "Personal",
              facts: { correct: 0, total: 0 },
              consistency: { correct: 0, total: 0 },
              pending: 0,
              held: 0,
              earnings: null,
              settlement_id: null,
              effects: [],
            },
            helpers: [],
          }),
        );
      }
      return Promise.resolve(jsonRes({}));
    }) as unknown as typeof fetch;

    await act(async () => {
      root.render(<UnifiedLabelPage />);
    });
    await flush();

    // Only incomplete label-drafts-* batches get Archive set (2 out of 4).
    const archiveBtns = Array.from(
      container.querySelectorAll('[data-testid="archive-draft-batch-btn"]'),
    ) as HTMLButtonElement[];
    expect(archiveBtns.map((b) => b.getAttribute("data-batch-id"))).toEqual([
      "label-drafts-old-partial",
      "label-drafts-next-active",
    ]);

    // Step 1: click Archive set on 4/50 old-partial -> partial-set copy (never "unused"), no POST yet.
    await act(async () => {
      archiveBtns[0].click();
    });
    const confirmBox = container.querySelector('[data-testid="archive-draft-batch-confirm"]');
    expect(confirmBox).not.toBeNull();
    expect(confirmBox?.textContent).toContain(
      "Archive this partly answered set? Your 4 saved answers stay preserved.",
    );
    expect(confirmBox?.textContent?.toLowerCase()).not.toContain("unused");
    expect(archiveCalls).toHaveLength(0);

    // Cancel closes inline confirmation without calling API.
    await act(async () => {
      (container.querySelector('[data-testid="archive-draft-batch-cancel-btn"]') as HTMLButtonElement).click();
    });
    expect(container.querySelector('[data-testid="archive-draft-batch-confirm"]')).toBeNull();
    expect(archiveCalls).toHaveLength(0);

    // 0/50 unanswered confirmation copy.
    await act(async () => {
      (container.querySelector('[data-testid="archive-draft-batch-btn"][data-batch-id="label-drafts-next-active"]') as HTMLButtonElement).click();
    });
    const confirmZero = container.querySelector('[data-testid="archive-draft-batch-confirm"]');
    expect(confirmZero?.textContent).toContain("Archive this unanswered set?");
    expect(confirmZero?.textContent?.toLowerCase()).not.toContain("unused");
    await act(async () => {
      (container.querySelector('[data-testid="archive-draft-batch-cancel-btn"]') as HTMLButtonElement).click();
    });

    // Re-open 4/50 and confirm archive.
    await act(async () => {
      (container.querySelector('[data-testid="archive-draft-batch-btn"][data-batch-id="label-drafts-old-partial"]') as HTMLButtonElement).click();
    });
    await act(async () => {
      (container.querySelector('[data-testid="archive-draft-batch-confirm-btn"]') as HTMLButtonElement).click();
    });
    await flush();

    expect(archiveCalls).toHaveLength(1);
    expect(archiveCalls[0].url).toContain(
      "/api/admin/ranking/label/drafts/label-drafts-old-partial/archive?force=true",
    );
    expect(archiveCalls[0].init?.method).toBe("POST");
    expect(archiveCalls[0].init?.credentials).toBe("include");

    // Notice confirms saved answers stay preserved; old set removed; next active remains.
    expect(container.querySelector('[data-testid="archive-draft-batch-notice"]')?.textContent).toContain(
      "4 saved answers stay preserved",
    );
    expect(
      container.querySelector('[data-testid="archive-draft-batch-btn"][data-batch-id="label-drafts-old-partial"]'),
    ).toBeNull();
    expect(
      container.querySelector('[data-testid="archive-draft-batch-btn"][data-batch-id="label-drafts-next-active"]'),
    ).not.toBeNull();
  });

  test("restricts Archive set to exact 50-card incomplete draft sets across sizes 1, 49, 50, 51, 100, 500 with 0 and 4 saved answers", async () => {
    const sizes = [1, 49, 50, 51, 100, 500];
    const batches = sizes.flatMap((size) => [
      {
        batch_id: `label-drafts-sz-${size}-zero`,
        surface: "game_cards",
        question_kind: "keep_fix_drop",
        title: `Draft ${size} zero`,
        short_label: "Draft",
        intro: "Review drafts.",
        used_for: "Testing.",
        example_count: 0,
        total_items: size,
        completed_count: 0,
      },
      ...(size > 4
        ? [
            {
              batch_id: `label-drafts-sz-${size}-four`,
              surface: "game_cards",
              question_kind: "keep_fix_drop",
              title: `Draft ${size} four`,
              short_label: "Draft",
              intro: "Review drafts.",
              used_for: "Testing.",
              example_count: 0,
              total_items: size,
              completed_count: 4,
            },
          ]
        : []),
    ]);

    globalThis.fetch = jest.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/api/admin/ranking/label/batches")) {
        return Promise.resolve(jsonRes({ grader: "user:1", batches }));
      }
      if (url.includes("/api/admin/ranking/search-eval")) {
        return Promise.resolve(jsonRes({ total: 0, graded: 0, items: [] }));
      }
      if (url.includes("/api/admin/ranking/label/progress")) {
        return Promise.resolve(
          jsonRes({
            personal: {
              label: "Personal",
              facts: { correct: 0, total: 0 },
              consistency: { correct: 0, total: 0 },
              pending: 0,
              held: 0,
              earnings: null,
              settlement_id: null,
              effects: [],
            },
            helpers: [],
          }),
        );
      }
      return Promise.resolve(jsonRes({}));
    }) as unknown as typeof fetch;

    await act(async () => {
      root.render(<UnifiedLabelPage />);
    });
    await flush();

    const ids = Array.from(
      container.querySelectorAll('[data-testid="archive-draft-batch-btn"]'),
    ).map((el) => el.getAttribute("data-batch-id"));
    expect(ids).toEqual(["label-drafts-sz-50-zero", "label-drafts-sz-50-four"]);
  });

  test("optimistically removes confirmed archive before a 503 refresh failure with zero actionable archived controls", async () => {
    let listCalls = 0;
    const archiveCalls: string[] = [];

    globalThis.fetch = jest.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/api/admin/ranking/label/drafts/label-drafts-old-partial/archive")) {
        archiveCalls.push(url);
        return Promise.resolve(
          jsonRes({
            batch_id: "label-drafts-old-partial",
            archived: true,
            count: 50,
            saved_answers: 4,
            forced: true,
          }),
        );
      }
      if (url.includes("/api/admin/ranking/label/batches")) {
        listCalls += 1;
        if (listCalls === 1) {
          return Promise.resolve(jsonRes({ grader: "user:1", batches: makeBatches() }));
        }
        return Promise.resolve(jsonRes({ detail: "temporarily unavailable" }, 503));
      }
      if (url.includes("/api/admin/ranking/search-eval")) {
        return Promise.resolve(jsonRes({ total: 0, graded: 0, items: [] }));
      }
      if (url.includes("/api/admin/ranking/label/progress")) {
        return Promise.resolve(
          jsonRes({
            personal: {
              label: "Personal",
              facts: { correct: 0, total: 0 },
              consistency: { correct: 0, total: 0 },
              pending: 0,
              held: 0,
              earnings: null,
              settlement_id: null,
              effects: [],
            },
            helpers: [],
          }),
        );
      }
      return Promise.resolve(jsonRes({}));
    }) as unknown as typeof fetch;

    await act(async () => {
      root.render(<UnifiedLabelPage />);
    });
    await flush();

    // Confirm archive on the selected 4/50 batch; follow-up refresh returns 503.
    await act(async () => {
      (container.querySelector('[data-testid="archive-draft-batch-btn"][data-batch-id="label-drafts-old-partial"]') as HTMLButtonElement).click();
    });
    await act(async () => {
      (container.querySelector('[data-testid="archive-draft-batch-confirm-btn"]') as HTMLButtonElement).click();
    });
    await flush();

    expect(archiveCalls).toHaveLength(1);
    expect(listCalls).toBe(2);
    // Archived set must NOT remain visible or actionable despite 503 refresh.
    expect(container.textContent).not.toContain("old-partial");
    expect(container.textContent).not.toContain("Continue (46 left)");
    expect(
      container.querySelector('[data-testid="archive-draft-batch-btn"][data-batch-id="label-drafts-old-partial"]'),
    ).toBeNull();
    // Success notice stays visible, refresh error offers Retry, and next active set is selectable.
    expect(container.querySelector('[data-testid="archive-draft-batch-notice"]')?.textContent).toContain(
      "4 saved answers stay preserved",
    );
    expect(container.querySelector('[data-testid="label-inbox-error"]')).not.toBeNull();
    expect(
      container.querySelector('[data-testid="archive-draft-batch-btn"][data-batch-id="label-drafts-next-active"]'),
    ).not.toBeNull();
  });

  test("hides Archive set button for non-owner accounts", async () => {
    mockAuthState = {
      ...mockAuthState,
      accessLevel: "labeler",
    };

    globalThis.fetch = jest.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/api/admin/ranking/label/batches")) {
        return Promise.resolve(jsonRes({ grader: "user:2", batches: makeBatches() }));
      }
      return Promise.resolve(jsonRes({}));
    }) as unknown as typeof fetch;

    await act(async () => {
      root.render(<UnifiedLabelPage />);
    });
    await flush();

    expect(container.querySelectorAll('[data-testid="archive-draft-batch-btn"]')).toHaveLength(0);
  });
});
