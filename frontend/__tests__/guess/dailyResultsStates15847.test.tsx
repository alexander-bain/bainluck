/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot } from "react-dom/client";

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

import ChanceGame from "@/app/guess/ChanceGame";
import { GUESS_PACK } from "@/lib/guess/pack";
import { emptyEntry, fullGuess } from "@/lib/guess/engine";
import { saveGame } from "@/lib/guess/storage";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

async function flushMicrotasks(): Promise<void> {
  for (let i = 0; i < 14; i += 1) {
    await act(async () => {
      await Promise.resolve();
    });
  }
}

const DAILY_PACK = { ...GUESS_PACK, id: "2024-11-15", code: "p097" };

describe("Daily results & group board failed/empty states (#15847)", () => {
  let host: HTMLDivElement;
  const origFetch = global.fetch;

  beforeEach(() => {
    localStorage.clear();
    host = document.createElement("div");
    document.body.appendChild(host);
  });

  afterEach(() => {
    global.fetch = origFetch;
    host.remove();
  });

  it("404 on group board shows 'Group not found.', hides dead Retry, and offers a Play today's cards link", async () => {
    global.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/api/guess/groups/")) {
        return {
          ok: false,
          status: 404,
          json: async () => ({ detail: "Group not found" }),
        };
      }
      return {
        ok: true,
        status: 200,
        json: async () => ({ entries: [], total_count: 0, page: 1, page_size: 20, total_pages: 1 }),
      };
    }) as jest.Mock;

    const root = createRoot(host);
    await act(async () => {
      root.render(<ChanceGame pack={GUESS_PACK} initialGroupCode="ab12cd34ef" />);
    });
    await flushMicrotasks();

    const banner = host.querySelector('[data-testid="board-error"]');
    expect(banner).not.toBeNull();
    expect(banner?.textContent).toContain("Group not found.");
    expect(host.querySelector('[data-testid="board-retry"]')).toBeNull();
    const dailyLink = host.querySelector('[data-testid="board-error-daily-link"]') as HTMLAnchorElement | null;
    expect(dailyLink?.getAttribute("href")).toBe("/guess?from=start");

    await act(async () => root.unmount());
  });

  it("429 on group board keeps Retry and offers a fallback link to Play today's cards", async () => {
    global.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/api/guess/groups/")) {
        return {
          ok: false,
          status: 429,
          json: async () => ({ detail: "Too many requests" }),
        };
      }
      return {
        ok: true,
        status: 200,
        json: async () => ({ entries: [], total_count: 0, page: 1, page_size: 20, total_pages: 1 }),
      };
    }) as jest.Mock;

    const root = createRoot(host);
    await act(async () => {
      root.render(<ChanceGame pack={GUESS_PACK} initialGroupCode="cd34ef56gh" />);
    });
    await flushMicrotasks();

    const banner = host.querySelector('[data-testid="board-error"]');
    expect(banner?.textContent).toContain("Too many requests.");
    expect(host.querySelector('[data-testid="board-retry"]')).not.toBeNull();
    expect(host.querySelector('[data-testid="board-error-daily-link"]')?.getAttribute("href")).toBe("/guess?from=start");

    await act(async () => root.unmount());
  });

  it("empty public board on Daily results gives next steps instead of bare text", async () => {
    const entryA = {
      ...emptyEntry(DAILY_PACK, "Maya", "here"),
      guesses: DAILY_PACK.cards.map((c) => fullGuess(c)),
    };
    saveGame({
      packId: DAILY_PACK.id,
      phase: "results",
      index: DAILY_PACK.cards.length - 1,
      turn: 0,
      here: [entryA],
      link: [],
    });

    global.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/api/guess/board")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            day: DAILY_PACK.id,
            page: 1,
            page_size: 20,
            total_count: 0,
            total_pages: 1,
            entries: [],
            pure_luck: null,
          }),
        };
      }
      return { ok: true, status: 200, json: async () => ({}) };
    }) as jest.Mock;

    const root = createRoot(host);
    await act(async () => {
      root.render(<ChanceGame pack={DAILY_PACK} />);
    });
    await flushMicrotasks();

    const emptyBox = host.querySelector('[data-testid="public-board-empty"]');
    expect(emptyBox).not.toBeNull();
    expect(emptyBox?.textContent).toContain("No finished games saved");
    expect(emptyBox?.querySelector('[data-testid="public-board-empty-rodeo"]')?.getAttribute("href")).toBe("/guess/rodeo");

    await act(async () => root.unmount());
  });
});
