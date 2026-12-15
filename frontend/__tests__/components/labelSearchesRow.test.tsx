/**
 * @jest-environment jsdom
 */

import fs from "node:fs";
import path from "node:path";
import React, { act } from "react";
import { createRoot } from "react-dom/client";

const mockPageTracking = jest.fn();
const mockScrollDepth = jest.fn();
const mockEngagementTime = jest.fn();

jest.mock("next/navigation", () => ({
  useRouter: () => ({ push: jest.fn(), replace: jest.fn(), back: jest.fn() }),
  usePathname: () => "/grade/label",
  useSearchParams: () => new URLSearchParams(),
}));

jest.mock("next/link", () => ({
  __esModule: true,
  default: ({
    href,
    children,
    ...rest
  }: {
    href: string;
    children: React.ReactNode;
    [key: string]: unknown;
  }) => React.createElement("a", { href, ...(rest as Record<string, unknown>) }, children),
}));

jest.mock("@/hooks", () => ({
  usePageTracking: (arg: unknown) => mockPageTracking(arg),
  useScrollDepth: (arg: unknown) => mockScrollDepth(arg),
  useEngagementTime: (arg: unknown) => mockEngagementTime(arg),
}));

let mockAuthState: {
  secret: string;
  mode: "secret" | "account";
  email: string | null;
  displayName: string | null;
  accessLevel: "reader" | "labeler" | "admin" | "owner" | null;
  clearSecret: jest.Mock;
} = {
  secret: "tok-owner",
  mode: "account",
  email: "owner@example.com",
  displayName: "Owner",
  accessLevel: "owner",
  clearSecret: jest.fn(),
};

jest.mock("@/components/admin/AdminAuthProvider", () => ({
  __esModule: true,
  default: ({ children }: { children: React.ReactNode }) =>
    React.createElement(React.Fragment, null, children),
  useAdminAuth: () => mockAuthState,
}));

import UnifiedLabelPage from "@/app/grade/label/page";

const SAMPLE_BATCHES = {
  batches: [
    {
      batch_id: "label-claim-v1",
      title: "Claim Check",
      short_label: "Is this summary claim true?",
      total_items: 40,
      completed_count: 10,
      example_count: 5,
    },
  ],
};

async function flushEffects() {
  for (let i = 0; i < 6; i += 1) {
    await act(async () => {
      await new Promise((r) => setTimeout(r, 0));
    });
  }
}

