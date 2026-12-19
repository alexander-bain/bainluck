/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

jest.mock("next/navigation", () => ({
  useRouter: () => ({ push: jest.fn(), replace: jest.fn(), back: jest.fn() }),
  usePathname: () => "/grade/label",
  useSearchParams: () => new URLSearchParams(""),
}));

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

let mockAuthState = {
  secret: "tok-labeler",
  mode: "account" as const,
  email: "maya@example.com",
  displayName: "Maya",
  accessLevel: "labeler" as "reader" | "labeler" | "admin" | "owner" | null,
  clearSecret: jest.fn(),
};

jest.mock("@/components/admin/AdminAuthProvider", () => ({
  __esModule: true,
  default: ({ children }: { children: React.ReactNode }) => React.createElement(React.Fragment, null, children),
  useAdminAuth: () => mockAuthState,
}));

jest.mock("@/components/AuthProvider", () => ({
  __esModule: true,
  useOptionalAuthContext: () => null,
}));

jest.mock("@/components/DiscoverCard", () => ({
  __esModule: true,
  default: () => React.createElement("div", { "data-testid": "mock-discover-card" }, "Card"),
}));

import UnifiedLabelPage from "@/app/grade/label/page";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

function jsonRes(body: unknown, status = 200): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
    text: async () => JSON.stringify(body),
  } as unknown as Response;
}

async function flushEffects(rounds = 8) {
  for (let i = 0; i < rounds; i++) {
    await act(async () => {
      await Promise.resolve();
    });
  }
}

