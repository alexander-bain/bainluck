/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot } from "react-dom/client";

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

import ChanceGame from "@/app/guess/ChanceGame";
import GuessPageClient from "@/app/guess/GuessPageClient";
import StartPageClient from "@/app/guess/start/StartPageClient";
import { BACKEND_AUTH_KEY } from "@/lib/firebase";
import { SIGNED_IN_MARKER } from "@/hooks/useAuth";
import { mergeGroupPlayers } from "@/lib/guess/api";
import { emptyEntry, fullGuess } from "@/lib/guess/engine";
import { GUESS_PACK } from "@/lib/guess/pack";
import {
  loadTodayPendingPlayHref,
  pacificTodayPackId,
  saveGame,
  savePendingGroup,
} from "@/lib/guess/storage";
import type { GamePack } from "@/lib/guess/types";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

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

async function waitForCondition(predicate: () => boolean, maxRounds = 35): Promise<void> {
  for (let i = 0; i < maxRounds; i++) {
    if (predicate()) return;
    await flushUi(1);
  }
}

describe("#15477 Call 283 — today's URL never names day, earlier finished day is look-only, round by link kept, own earlier entry appears once without Report or Hide", () => {
  const origFetch = globalThis.fetch;
  const origScrollTo = window.scrollTo;
  let host: HTMLDivElement;
  let root: ReturnType<typeof createRoot> | null = null;

  const TODAY_ID = "2025-11-18";
  const TODAY_PACK: GamePack = { ...GUESS_PACK, id: TODAY_ID, code: "p283today" };
  const EARLIER_DAY = "2025-11-15";
  const EARLIER_PACK: GamePack = { ...GUESS_PACK, id: EARLIER_DAY, code: "p283past" };

  beforeEach(() => {
    jest.useFakeTimers({
      doNotFake: ["nextTick", "setImmediate", "clearImmediate", "setTimeout", "clearTimeout", "queueMicrotask"],
      now: new Date("2025-11-18T19:00:00Z"),
    });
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
    jest.useRealTimers();
  });

  it("Rule 1: today's game address never names day across pending group links, restored tabs, completed results, and Start door", async () => {
    expect(pacificTodayPackId(new Date())).toBe(TODAY_ID);
    savePendingGroup(TODAY_ID, "grpruleone1");
    expect(loadTodayPendingPlayHref()).toBe("/guess?group=grpruleone1");

    const replaceSpy = jest.spyOn(window.history, "replaceState");

    const myGuesses = TODAY_PACK.cards.map((c) => fullGuess(c));
    globalThis.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = (init?.method ?? "GET").toUpperCase();
      if (url.includes("/api/guess/today")) {
        return mockJsonResponse(200, {
          day: TODAY_ID,
          today_day: TODAY_ID,
          is_today: true,
          edition_code: TODAY_PACK.code,
          frozen_at: `${TODAY_ID}T12:00:00Z`,
          pack: TODAY_PACK,
        });
      }
      if (url.includes("/api/guess/groups/grpruleone1") && method === "GET") {
        return mockJsonResponse(200, {
          day: TODAY_ID,
          edition_code: TODAY_PACK.code,
          group_code: "grpruleone1",
          entries: [
            {
              entry_id: 501,
              nickname: "Maya",
              answers: myGuesses,
              step_times: [8, 8, 8],
              points: 110,
              step_points: [35, 35, 40],
              total_time_seconds: 24,
            },
          ],
        });
      }
      if (url.includes("/api/guess/board")) {
        return mockJsonResponse(200, {
          day: TODAY_ID,
          edition_code: TODAY_PACK.code,
          steps: TODAY_PACK.steps.map((s) => ({ name: s.name })),
          total_count: 1,
          page: 1,
          page_size: 20,
          total_pages: 1,
          entries: [],
          me: null,
        });
      }
      return mockJsonResponse(200, {});
    }) as typeof fetch;

    try {
      // 1a. Bare `/guess` restores the remembered group as `?group=grpruleone1` without `&day=`.
      window.history.replaceState(null, "", "/guess");
      replaceSpy.mockClear();
      await act(async () => {
        root?.render(<GuessPageClient />);
      });
      await waitForCondition(() => host.querySelector('[data-testid="earlier-players"]') !== null);
      const restoredCall = replaceSpy.mock.calls.find((call) => String(call[2] ?? "").includes("group=grpruleone1"));
      expect(restoredCall?.[2]).toBe("/guess?group=grpruleone1");
      expect(new URL(window.location.href).searchParams.has("day")).toBe(false);

      // 1b. If today's tab somehow held `?group=...&day=<today>`, `day` is stripped once `is_today` is confirmed.
      window.history.replaceState(null, "", `/guess?group=grpruleone1&day=${TODAY_ID}`);
      replaceSpy.mockClear();
      await act(async () => {
        root?.render(<GuessPageClient key="pinned-today" />);
      });
      await waitForCondition(() => replaceSpy.mock.calls.length > 0);
      expect(new URL(window.location.href).searchParams.get("group")).toBe("grpruleone1");
      expect(new URL(window.location.href).searchParams.has("day")).toBe(false);

      // 1c. Finishing today's game restores `/guess?group=...` without `day` and `StartPageClient`'s "See today's game" has no `day`.
      const sam = { ...emptyEntry(TODAY_PACK, "Sam", "here"), entryId: 502, guesses: myGuesses, times: [8, 8, 8] };
      saveGame({
        packId: TODAY_ID,
        groupCode: "grpruleone1",
        joinedGroups: ["grpruleone1"],
        phase: "results",
        index: TODAY_PACK.cards.length - 1,
        turn: 0,
        here: [sam],
        link: [],
      });
      replaceSpy.mockClear();
      await act(async () => {
        root?.render(<ChanceGame pack={TODAY_PACK} isToday={true} />);
      });
      await waitForCondition(() => host.querySelector('[data-testid="results"]') !== null);
      expect(host.querySelector('[data-testid="daily-next-cards-note"]')?.textContent).toMatch(
        /^New cards in \d+ hours?\.$/,
      );
      expect(new URL(window.location.href).searchParams.get("group")).toBe("grpruleone1");
      expect(new URL(window.location.href).searchParams.has("day")).toBe(false);

      await act(async () => {
        root?.render(<StartPageClient />);
      });
      await waitForCondition(() => host.querySelector('[data-testid="start-today"]')?.textContent === "See today's game");
      const seeTodayHref = (host.querySelector('[data-testid="start-today"]') as HTMLAnchorElement).href;
      expect(new URL(seeTodayHref).searchParams.has("day")).toBe(false);
    } finally {
      replaceSpy.mockRestore();
    }
  }, 15_000);

  it("Rule 2: earlier finished day shows results + board with 'This is Nov 15's game.' + main 'Play today's cards' button and no second game", async () => {
    const myGuesses = EARLIER_PACK.cards.map((c) => fullGuess(c));
    const devon = { ...emptyEntry(EARLIER_PACK, "Devon", "here"), entryId: 701, guesses: myGuesses, times: [9, 9, 9] };
    saveGame({
      packId: EARLIER_DAY,
      groupCode: "grppast283",
      joinedGroups: ["grppast283"],
      phase: "results",
      index: EARLIER_PACK.cards.length - 1,
      turn: 0,
      here: [devon],
      link: [],
    });

    globalThis.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/guess/today")) {
        return mockJsonResponse(200, {
          day: EARLIER_DAY,
          today_day: TODAY_ID,
          is_today: false,
          edition_code: EARLIER_PACK.code,
          frozen_at: `${EARLIER_DAY}T12:00:00Z`,
          pack: EARLIER_PACK,
        });
      }
      if (url.includes("/api/guess/groups/grppast283")) {
        return mockJsonResponse(200, {
          day: EARLIER_DAY,
          edition_code: EARLIER_PACK.code,
          group_code: "grppast283",
          entries: [
            {
              entry_id: 701,
              nickname: "Devon",
              answers: myGuesses,
              step_times: [9, 9, 9],
              points: 105,
              step_points: [35, 35, 35],
              total_time_seconds: 27,
            },
          ],
        });
      }
      if (url.includes("/api/guess/board")) {
        return mockJsonResponse(200, {
          day: EARLIER_DAY,
          edition_code: EARLIER_PACK.code,
          steps: EARLIER_PACK.steps.map((s) => ({ name: s.name })),
          total_count: 1,
          page: 1,
          page_size: 20,
          total_pages: 1,
          entries: [
            {
              entry_id: 701,
              rank: 1,
              nickname: "Devon",
              points: 105,
              step_points: [35, 35, 35],
              step_labels: ["35", "35", "35"],
              total_time_seconds: 27,
            },
          ],
          me: {
            entry_id: 701,
            rank: 1,
            nickname: "Devon",
            points: 105,
            step_points: [35, 35, 35],
            step_labels: ["35", "35", "35"],
            total_time_seconds: 27,
          },
        });
      }
      return mockJsonResponse(200, {});
    }) as typeof fetch;

    window.history.replaceState(null, "", `/guess?group=grppast283&day=${EARLIER_DAY}`);
    await act(async () => {
      root?.render(<GuessPageClient />);
    });
    await waitForCondition(
      () =>
        host.querySelector('[data-testid="results"]') !== null &&
        host.querySelector('[data-testid="public-board-row-me"]') !== null,
    );

    const resultsEl = host.querySelector('[data-testid="results"]') as HTMLElement;
    const banner = host.querySelector('[data-testid="earlier-day-banner"]') as HTMLElement;
    expect(banner).not.toBeNull();
    // Banner sits first inside results, ahead of the game content, with the ruled wording + main button.
    expect(resultsEl.firstElementChild).toBe(banner);
    expect(banner.textContent).toContain("This is Nov 15's game.");
    expect(banner.textContent).not.toContain("You are viewing Nov 15's cards and board.");
    const playTodayBtn = banner.querySelector('[data-testid="today-link"]') as HTMLAnchorElement;
    expect(playTodayBtn).not.toBeNull();
    expect(playTodayBtn.textContent).toBe("Play today's cards");
    expect(playTodayBtn.getAttribute("href")).toBe("/guess?from=start");
    expect(playTodayBtn.className).toContain("bg-text-primary");
    expect(playTodayBtn.className).toContain("w-full");

    expect(host.querySelector('[data-testid="step-table"]')).not.toBeNull();
    expect(host.querySelector('[data-testid="public-board"]')?.textContent).toContain("Everyone on Nov 15");
    expect(host.querySelector('[data-testid="again-button"]')).toBeNull();
    expect(host.querySelector('[data-testid="daily-next-cards-note"]')).toBeNull();
  }, 15_000);

  it("Rule 3: unplayed browser opening an earlier day via friend's link can still play it", async () => {
    const mayaGuesses = EARLIER_PACK.cards.map((c) => fullGuess(c));
    globalThis.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/guess/today")) {
        return mockJsonResponse(200, {
          day: EARLIER_DAY,
          today_day: TODAY_ID,
          is_today: false,
          edition_code: EARLIER_PACK.code,
          frozen_at: `${EARLIER_DAY}T12:00:00Z`,
          pack: EARLIER_PACK,
        });
      }
      if (url.includes("/api/guess/groups/grplink283")) {
        return mockJsonResponse(200, {
          day: EARLIER_DAY,
          edition_code: EARLIER_PACK.code,
          group_code: "grplink283",
          entries: [
            {
              entry_id: 801,
              nickname: "Maya",
              answers: mayaGuesses,
              step_times: [7, 7, 7],
              points: 112,
              step_points: [36, 36, 40],
              total_time_seconds: 21,
            },
          ],
        });
      }
      return mockJsonResponse(200, {});
    }) as typeof fetch;

    window.history.replaceState(null, "", `/guess?c=invite&group=grplink283&day=${EARLIER_DAY}&n=Maya`);
    await act(async () => {
      root?.render(<GuessPageClient />);
    });
    await waitForCondition(() => host.querySelector('[data-testid="start-button"]') !== null);

    expect(new URL(window.location.href).searchParams.get("day")).toBe(EARLIER_DAY);
    expect(host.querySelector('[data-testid="earlier-players"]')?.textContent).toContain("Maya");
    const startBtn = host.querySelector('[data-testid="start-button"]') as HTMLButtonElement;
    expect(startBtn).not.toBeNull();

    await act(async () => {
      startBtn.click();
    });
    await flushUi();
    expect(host.querySelector('[data-testid="start-button"]')).toBeNull();
  }, 15_000);

  it("Rule 4: browser's own earlier game appears once in step table, and Report and Hide never appear on any own entry", async () => {
    const firstGuesses = TODAY_PACK.cards.map((c) => fullGuess(c));
    const secondGuesses = TODAY_PACK.cards.map((c, idx) => (idx < 10 ? 0 : 42));
    const otherGuesses = TODAY_PACK.cards.map((c, idx) => (c.kind === "chance" ? (idx * 7 + 15) % 90 : idx % 2));

    const firstServer = { ...emptyEntry(TODAY_PACK, "Player 4821", "server"), entryId: 101, guesses: firstGuesses, times: [5, 5, 5] };
    // Even if a pre-fix local entry in `link` carries `"You"` with identical guesses and no entryId, `mergeGroupPlayers` + `ChanceGame` keep only the server row.
    const staleUnnamedLink = { ...emptyEntry(TODAY_PACK, "You", "link"), guesses: firstGuesses, times: [5, 5, 5] };
    const secondHere = { ...emptyEntry(TODAY_PACK, "Maya", "here"), entryId: 102, guesses: secondGuesses, times: [6, 6, 6] };

    expect(
      mergeGroupPlayers([secondHere], [firstServer], [{ ...staleUnnamedLink, entryId: 101 }]).map((p) => p.name),
    ).toEqual(["Maya", "Player 4821"]);

    saveGame({
      packId: TODAY_ID,
      groupCode: "grpown283",
      joinedGroups: ["grpown283"],
      phase: "results",
      index: TODAY_PACK.cards.length - 1,
      turn: 0,
      here: [secondHere],
      link: [staleUnnamedLink],
    });

    // Simulate admin session so Hide controls are active on non-own human rows.
    window.localStorage.setItem(SIGNED_IN_MARKER, "true");
    window.localStorage.setItem(
      BACKEND_AUTH_KEY,
      JSON.stringify({
        uid: "admin-283",
        email: "alex@bainluck.com",
        displayName: "Alex",
        photoURL: null,
        idToken: "admin-jwt-283",
        expiresAt: Date.now() + 3_600_000,
      }),
    );

    globalThis.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/guess/admin/hidden")) {
        return mockJsonResponse(200, { authorized: true, entries: [] });
      }
      if (url.includes("/api/guess/groups/grpown283")) {
        return mockJsonResponse(200, {
          day: TODAY_ID,
          edition_code: TODAY_PACK.code,
          group_code: "grpown283",
          entries: [
            {
              entry_id: 101,
              nickname: "Player 4821",
              answers: firstGuesses,
              step_times: [5, 5, 5],
              points: 100,
              step_points: [30, 35, 35],
              total_time_seconds: 15,
            },
            {
              entry_id: 102,
              nickname: "Maya",
              answers: secondGuesses,
              step_times: [6, 6, 6],
              points: 95,
              step_points: [30, 30, 35],
              total_time_seconds: 18,
            },
            {
              entry_id: 202,
              nickname: "Devon",
              answers: otherGuesses,
              step_times: [8, 8, 8],
              points: 90,
              step_points: [30, 30, 30],
              total_time_seconds: 24,
            },
          ],
        });
      }
      if (url.includes("/api/guess/board")) {
        return mockJsonResponse(200, {
          day: TODAY_ID,
          edition_code: TODAY_PACK.code,
          steps: TODAY_PACK.steps.map((s) => ({ name: s.name })),
          total_count: 4,
          page: 1,
          page_size: 20,
          total_pages: 1,
          entries: [
            { entry_id: 101, rank: 1, nickname: "Player 4821", points: 100, step_points: [30, 35, 35], step_labels: ["30", "35", "35"], total_time_seconds: 15 },
            { entry_id: 102, rank: 2, nickname: "Maya", points: 95, step_points: [30, 30, 35], step_labels: ["30", "30", "35"], total_time_seconds: 18 },
            { entry_id: 202, rank: 3, nickname: "Devon", points: 90, step_points: [30, 30, 30], step_labels: ["30", "30", "30"], total_time_seconds: 24 },
            { entry_id: 203, rank: 4, nickname: "Cedar Wren", points: 85, step_points: [25, 30, 30], step_labels: ["25", "30", "30"], total_time_seconds: 29 },
          ],
          me: { entry_id: 102, rank: 2, nickname: "Maya", points: 95, step_points: [30, 30, 35], step_labels: ["30", "30", "35"], total_time_seconds: 18 },
        });
      }
      return mockJsonResponse(200, {});
    }) as typeof fetch;

    await act(async () => {
      root?.render(<ChanceGame pack={TODAY_PACK} initialGroupCode="grpown283" isToday={true} />);
    });
    await waitForCondition(
      () =>
        host.querySelector('[data-testid="group-row-menu-202"]') !== null &&
        host.querySelector('[data-testid="public-row-menu-202"]') !== null,
    );

    const stepRows = Array.from(host.querySelectorAll('[data-testid="step-table"] tbody tr'));
    const youNameCells = stepRows.filter((tr) =>
      Array.from(tr.querySelectorAll("td span")).some((el) => el.textContent?.trim() === "You"),
    );
    expect(youNameCells).toHaveLength(1);
    expect(host.querySelector('[data-testid="step-table"]')?.textContent ?? "").not.toContain("Player 4821");

    // Own current (102) and own earlier (101) rows NEVER get row menu / Report or Hide on either board.
    expect(host.querySelector('[data-testid="group-row-menu-101"]')).toBeNull();
    expect(host.querySelector('[data-testid="group-row-menu-102"]')).toBeNull();
    expect(host.querySelector('[data-testid="public-row-menu-101"]')).toBeNull();
    expect(host.querySelector('[data-testid="public-row-menu-102"]')).toBeNull();
    expect(host.querySelector('[data-testid="group-report-101"]')).toBeNull();
    expect(host.querySelector('[data-testid="group-hide-101"]')).toBeNull();
    expect(host.querySelector('[data-testid="group-report-102"]')).toBeNull();
    expect(host.querySelector('[data-testid="group-hide-102"]')).toBeNull();
    expect(host.querySelector('[data-testid="public-report-101"]')).toBeNull();
    expect(host.querySelector('[data-testid="public-hide-101"]')).toBeNull();
    expect(host.querySelector('[data-testid="public-report-102"]')).toBeNull();
    expect(host.querySelector('[data-testid="public-hide-102"]')).toBeNull();

    // Other person's row (202 Devon) keeps Report and Hide behind one compact row menu on both boards.
    expect(host.querySelector('[data-testid="group-report-202"]')).toBeNull();
    expect(host.querySelector('[data-testid="group-hide-202"]')).toBeNull();
    expect(host.querySelector('[data-testid="public-report-202"]')).toBeNull();
    expect(host.querySelector('[data-testid="public-hide-202"]')).toBeNull();
    await act(async () => {
      host.querySelector<HTMLButtonElement>('[data-testid="group-row-menu-202"]')?.click();
      host.querySelector<HTMLButtonElement>('[data-testid="public-row-menu-202"]')?.click();
    });
    expect(host.querySelector('[data-testid="group-report-202"]')).not.toBeNull();
    expect(host.querySelector('[data-testid="group-hide-202"]')).not.toBeNull();
    expect(host.querySelector('[data-testid="public-report-202"]')).not.toBeNull();
    expect(host.querySelector('[data-testid="public-hide-202"]')).not.toBeNull();
  }, 15_000);
});
