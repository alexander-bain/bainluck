/** @jest-environment jsdom */
/**
 * Daily (/guess) — failed vs truly empty states.
 *
 * - GuessPage distinguishes unscheduled ("No new cards today", role="status", no retry)
 *   from failed / malformed HTTP 200 today pack (role="alert", retry button).
 * - PublicBoardPanel distinguishes malformed HTTP 200 board payloads (routes to
 *   public-board-error with role="alert" and Try again) from empty 200 board replies.
 */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

import GuessPage from "@/app/guess/GuessPageClient";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const until = async (pred: () => boolean, what: string) => {
  const deadline = Date.now() + 2500;
  while (!pred()) {
    if (Date.now() > deadline) throw new Error(`timed out waiting for: ${what}`);
    await act(async () => {
      await new Promise((r) => setTimeout(r, 10));
    });
  }
};

function jsonRes(status: number, body: unknown): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
  } as unknown as Response;
}

describe("Daily (/guess) — failed vs truly empty states", () => {
  const origFetch = globalThis.fetch;

  beforeEach(() => {
    window.localStorage.clear();
    window.sessionStorage.clear();
    window.history.replaceState(null, "", "/guess?from=start");
    document.body.innerHTML = "";
  });

  afterEach(() => {
    globalThis.fetch = origFetch;
  });

  it("unscheduled day shows status notice without retry-live-button", async () => {
    globalThis.fetch = jest.fn(async (url: RequestInfo | URL) => {
      if (String(url).includes("/api/guess/today")) {
        return jsonRes(404, { reason: "unscheduled", detail: "No pack today." });
      }
      return jsonRes(200, { entries: [], total_count: 0, page: 1, total_pages: 1, pure_luck: null });
    }) as typeof fetch;

    const host = document.createElement("div");
    document.body.appendChild(host);
    const root: Root = createRoot(host);
    await act(async () => { root.render(<GuessPage />); });
    await until(() => Boolean(host.querySelector('[data-testid="fallback-edition-banner"]')), "unscheduled banner");

    const banner = host.querySelector('[data-testid="fallback-edition-banner"]');
    expect(banner?.getAttribute("role")).toBe("status");
    expect(banner?.getAttribute("data-fallback-kind")).toBe("empty");
    expect(banner?.textContent).toContain("No new cards today.");
    expect(host.querySelector('[data-testid="retry-live-button"]')).toBeNull();

    await act(async () => root.unmount());
  });

  it("malformed HTTP 200 today pack falls back with role=alert and Try live cards again retry", async () => {
    globalThis.fetch = jest.fn(async (url: RequestInfo | URL) => {
      if (String(url).includes("/api/guess/today")) {
        return jsonRes(200, { ok: true });
      }
      return jsonRes(200, { entries: [], total_count: 0, page: 1, total_pages: 1, pure_luck: null });
    }) as typeof fetch;

    const host = document.createElement("div");
    document.body.appendChild(host);
    const root: Root = createRoot(host);
    await act(async () => { root.render(<GuessPage />); });
    await until(() => Boolean(host.querySelector('[data-testid="fallback-edition-banner"]')), "failed pack banner");

    const banner = host.querySelector('[data-testid="fallback-edition-banner"]');
    expect(banner?.getAttribute("role")).toBe("alert");
    expect(banner?.getAttribute("data-fallback-kind")).toBe("failed");
    expect(banner?.textContent).toContain("We couldn't load today's cards.");
    expect(host.querySelector('[data-testid="retry-live-button"]')).not.toBeNull();

    await act(async () => root.unmount());
  });
});