describe("/grade/label owner-only Searches row (#15675 Call 368)", () => {
  beforeAll(() => {
    (globalThis as unknown as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
    window.scrollTo = jest.fn();
  });

  beforeEach(() => {
    window.localStorage.clear();
    jest.restoreAllMocks();
  });

  test("owner sees Searches row with remaining count and /grade/search link", async () => {
    mockAuthState = {
      secret: "tok-owner",
      mode: "account",
      email: "owner@example.com",
      displayName: "Owner",
      accessLevel: "owner",
      clearSecret: jest.fn(),
    };

    global.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/admin/ranking/search-eval")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({ slate_id: "search-first-200-v1", total: 200, graded: 14, items: [] }),
        } as Response;
      }
      return {
        ok: true,
        status: 200,
        json: async () => SAMPLE_BATCHES,
      } as Response;
    }) as unknown as typeof fetch;

    const container = document.createElement("div");
    document.body.appendChild(container);
    const root = createRoot(container);
    await act(async () => {
      root.render(React.createElement(UnifiedLabelPage));
    });
    await flushEffects();

    const row = container.querySelector('[data-testid="label-inbox-searches-row"]');
    expect(row).not.toBeNull();
    expect(row?.getAttribute("href")).toBe("/grade/search");
    expect(row?.textContent).toContain("Searches");
    expect(row?.textContent).toContain("186 left");

    await act(async () => {
      root.unmount();
    });
    container.remove();
  });

  test("owner sees Done when all 200 search items are graded", async () => {
    mockAuthState = {
      secret: "tok-owner",
      mode: "account",
      email: "owner@example.com",
      displayName: "Owner",
      accessLevel: "owner",
      clearSecret: jest.fn(),
    };

    global.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/admin/ranking/search-eval")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({ slate_id: "search-first-200-v1", total: 200, graded: 200, items: [] }),
        } as Response;
      }
      return {
        ok: true,
        status: 200,
        json: async () => SAMPLE_BATCHES,
      } as Response;
    }) as unknown as typeof fetch;

    const container = document.createElement("div");
    document.body.appendChild(container);
    const root = createRoot(container);
    await act(async () => {
      root.render(React.createElement(UnifiedLabelPage));
    });
    await flushEffects();

    const row = container.querySelector('[data-testid="label-inbox-searches-row"]');
    expect(row).not.toBeNull();
    expect(row?.textContent).toContain("Done");

    await act(async () => {
      root.unmount();
    });
    container.remove();
  });

  test("owner sees no Searches row when set is not loaded yet (total === 0)", async () => {
    mockAuthState = {
      secret: "tok-owner",
      mode: "account",
      email: "owner@example.com",
      displayName: "Owner",
      accessLevel: "owner",
      clearSecret: jest.fn(),
    };

    global.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/admin/ranking/search-eval")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({ slate_id: "search-first-200-v1", total: 0, graded: 0, items: [] }),
        } as Response;
      }
      return {
        ok: true,
        status: 200,
        json: async () => SAMPLE_BATCHES,
      } as Response;
    }) as unknown as typeof fetch;

    const container = document.createElement("div");
    document.body.appendChild(container);
    const root = createRoot(container);
    await act(async () => {
      root.render(React.createElement(UnifiedLabelPage));
    });
    await flushEffects();

    expect(container.textContent).toContain("Claim Check");
    expect(container.querySelector('[data-testid="label-inbox-searches-row"]')).toBeNull();
    expect(container.textContent).not.toContain("Searches");
    expect(container.textContent).not.toMatch(/\b0 left\b/);

    await act(async () => {
      root.unmount();
    });
    container.remove();
  });

  test("non-owner roles never see Searches row and never fetch search-eval", async () => {
    for (const lvl of ["admin", "labeler", "reader", null] as const) {
      mockAuthState = {
        secret: "tok-other",
        mode: lvl ? "account" : "secret",
        email: lvl ? "helper@example.com" : null,
        displayName: lvl ? "Helper" : null,
        accessLevel: lvl,
        clearSecret: jest.fn(),
      };
      const urls: string[] = [];
      global.fetch = jest.fn(async (input: RequestInfo | URL) => {
        urls.push(typeof input === "string" ? input : input.toString());
        return {
          ok: true,
          status: 200,
          json: async () => SAMPLE_BATCHES,
        } as Response;
      }) as unknown as typeof fetch;

      const container = document.createElement("div");
      document.body.appendChild(container);
      const root = createRoot(container);
      await act(async () => {
        root.render(React.createElement(UnifiedLabelPage));
      });
      await flushEffects();

      expect(container.textContent).toContain("Claim Check");
      expect(container.querySelector('[data-testid="label-inbox-searches-row"]')).toBeNull();
      expect(urls.some((u) => u.includes("/api/admin/ranking/search-eval"))).toBe(false);

      await act(async () => {
        root.unmount();
      });
      container.remove();
    }
  });

  test("uses light-mode design tokens only", () => {
    const src = fs
      .readFileSync(path.resolve(__dirname, "../../app/grade/label/page.tsx"), "utf8")
      .replace(/\/\*[\s\S]*?\*\//g, "")
      .replace(/\/\/.*$/gm, "");
    expect(src).not.toMatch(/\bdark:/);
    expect(src).not.toMatch(/#[0-9a-fA-F]{3,8}\b/);
  });
});