describe("Labeling inbox (/grade/label) — failed vs truly empty states", () => {
  const origFetch = globalThis.fetch;
  let host: HTMLDivElement;
  let root: Root | null = null;

  beforeEach(() => {
    window.localStorage.clear();
    window.scrollTo = jest.fn();
    mockAuthState = {
      secret: "tok-labeler",
      mode: "account",
      email: "maya@example.com",
      displayName: "Maya",
      accessLevel: "labeler",
      clearSecret: jest.fn(),
    };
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

  it("distinguishes malformed/failed inbox reads (with Retry) from truly empty batches: []", async () => {
    let inboxAttempt = 0;
    globalThis.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/api/admin/ranking/label/batches")) {
        inboxAttempt += 1;
        if (inboxAttempt === 1) return jsonRes({ ok: true }, 200);
        return jsonRes({ batches: [] }, 200);
      }
      if (url.includes("/api/admin/ranking/label/progress")) {
        return jsonRes({
          personal: {
            label: "You",
            facts: { correct: 0, total: 0 },
            consistency: { correct: 0, total: 0 },
            pending: 0,
            held: 0,
            effects: [],
            earnings: null,
            settlement_id: null,
          },
          helpers: [],
        });
      }
      return jsonRes({ detail: "not found" }, 404);
    }) as typeof fetch;

    await act(async () => {
      root?.render(<UnifiedLabelPage />);
    });
    await flushEffects();

    const errBox = host.querySelector('[data-testid="label-inbox-error"]');
    expect(errBox).not.toBeNull();
    expect(errBox?.getAttribute("role")).toBe("alert");
    expect(host.querySelector('[data-testid="label-inbox-empty"]')).toBeNull();

    const retryBtn = host.querySelector<HTMLButtonElement>('[data-testid="label-inbox-retry"]');
    expect(retryBtn?.textContent).toBe("Try again");
    await act(async () => {
      retryBtn?.click();
    });
    await flushEffects();

    expect(inboxAttempt).toBe(2);
    expect(host.querySelector('[data-testid="label-inbox-error"]')).toBeNull();
    const emptyBox = host.querySelector('[data-testid="label-inbox-empty"]');
    expect(emptyBox).not.toBeNull();
    expect(emptyBox?.getAttribute("role")).toBe("status");
    expect(emptyBox?.textContent).toContain("Nothing waiting right now.");
    expect(host.querySelector('[data-testid="label-inbox-retry"]')).toBeNull();
  });

  it("offers Try again on failed other-grading probes and clears probe error once probes succeed", async () => {
    mockAuthState.accessLevel = "owner";
    let searchAttempt = 0;
    globalThis.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/api/admin/ranking/search-eval")) {
        searchAttempt += 1;
        if (searchAttempt === 1) return jsonRes({ detail: "Temporary error" }, 503);
        return jsonRes({ total: 10, graded: 10, items: [] }, 200);
      }
      if (url.includes("/api/admin/ranking/label/batches")) {
        return jsonRes({ batches: [] }, 200);
      }
      if (url.includes("/api/admin/ranking/label/progress")) {
        return jsonRes({
          personal: {
            label: "You",
            facts: { correct: 0, total: 0 },
            consistency: { correct: 0, total: 0 },
            pending: 0,
            held: 0,
            effects: [],
            earnings: null,
            settlement_id: null,
          },
          helpers: [],
        });
      }
      return jsonRes({ detail: "not found" }, 404);
    }) as typeof fetch;

    await act(async () => {
      root?.render(<UnifiedLabelPage />);
    });
    await flushEffects(12);

    const probeErr = host.querySelector('[data-testid="label-inbox-probe-error"]');
    expect(probeErr).not.toBeNull();
    expect(probeErr?.getAttribute("role")).toBe("alert");
    const probeRetry = host.querySelector<HTMLButtonElement>('[data-testid="label-inbox-probe-retry"]');
    expect(probeRetry?.textContent).toBe("Try again");

    await act(async () => {
      probeRetry?.click();
    });
    await flushEffects(12);

    expect(searchAttempt).toBe(2);
    expect(host.querySelector('[data-testid="label-inbox-probe-error"]')).toBeNull();
    expect(host.querySelector('[data-testid="label-inbox-empty"]')).not.toBeNull();
  });

  it("distinguishes 404/410 missing or removed sets from 429/500/null-batch retry errors without raw HTTP details", async () => {
    for (const [statusCode, expectedCopy] of [
      [404, "Labeling set not found."],
      [410, "This labeling set is no longer listed."],
    ] as const) {
      globalThis.fetch = jest.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.includes("/api/admin/ranking/label/batches")) {
          return jsonRes({ detail: "Upstream failed at /internal/secret/path" }, statusCode);
        }
        return jsonRes({ personal: { label: "You", facts: { correct: 0, total: 0 }, consistency: { correct: 0, total: 0 }, pending: 0, held: 0, effects: [], earnings: null, settlement_id: null }, helpers: [] });
      }) as typeof fetch;

      const caseHost = document.createElement("div");
      document.body.appendChild(caseHost);
      const caseRoot = createRoot(caseHost);
      await act(async () => {
        caseRoot.render(<UnifiedLabelPage />);
      });
      await flushEffects();

      const errBox = caseHost.querySelector('[data-testid="label-inbox-error"]');
      expect(errBox).not.toBeNull();
      expect(errBox?.getAttribute("role")).toBe("status");
      expect(errBox?.textContent).toContain(expectedCopy);
      expect(errBox?.textContent).not.toContain("Could not load labeling sets right now.");
      expect(errBox?.textContent).not.toContain(String(statusCode));
      expect(errBox?.textContent).not.toContain("/internal/secret/path");
      expect(caseHost.querySelector('[data-testid="label-inbox-retry"]')).toBeNull();
      expect(errBox?.querySelector('a[href="/grade"]')?.textContent).toContain("Back to grading");

      await act(async () => {
        caseRoot.unmount();
      });
      caseHost.remove();
    }

    for (const statusCode of [429, 500]) {
      globalThis.fetch = jest.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.includes("/api/admin/ranking/label/batches")) {
          return jsonRes({ detail: "Upstream failed at /internal/secret/path" }, statusCode);
        }
        return jsonRes({ personal: { label: "You", facts: { correct: 0, total: 0 }, consistency: { correct: 0, total: 0 }, pending: 0, held: 0, effects: [], earnings: null, settlement_id: null }, helpers: [] });
      }) as typeof fetch;

      const caseHost = document.createElement("div");
      document.body.appendChild(caseHost);
      const caseRoot = createRoot(caseHost);
      await act(async () => {
        caseRoot.render(<UnifiedLabelPage />);
      });
      await flushEffects();

      const errBox = caseHost.querySelector('[data-testid="label-inbox-error"]');
      expect(errBox).not.toBeNull();
      expect(errBox?.getAttribute("role")).toBe("alert");
      expect(errBox?.textContent).toContain("Could not load labeling sets right now.");
      expect(errBox?.textContent).not.toContain(String(statusCode));
      expect(errBox?.textContent).not.toContain("/internal/secret/path");
      expect(errBox?.textContent).not.toContain("Admin API error");
      expect(caseHost.querySelector('[data-testid="label-inbox-retry"]')).not.toBeNull();

      await act(async () => {
        caseRoot.unmount();
      });
      caseHost.remove();
    }

    let attempt = 0;
    globalThis.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/api/admin/ranking/label/batches")) {
        attempt += 1;
        if (attempt === 1) return jsonRes({ batches: [null] }, 200);
        return jsonRes({ batches: [] }, 200);
      }
      return jsonRes({ personal: { label: "You", facts: { correct: 0, total: 0 }, consistency: { correct: 0, total: 0 }, pending: 0, held: 0, effects: [], earnings: null, settlement_id: null }, helpers: [] });
    }) as typeof fetch;

    await act(async () => {
      root?.render(<UnifiedLabelPage />);
    });
    await flushEffects();

    const nullErrBox = host.querySelector('[data-testid="label-inbox-error"]');
    expect(nullErrBox).not.toBeNull();
    expect(nullErrBox?.textContent).toContain("Could not load labeling sets right now.");
    expect(nullErrBox?.textContent?.toLowerCase()).not.toContain("properties of null");

    await act(async () => {
      host.querySelector<HTMLButtonElement>('[data-testid="label-inbox-retry"]')?.click();
    });
    await flushEffects();
    expect(host.querySelector('[data-testid="label-inbox-error"]')).toBeNull();
    expect(host.querySelector('[data-testid="label-inbox-empty"]')?.textContent).toContain("Nothing waiting right now.");
  });
});
