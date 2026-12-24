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
import {
  buildDailySubmissionFingerprint,
  loadPendingGroup,
  saveGame,
  savePendingGroup,
  saveSavedDailySubmission,
} from "@/lib/guess/storage";

// On a loaded hosted machine these tests need longer than jest's own 5 seconds (#14722).
jest.setTimeout(30_000);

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

  it("fresh game after leaving a 404/410 group creates a new group board, preserves it in invite/reload, and stays clear of the failed group", async () => {
    for (const status of [404, 410] as const) {
      localStorage.clear();
      const failedCode = status === 404 ? "missing12345" : "expired12345";
      window.history.replaceState(null, "", `/guess?group=${failedCode}`);

      let createdGroupCode: string | null = null;
      let submittedToFresh = 0;
      global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        const method = (init?.method ?? "GET").toUpperCase();
        if (url.includes(`/api/guess/groups/${failedCode}`)) {
          return { ok: false, status, json: async () => ({ detail: `Group ${status}` }) };
        }
        const postMatch = /\/api\/guess\/groups\/([^/?#]+)\/entries$/.exec(url);
        if (method === "POST" && postMatch && postMatch[1] !== failedCode) {
          createdGroupCode = decodeURIComponent(postMatch[1]);
          submittedToFresh += 1;
          return {
            ok: true,
            status: 201,
            json: async () => ({
              day: DAILY_PACK.id,
              edition_code: DAILY_PACK.code,
              group_code: createdGroupCode,
              entry_id: 901,
              entry_key: "key-901",
              entries: [
                {
                  entry_id: 901,
                  nickname: "Maya",
                  answers: Array.from({ length: 15 }, () => 50),
                  step_times: [1, 1, 1],
                  points: 900,
                  step_points: [300, 300, 300],
                  step_labels: DAILY_PACK.steps.map((s) => s.name),
                  total_time_seconds: 3,
                },
              ],
            }),
          };
        }
        if (createdGroupCode && url.includes(`/api/guess/groups/${createdGroupCode}`)) {
          return {
            ok: true,
            status: 200,
            json: async () => ({
              day: DAILY_PACK.id,
              edition_code: DAILY_PACK.code,
              group_code: createdGroupCode,
              entries: [
                {
                  entry_id: 901,
                  nickname: "Maya",
                  answers: Array.from({ length: 15 }, () => 50),
                  step_times: [1, 1, 1],
                  points: 900,
                  step_points: [300, 300, 300],
                  step_labels: DAILY_PACK.steps.map((s) => s.name),
                  total_time_seconds: 3,
                },
              ],
            }),
          };
        }
        if (url.includes("/api/guess/board")) {
          return {
            ok: true,
            status: 200,
            json: async () => ({ day: DAILY_PACK.id, page: 1, page_size: 20, total_count: 0, total_pages: 1, entries: [], pure_luck: null }),
          };
        }
        return { ok: true, status: 200, json: async () => ({}) };
      }) as jest.Mock;

      const root = createRoot(host);
      await act(async () => {
        root.render(<ChanceGame pack={DAILY_PACK} initialGroupCode={failedCode} />);
      });
      await flushMicrotasks();

      const leaveBtn = host.querySelector('[data-testid="board-error-daily-link"]') as HTMLButtonElement | null;
      expect(leaveBtn).not.toBeNull();
      await act(async () => { leaveBtn?.click(); });
      await flushMicrotasks();

      // Start fresh game and finish all 15 cards
      const startBtn = host.querySelector('[data-testid="start-button"]') as HTMLButtonElement | null;
      await act(async () => { startBtn?.click(); });
      const betNo = host.querySelector('[data-testid="bet-check-no"]') as HTMLButtonElement | null;
      if (betNo) {
        await act(async () => { betNo.click(); });
      }
      for (let i = 0; i < DAILY_PACK.cards.length; i += 1) {
        const tapZero = host.querySelector('[data-testid="tap-0"]') as HTMLButtonElement | null;
        if (tapZero) {
          await act(async () => { tapZero.click(); });
        }
        const lockBtn = host.querySelector('[data-testid="lock-button"]') as HTMLButtonElement | null;
        await act(async () => { lockBtn?.click(); });
        await flushMicrotasks();
        const nextBtn = host.querySelector('[data-testid="next-button"]') as HTMLButtonElement | null;
        if (nextBtn) {
          await act(async () => { nextBtn.click(); });
          await flushMicrotasks();
        }
        const roundBtn = host.querySelector('[data-testid="round-button"]') as HTMLButtonElement | null;
        if (roundBtn) {
          await act(async () => { roundBtn.click(); });
          await flushMicrotasks();
        }
      }
      await flushMicrotasks();
      await flushMicrotasks();

      expect(createdGroupCode).toBeTruthy();
      expect(createdGroupCode).not.toBe(failedCode);
      expect(submittedToFresh).toBe(1);
      expect(window.location.search).toContain(`group=${createdGroupCode}`);
      await act(async () => root.unmount());

      // Reload retains the created group board without touching the exited failed group
      const reloadRoot = createRoot(host);
      await act(async () => {
        reloadRoot.render(<ChanceGame pack={DAILY_PACK} initialGroupCode={createdGroupCode} />);
      });
      await flushMicrotasks();
      expect(host.textContent).toContain("Maya");
      await act(async () => reloadRoot.unmount());
    }
  }, 20000);

  it("exiting a failed group on a finished game (with or without receipt) never restores or submits to another group before or after reload", async () => {
    for (const withReceipt of [true, false]) {
      localStorage.clear();
      const failedCode = withReceipt ? "failrcpt12" : "failnorcpt";
      const entryA = {
        ...emptyEntry(DAILY_PACK, "Maya", "here"),
        entryId: 701,
        guesses: DAILY_PACK.cards.map((c) => fullGuess(c)),
      };
      const answers = entryA.guesses.map((g) => (typeof g === "number" ? g : 0));
      const roundedTimes = DAILY_PACK.steps.map(() => 1);
      saveGame({
        packId: DAILY_PACK.id,
        phase: "results",
        index: DAILY_PACK.cards.length - 1,
        turn: 0,
        here: [{ ...entryA, times: roundedTimes }],
        link: [],
        groupCode: failedCode,
        joinedGroups: [failedCode],
        groupEntries: {
          [failedCode]: {
            entryId: 701,
            entryKey: null,
            nickname: "Maya",
            answers,
          },
        },
        boardNickname: "Maya",
        boardEntryId: 701,
      });
      if (withReceipt) {
        saveSavedDailySubmission(DAILY_PACK.id, {
          fingerprint: buildDailySubmissionFingerprint(answers, roundedTimes),
          groupCode: failedCode,
          entryId: 701,
          nickname: "Maya",
        });
      }
      savePendingGroup(DAILY_PACK.id, failedCode);
      window.history.replaceState(null, "", `/guess?group=${failedCode}`);

      const calls: string[] = [];
      global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        const method = (init?.method ?? "GET").toUpperCase();
        calls.push(`${method} ${url}`);
        if (url.includes(`/api/guess/groups/${failedCode}`)) {
          return { ok: false, status: 500, json: async () => ({ detail: "Server error" }) };
        }
        if (url.includes("/api/guess/groups/")) {
          return { ok: true, status: 200, json: async () => ({ group_code: "otherok123", entries: [] }) };
        }
        if (url.includes("/api/guess/board")) {
          return {
            ok: true,
            status: 200,
            json: async () => ({ day: DAILY_PACK.id, page: 1, page_size: 20, total_count: 0, total_pages: 1, entries: [], pure_luck: null }),
          };
        }
        return { ok: true, status: 200, json: async () => ({}) };
      }) as jest.Mock;

      const root = createRoot(host);
      await act(async () => {
        root.render(<ChanceGame pack={DAILY_PACK} initialGroupCode={failedCode} />);
      });
      await flushMicrotasks();

      const leaveBtn = host.querySelector('[data-testid="board-error-daily-link"]') as HTMLButtonElement | null;
      expect(leaveBtn).not.toBeNull();
      calls.length = 0;

      await act(async () => {
        leaveBtn?.click();
      });
      await flushMicrotasks();

      expect(calls.filter((c) => c.includes("/api/guess/groups"))).toEqual([]);
      expect(window.location.search).toBe("");
      await act(async () => root.unmount());

      // Reload without ?group=: must stay out of failedCode and never generate/submit a new group
      calls.length = 0;
      const reloaded = createRoot(host);
      await act(async () => {
        reloaded.render(<ChanceGame pack={DAILY_PACK} initialGroupCode={null} />);
      });
      await flushMicrotasks();
      expect(calls.filter((c) => c.includes("/api/guess/groups"))).toEqual([]);
      await act(async () => reloaded.unmount());

      // Opening another group explicitly still works normally
      window.history.replaceState(null, "", "/guess?group=otherok123");
      const otherRoot = createRoot(host);
      await act(async () => {
        otherRoot.render(<ChanceGame pack={DAILY_PACK} initialGroupCode="otherok123" />);
      });
      await flushMicrotasks();
      expect(calls.some((c) => c.includes("/api/guess/groups/otherok123"))).toBe(true);
      await act(async () => otherRoot.unmount());
    }
  }, 15000);

  it("public 404/410 hide Try again, board-read 409 never echoes technical text or asks to change name, and write 409/500 hide technical details", async () => {
    for (const [status, expectedMsg, expectsRetry] of [
      [404, "This board could not be found.", false],
      [410, "This board is no longer open.", false],
      [409, "board right now.", true],
    ] as const) {
      localStorage.clear();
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
          return { ok: false, status, json: async () => ({ detail: `HTTP ${status}: Stale row version` }) };
        }
        return { ok: true, status: 200, json: async () => ({ entries: [] }) };
      }) as jest.Mock;

      const root = createRoot(host);
      await act(async () => {
        root.render(<ChanceGame pack={DAILY_PACK} />);
      });
      await flushMicrotasks();

      const errBox = host.querySelector('[data-testid="public-board-error"]');
      expect(errBox?.textContent).toContain(expectedMsg);
      expect(errBox?.textContent).not.toContain("Stale row version");
      expect(errBox?.textContent).not.toContain("Pick another name");
      expect(Boolean(host.querySelector('[data-testid="public-board-retry"]'))).toBe(expectsRetry);
      await act(async () => root.unmount());
    }

    // Group board READ returning 409 must never suggest changing name or echo raw detail
    localStorage.clear();
    global.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/api/guess/groups/readerr40912")) {
        return { ok: false, status: 409, json: async () => ({ detail: "HTTP 409: Key conflict" }) };
      }
      return { ok: true, status: 200, json: async () => ({ entries: [] }) };
    }) as jest.Mock;
    const readRoot = createRoot(host);
    await act(async () => {
      readRoot.render(<ChanceGame pack={DAILY_PACK} initialGroupCode="readerr40912" />);
    });
    await flushMicrotasks();
    const grpReadErr = host.querySelector('[data-testid="board-error"]')?.textContent ?? "";
    expect(grpReadErr).toContain("Could not load the group board right now.");
    expect(grpReadErr).not.toContain("Key conflict");
    expect(grpReadErr).not.toContain("Pick another name");
    await act(async () => readRoot.unmount());

    // Group board WRITE 409 short technical details + 500 nickname_refused never echo raw text
    for (const [status, body, expectConflict] of [
      [409, { detail: "HTTP 409: Stale row lock" }, true],
      [409, { detail: "IntegrityError: unique constraint" }, true],
      [409, { detail: "duplicate key violation raw_table_xyz" }, true],
      [500, { detail: "Internal panic raw_500_stack", reason: "nickname_refused" }, false],
    ] as const) {
      localStorage.clear();
      const entryA = {
        ...emptyEntry(DAILY_PACK, "Devon", "here"),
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

      global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        if (url.includes("/api/guess/groups/") && url.endsWith("/entries") && init?.method === "POST") {
          return { ok: false, status, json: async () => body };
        }
        return { ok: true, status: 200, json: async () => ({ day: DAILY_PACK.id, page: 1, page_size: 20, total_count: 0, total_pages: 1, entries: [], pure_luck: null }) };
      }) as jest.Mock;

      const root = createRoot(host);
      await act(async () => {
        root.render(<ChanceGame pack={DAILY_PACK} />);
      });
      await flushMicrotasks();

      expect(host.textContent).not.toContain("Stale row lock");
      expect(host.textContent).not.toContain("IntegrityError");
      expect(host.textContent).not.toContain("raw_table_xyz");
      expect(host.textContent).not.toContain("raw_500_stack");
      expect(Boolean(host.querySelector('[data-testid="conflict-name-input"]'))).toBe(expectConflict);
      await act(async () => root.unmount());
    }
  }, 15000);

  it("public board rejects null rows inside entries and count > 0 with empty entries on page 1 (#16102 Checker follow-up)", async () => {
    for (const badBody of [
      { day: DAILY_PACK.id, page: 1, page_size: 20, total_count: 1, total_pages: 1, entries: [null], pure_luck: null },
      { day: DAILY_PACK.id, page: 1, page_size: 20, total_count: 1, total_pages: 1, entries: [], pure_luck: null },
    ]) {
      localStorage.clear();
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
          return { ok: true, status: 200, json: async () => badBody };
        }
        return { ok: true, status: 200, json: async () => ({ entries: [] }) };
      }) as jest.Mock;

      const root = createRoot(host);
      await act(async () => {
        root.render(<ChanceGame pack={DAILY_PACK} />);
      });
      await flushMicrotasks();

      const errBox = host.querySelector('[data-testid="public-board-error"]');
      expect(errBox).not.toBeNull();
      expect(host.querySelector('[data-testid="public-board-retry"]')).not.toBeNull();
      await act(async () => root.unmount());
    }
  });
});
