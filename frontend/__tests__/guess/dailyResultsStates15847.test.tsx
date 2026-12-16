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
import { loadPendingGroup, saveGame, savePendingGroup } from "@/lib/guess/storage";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

async function flushMicrotasks(): Promise<void> {
  for (let i = 0; i < 16; i += 1) {
    await act(async () => {
      await Promise.resolve();
    });
  }
}

const DAILY_PACK = { ...GUESS_PACK, id: "2024-11-15", code: "p097" };

describe("Daily results & group board failed/empty states (#15847 / #16043 follow-up)", () => {
  let host: HTMLDivElement;
  const origFetch = global.fetch;

  beforeEach(() => {
    localStorage.clear();
    host = document.createElement("div");
    document.body.appendChild(host);
    window.history.replaceState(null, "", "/guess");
  });

  afterEach(() => {
    global.fetch = origFetch;
    host.remove();
  });

  it("404 and 410 on group board show distinct copy, hide dead Retry, and exit in-place without navigation", async () => {
    for (const [status, expectedTitle, groupCode] of [
      [404, "Group not found.", "ab12cd34ef"],
      [410, "Group expired.", "cd34ef56gh"],
    ] as const) {
      savePendingGroup(GUESS_PACK.id, groupCode);
      window.history.replaceState(null, "", `/guess?group=${groupCode}`);
      global.fetch = jest.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.includes("/api/guess/groups/")) {
          return {
            ok: false,
            status,
            json: async () => ({ detail: expectedTitle }),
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
        root.render(<ChanceGame pack={GUESS_PACK} initialGroupCode={groupCode} />);
      });
      await flushMicrotasks();

      const banner = host.querySelector('[data-testid="board-error"]');
      expect(banner?.textContent).toContain(expectedTitle);
      expect(host.querySelector('[data-testid="board-retry"]')).toBeNull();

      const leaveBtn = host.querySelector('[data-testid="board-error-daily-link"]') as HTMLButtonElement | null;
      expect(leaveBtn?.tagName).toBe("BUTTON");
      expect(leaveBtn?.textContent).toContain("Play today's cards");

      await act(async () => {
        leaveBtn?.click();
      });
      await flushMicrotasks();

      expect(host.querySelector('[data-testid="board-error"]')).toBeNull();
      expect(loadPendingGroup(GUESS_PACK.id)).toBeNull();
      expect(window.location.search).toBe("");

      await act(async () => root.unmount());
    }
  });

  it("mid-game in-place group exit clears the failed group and preserves the player's unconfirmed selection", async () => {
    for (const status of [404, 410, 500] as const) {
      const code = `mid${status}0000`;
      const base = emptyEntry(DAILY_PACK, "Maya", "here");
      const entryA = {
        ...base,
        guesses: [fullGuess(DAILY_PACK.cards[0]), ...base.guesses.slice(1)],
      };
      saveGame({
        packId: DAILY_PACK.id,
        phase: "play",
        index: 1,
        turn: 0,
        here: [entryA],
        link: [],
      });
      savePendingGroup(DAILY_PACK.id, code);
      window.history.replaceState(null, "", `/guess?group=${code}`);

      global.fetch = jest.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.includes("/api/guess/groups/")) {
          return {
            ok: false,
            status,
            json: async () => ({ detail: `HTTP ${status}` }),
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
        root.render(<ChanceGame pack={DAILY_PACK} initialGroupCode={code} />);
      });
      await flushMicrotasks();

      const carryOnBtn = host.querySelector('[data-testid="carry-on"]') as HTMLButtonElement | null;
      if (carryOnBtn) {
        await act(async () => {
          carryOnBtn.click();
        });
        await flushMicrotasks();
      }

      // Tap an answer on the active card without locking it in yet.
      const cardButtons = Array.from(
        host.querySelectorAll('[data-testid="card"] button'),
      ) as HTMLButtonElement[];
      expect(cardButtons.length).toBeGreaterThan(0);
      const lockBtnBefore = host.querySelector('[data-testid="lock-button"]') as HTMLButtonElement | null;
      expect(lockBtnBefore?.disabled).toBe(true);
      await act(async () => {
        cardButtons[0].click();
      });
      const lockLabel = host.querySelector('[data-testid="lock-label"]')?.textContent ?? "";
      expect(lockLabel).toContain("Lock in ");
      expect((host.querySelector('[data-testid="lock-button"]') as HTMLButtonElement | null)?.disabled).toBe(false);

      const leaveBtn = host.querySelector('[data-testid="board-error-daily-link"]') as HTMLButtonElement | null;
      expect(leaveBtn).not.toBeNull();
      await act(async () => {
        leaveBtn?.click();
      });
      await flushMicrotasks();

      // Failed group banner and pending group storage are cleared, URL drops ?group=,
      // and the unconfirmed selection stays ready to lock in on the same card.
      expect(host.querySelector('[data-testid="board-error"]')).toBeNull();
      expect(loadPendingGroup(DAILY_PACK.id)).toBeNull();
      expect(window.location.search).toBe("");
      expect(host.querySelector('[data-testid="lock-label"]')?.textContent).toBe(lockLabel);
      expect((host.querySelector('[data-testid="lock-button"]') as HTMLButtonElement | null)?.disabled).toBe(false);

      await act(async () => root.unmount());
    }
  });

  it("public board 429 replaces raw throttle detail with plain retryable copy", async () => {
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
          ok: false,
          status: 429,
          json: async () => ({ detail: "Rate limit exceeded: 60/minute" }),
        };
      }
      return { ok: true, status: 200, json: async () => ({}) };
    }) as jest.Mock;

    const root = createRoot(host);
    await act(async () => {
      root.render(<ChanceGame pack={DAILY_PACK} />);
    });
    await flushMicrotasks();

    const errBox = host.querySelector('[data-testid="public-board-error"]');
    expect(errBox?.textContent).toContain("Too many requests from here right now.");
    expect(errBox?.textContent).not.toContain("Rate limit exceeded");
    expect(errBox?.textContent).not.toContain("60/minute");
    expect(host.querySelector('[data-testid="public-board-retry"]')).not.toBeNull();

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
    expect(emptyBox?.querySelector('[data-testid="public-board-empty-challenge"]')).not.toBeNull();

    await act(async () => root.unmount());
  });
});
