/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot } from "react-dom/client";

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

import ChanceGame from "@/app/guess/ChanceGame";
import { findBannedCopy } from "@/lib/copyBans";
import { emptyEntry, fullGuess } from "@/lib/guess/engine";
import { GUESS_PACK } from "@/lib/guess/pack";
import { saveGame } from "@/lib/guess/storage";
import type { GamePack } from "@/lib/guess/types";

// On a loaded hosted machine these tests need longer than jest's own 5 seconds (#14722).
jest.setTimeout(30_000);

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const DAILY_PACK: GamePack = { ...GUESS_PACK, id: "2025-06-15", code: "p097" };

function mockJsonResponse(status: number, body: unknown): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
  } as unknown as Response;
}

async function flushUi(rounds = 4): Promise<void> {
  for (let i = 0; i < rounds; i++) {
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
      await Promise.resolve();
    });
  }
}

async function waitForCondition(predicate: () => boolean, maxRounds = 30): Promise<void> {
  for (let i = 0; i < maxRounds; i++) {
    if (predicate()) return;
    await flushUi(1);
  }
}

describe("#15010 (Decision 666: A) — board name Report control on public & group boards", () => {
  const origFetch = globalThis.fetch;
  const origScrollTo = window.scrollTo;
  let host: HTMLDivElement;
  let root: ReturnType<typeof createRoot> | null = null;

  beforeEach(() => {
    window.localStorage.clear();
    window.history.replaceState(null, "", "/guess");
    window.scrollTo = jest.fn();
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
    window.scrollTo = origScrollTo;
    window.localStorage.clear();
  });

  function seedFinishedPlayer(groupCode: string, answers: number[], times: number[]) {
    const mine = emptyEntry(DAILY_PACK, "Alex", "here");
    mine.entryId = 101;
    mine.guesses = answers;
    mine.times = times;
    saveGame({
      packId: DAILY_PACK.id,
      groupCode,
      joinedGroups: [groupCode],
      phase: "results",
      index: DAILY_PACK.cards.length - 1,
      turn: 0,
      here: [mine],
      link: [],
    });
    return mine;
  }

  it("shows Report on other rows (not own row or Pure Luck), posts /entries/{id}/report, hides immediately & refreshes boards, and restores if server unhides", async () => {
    const groupCode = "grp15010ab";
    const myAnswers = DAILY_PACK.cards.map((c) => fullGuess(c));
    const myTimes = DAILY_PACK.steps.map((_, idx) => idx + 11.5);
    seedFinishedPlayer(groupCode, myAnswers, myTimes);

    const capturedReports: Array<{ url: string; headers: HeadersInit | undefined; body: Record<string, unknown> }> = [];
    const hiddenServerIds = new Set<number>();
    const friendAnswers = DAILY_PACK.cards.map((c) => fullGuess(c));

    globalThis.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = (init?.method ?? "GET").toUpperCase();
      if (url.includes(`/api/guess/groups/${groupCode}`) && method === "GET") {
        const allGroupEntries = [
          {
            entry_id: 101,
            nickname: "Alex",
            answers: myAnswers,
            step_times: myTimes,
            points: 88,
            step_points: [28, 30, 30],
            total_time_seconds: 37.5,
          },
          {
            entry_id: 202,
            nickname: "Rowdy",
            answers: friendAnswers,
            step_times: [8, 9, 10],
            points: 94,
            step_points: [32, 31, 31],
            total_time_seconds: 27,
          },
        ].filter((e) => !hiddenServerIds.has(e.entry_id));
        return mockJsonResponse(200, {
          day: DAILY_PACK.id,
          edition_code: DAILY_PACK.code,
          group_code: groupCode,
          entries: allGroupEntries,
        });
      }
      if (url.includes("/api/guess/board")) {
        const allPublicEntries = [
          {
            entry_id: 202,
            rank: 1,
            nickname: "Rowdy",
            points: 94,
            step_points: [32, 31, 31],
            step_labels: ["32", "31", "31"],
            total_time_seconds: 27,
          },
          {
            entry_id: 101,
            rank: 2,
            nickname: "Alex",
            points: 88,
            step_points: [28, 30, 30],
            step_labels: ["28", "30", "30"],
            total_time_seconds: 37.5,
          },
          {
            entry_id: 303,
            rank: 3,
            nickname: "RudeName",
            points: 75,
            step_points: [25, 25, 25],
            step_labels: ["25", "25", "25"],
            total_time_seconds: 22,
          },
          {
            entry_id: 305,
            rank: 4,
            nickname: "Clara",
            points: 70,
            step_points: [22, 24, 24],
            step_labels: ["22", "24", "24"],
            total_time_seconds: 29,
          },
        ].filter((e) => !hiddenServerIds.has(e.entry_id));
        return mockJsonResponse(200, {
          day: DAILY_PACK.id,
          edition_code: DAILY_PACK.code,
          steps: DAILY_PACK.steps.map((s) => ({ name: s.name })),
          total_count: allPublicEntries.length,
          page: 1,
          page_size: 20,
          total_pages: 1,
          entries: allPublicEntries,
          me: {
            entry_id: 101,
            rank: 2,
            nickname: "Alex",
            points: 88,
            step_points: [28, 30, 30],
            step_labels: ["28", "30", "30"],
            total_time_seconds: 37.5,
          },
          pure_luck: {
            nickname: "Pure Luck",
            is_pure_luck: true,
            rank: 3,
            points: 82,
            step_points: [26, 28, 28],
            step_labels: ["26", "28", "28"],
            total_time_seconds: 0,
          },
        });
      }
      if (url.includes("/api/guess/return-forecast")) {
        return mockJsonResponse(200, { shown: false });
      }
      const reportMatch = url.match(/\/api\/guess\/entries\/(\d+)\/report/);
      if (reportMatch && method === "POST") {
        const entryId = Number(reportMatch[1]);
        const parsed = JSON.parse(String(init?.body ?? "{}")) as Record<string, unknown>;
        capturedReports.push({ url, headers: init?.headers, body: parsed });
        hiddenServerIds.add(entryId);
        return mockJsonResponse(200, { status: "reported", entry_id: entryId, day: DAILY_PACK.id });
      }
      return mockJsonResponse(404, {});
    }) as typeof fetch;

    await act(async () => {
      root?.render(<ChanceGame pack={DAILY_PACK} initialGroupCode={groupCode} isToday={true} />);
    });
    await waitForCondition(
      () =>
        host.querySelector('[data-testid="public-row-menu-303"]') !== null &&
        host.querySelector('[data-testid="public-row-menu-202"]') !== null &&
        host.querySelector('[data-testid="group-row-menu-202"]') !== null,
    );

    // 1. Report hidden behind compact row menu on other players' rows (public 202/303 and group 202), NOT on own row (101) or Pure Luck.
    expect(host.querySelector('[data-testid="public-report-303"]')).toBeNull();
    expect(host.querySelector('[data-testid="public-report-202"]')).toBeNull();
    expect(host.querySelector('[data-testid="group-report-202"]')).toBeNull();
    expect(host.querySelector('[data-testid="public-row-menu-101"]')).toBeNull();
    expect(host.querySelector('[data-testid="group-row-menu-101"]')).toBeNull();
    await act(async () => {
      (host.querySelector('[data-testid="public-row-menu-303"]') as HTMLButtonElement).click();
      (host.querySelector('[data-testid="group-row-menu-202"]') as HTMLButtonElement).click();
    });
    const pubReport303 = host.querySelector('[data-testid="public-report-303"]') as HTMLButtonElement;
    const grpReport202 = host.querySelector('[data-testid="group-report-202"]') as HTMLButtonElement;
    expect(pubReport303).not.toBeNull();
    expect(grpReport202).not.toBeNull();
    await act(async () => {
      (host.querySelector('[data-testid="public-row-menu-202"]') as HTMLButtonElement).click();
    });
    const pubReport202 = host.querySelector('[data-testid="public-report-202"]') as HTMLButtonElement;
    expect(pubReport202).not.toBeNull();
    expect(host.querySelector('[data-testid="public-report-101"]')).toBeNull();
    expect(host.querySelector('[data-testid="group-report-101"]')).toBeNull();
    const pureLuckRow = host.querySelector('[data-testid="public-board-pure-luck-row"]');
    expect(pureLuckRow).not.toBeNull();
    expect(pureLuckRow?.textContent).toContain("Random");
    expect(pureLuckRow?.querySelector("button")).toBeNull();

    // Tap size (>=44px) and light-mode contrast token checks, plus banned-copy check.
    expect(pubReport303.className).toContain("min-h-[44px]");
    expect(pubReport303.className).toContain("min-w-[44px]");
    expect(pubReport303.className).toContain("text-text-secondary-strong");
    expect(grpReport202.className).toContain("min-h-[44px]");
    expect(grpReport202.className).toContain("text-text-secondary-strong");
    expect(findBannedCopy(host.textContent ?? "").length).toBe(0);

    // 2. Public board two-tap flow -> POST /api/guess/entries/303/report with ONLY { day } (no group_code, no answers).
    await act(async () => {
      (host.querySelector('[data-testid="public-row-menu-303"]') as HTMLButtonElement).click();
    });
    await act(async () => {
      (host.querySelector('[data-testid="public-report-303"]') as HTMLButtonElement).click();
    });
    await waitForCondition(() => host.querySelector('[data-testid="board-report-confirm"]') !== null);
    const confirmBox = host.querySelector('[data-testid="board-report-confirm"]');
    expect(confirmBox?.textContent).toContain("Report RudeName for review?");

    const confirmYes = host.querySelector('[data-testid="board-report-confirm-yes"]') as HTMLButtonElement;
    expect(confirmYes.className).toContain("min-h-[44px]");
    await act(async () => {
      confirmYes.click();
    });
    await waitForCondition(() => host.querySelector('[data-testid="public-board-report-confirmed"]') !== null);

    expect(capturedReports.length).toBe(1);
    const pubCall = capturedReports[0];
    expect(pubCall.url).toContain("/api/guess/entries/303/report");
    expect(pubCall.headers).toEqual({ "Content-Type": "application/json" });
    expect(pubCall.body).toEqual({ day: DAILY_PACK.id });
    expect(Object.prototype.hasOwnProperty.call(pubCall.body, "group_code")).toBe(false);
    const pubSerialized = JSON.stringify(pubCall.body);
    expect(pubSerialized).not.toContain("guesses");
    expect(pubSerialized).not.toContain("answers");
    expect(pubSerialized).not.toContain("step_times");
    expect(pubSerialized).not.toContain(JSON.stringify(myAnswers));

    // Confirmation shown, row 303 hidden on public board.
    expect(host.querySelector('[data-testid="public-board-report-confirmed"]')?.textContent).toBe("Reported and hidden.");
    expect(host.querySelector('[data-testid="public-board-row-303"]')).toBeNull();

    // 3. Group board two-tap flow -> POST /api/guess/entries/202/report with { day, group_code }, hides from both boards.
    await act(async () => {
      grpReport202.click();
    });
    await waitForCondition(() => host.querySelector('[data-testid="board-report-confirm"]') !== null);
    const confirmGroupYes = host.querySelector('[data-testid="board-report-confirm-yes"]') as HTMLButtonElement;
    await act(async () => {
      confirmGroupYes.click();
    });
    await waitForCondition(() => host.querySelector('[data-testid="group-board-report-confirmed"]') !== null);

    expect(capturedReports.length).toBe(2);
    expect(capturedReports[1].url).toContain("/api/guess/entries/202/report");
    expect(capturedReports[1].body).toEqual({ day: DAILY_PACK.id, group_code: groupCode });
    expect(host.querySelector('[data-testid="group-board-report-confirmed"]')?.textContent).toBe("Reported and hidden.");
    expect(host.querySelector('[data-testid="step-table"]')?.textContent).not.toContain("Rowdy");
    expect(host.querySelector('[data-testid="public-board-row-202"]')).toBeNull();

    // 4. Stays hidden on remount while server hides it, and reappears when server restores (/unhide).
    await act(async () => {
      root?.render(<ChanceGame key="reloaded-hidden" pack={DAILY_PACK} initialGroupCode={groupCode} isToday={true} />);
    });
    await waitForCondition(() => host.querySelector('[data-testid="public-board-row-me"]') !== null);
    expect(host.querySelector('[data-testid="public-board-row-303"]')).toBeNull();

    hiddenServerIds.delete(303);
    await act(async () => {
      root?.render(<ChanceGame key="reloaded-restored" pack={DAILY_PACK} initialGroupCode={groupCode} isToday={true} />);
    });
    await waitForCondition(() => host.querySelector('[data-testid="public-board-row-303"]') !== null);
    expect(host.querySelector('[data-testid="public-board-row-303"]')?.textContent).toContain("RudeName");
  }, 15_000);

  it("maps 429 rate-limit and 404/500 errors cleanly without hiding the row and retries cleanly", async () => {
    const groupCode = "grp15010er";
    const myAnswers = DAILY_PACK.cards.map((c) => fullGuess(c));
    seedFinishedPlayer(groupCode, myAnswers, DAILY_PACK.steps.map(() => 5));
    let attempts = 0;

    globalThis.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = (init?.method ?? "GET").toUpperCase();
      if (url.includes(`/api/guess/groups/${groupCode}`) && method === "GET") {
        return mockJsonResponse(200, {
          day: DAILY_PACK.id,
          edition_code: DAILY_PACK.code,
          group_code: groupCode,
          entries: [
            {
              entry_id: 101,
              nickname: "Alex",
              answers: myAnswers,
              step_times: [5, 5, 5],
              points: 80,
              step_points: [25, 25, 30],
              total_time_seconds: 15,
            },
          ],
        });
      }
      if (url.includes("/api/guess/board")) {
        return mockJsonResponse(200, {
          day: DAILY_PACK.id,
          edition_code: DAILY_PACK.code,
          steps: DAILY_PACK.steps.map((s) => ({ name: s.name })),
          total_count: 2,
          page: 1,
          page_size: 20,
          total_pages: 1,
          entries: [
            {
              entry_id: 404,
              rank: 1,
              nickname: "BadName",
              points: 99,
              step_points: [33, 33, 33],
              step_labels: ["33", "33", "33"],
              total_time_seconds: 12,
            },
            {
              entry_id: 101,
              rank: 2,
              nickname: "Alex",
              points: 80,
              step_points: [25, 25, 30],
              step_labels: ["25", "25", "30"],
              total_time_seconds: 15,
            },
          ],
          me: {
            entry_id: 101,
            rank: 2,
            nickname: "Alex",
            points: 80,
            step_points: [25, 25, 30],
            step_labels: ["25", "25", "30"],
            total_time_seconds: 15,
          },
        });
      }
      if (url.includes("/api/guess/return-forecast")) {
        return mockJsonResponse(200, { shown: false });
      }
      if (url.includes("/api/guess/entries/404/report") && method === "POST") {
        attempts += 1;
        if (attempts === 1) {
          return mockJsonResponse(429, { detail: "Too many reports" });
        }
        if (attempts === 2) {
          return mockJsonResponse(404, { detail: "Entry not found on that board." });
        }
        return mockJsonResponse(200, { status: "reported", entry_id: 404, day: DAILY_PACK.id });
      }
      return mockJsonResponse(404, {});
    }) as typeof fetch;

    await act(async () => {
      root?.render(<ChanceGame pack={DAILY_PACK} initialGroupCode={groupCode} isToday={true} />);
    });
    await waitForCondition(() => host.querySelector('[data-testid="public-row-menu-404"]') !== null);

    await act(async () => {
      (host.querySelector('[data-testid="public-row-menu-404"]') as HTMLButtonElement).click();
    });
    await act(async () => {
      (host.querySelector('[data-testid="public-report-404"]') as HTMLButtonElement).click();
    });
    await waitForCondition(() => host.querySelector('[data-testid="board-report-confirm-yes"]') !== null);

    // First attempt 429 -> shows friendly rate-limit text, keeps confirm open and row visible.
    await act(async () => {
      (host.querySelector('[data-testid="board-report-confirm-yes"]') as HTMLButtonElement).click();
    });
    await waitForCondition(() => host.querySelector('[data-testid="board-report-error"]') !== null);
    expect(host.querySelector('[data-testid="board-report-error"]')?.textContent).toBe(
      "Too many reports right now. Please try again later.",
    );
    expect(host.querySelector('[data-testid="public-board-row-404"]')).not.toBeNull();
    expect(host.querySelector('[data-testid="board-report-confirm-yes"]')).not.toBeNull();

    // Second attempt 404 -> shows fallback retry text, row stays visible.
    await act(async () => {
      (host.querySelector('[data-testid="board-report-confirm-yes"]') as HTMLButtonElement).click();
    });
    await waitForCondition(
      () => host.querySelector('[data-testid="board-report-error"]')?.textContent === "Could not send that report right now. Try again.",
    );
    expect(host.querySelector('[data-testid="public-board-row-404"]')).not.toBeNull();

    // Third attempt 200 -> clears confirm, removes row, shows "Reported and hidden.".
    await act(async () => {
      (host.querySelector('[data-testid="board-report-confirm-yes"]') as HTMLButtonElement).click();
    });
    await waitForCondition(() => host.querySelector('[data-testid="public-board-report-confirmed"]') !== null);
    expect(attempts).toBe(3);
    expect(host.querySelector('[data-testid="board-report-confirm"]')).toBeNull();
    expect(host.querySelector('[data-testid="public-board-report-confirmed"]')?.textContent).toBe("Reported and hidden.");
    expect(host.querySelector('[data-testid="public-board-row-404"]')).toBeNull();
  }, 15_000);
});
