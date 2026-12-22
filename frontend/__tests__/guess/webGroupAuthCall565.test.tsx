/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

jest.mock("@/lib/analytics/core", () => ({
  trackEvent: jest.fn(),
}));

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

jest.mock("@/lib/guess/winChance", () => ({
  winChances: (_pack: unknown, entries: unknown[]) =>
    entries.length === 0 ? [] : entries.map(() => 1 / entries.length),
  winChanceHistory: (_pack: unknown, entries: unknown[], upTo: number) =>
    Array.from({ length: upTo + 1 }, () =>
      entries.length === 0 ? [] : entries.map(() => 1 / entries.length),
    ),
}));

let mockAuthState = {
  user: { uid: "devon-uid", email: "devon@example.com", displayName: "Devon" } as {
    uid: string;
    email?: string | null;
    displayName?: string | null;
  } | null,
  isLoading: false,
  isAuthenticated: true,
  isAuthAvailable: true,
  authError: null as string | null,
  signInWithGoogle: jest.fn(),
  signInWithApple: jest.fn(),
  signOut: jest.fn(),
  getToken: jest.fn(async (): Promise<string | null> => "tok-devon-565"),
};

jest.mock("@/components/AuthProvider", () => ({
  useOptionalAuthContext: () => mockAuthState,
}));

jest.mock("@/lib/firebase", () => ({
  BACKEND_AUTH_KEY: "bainluck_backendAuth",
  preloadFirebaseAuth: jest.fn(async () => {}),
  getIdTokenAfterAuthReady: jest.fn(async () =>
    mockAuthState.isAuthenticated ? "tok-devon-565" : null,
  ),
}));

import ChanceGame from "@/app/guess/ChanceGame";
import { emptyEntry, fullGuess } from "@/lib/guess/engine";
import { GUESS_PACK } from "@/lib/guess/pack";
import { saveGame } from "@/lib/guess/storage";
import type { GamePack } from "@/lib/guess/types";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const DAY_TEST: GamePack = { ...GUESS_PACK, id: "2025-11-18", code: "p565" };

function mockJsonResponse(status: number, body: unknown): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
  } as unknown as Response;
}

function getHeader(headers: HeadersInit | undefined, name: string): string | undefined {
  if (!headers) return undefined;
  if (headers instanceof Headers) return headers.get(name) ?? undefined;
  if (Array.isArray(headers)) {
    const found = headers.find(([k]) => k.toLowerCase() === name.toLowerCase());
    return found?.[1];
  }
  const key = Object.keys(headers).find((k) => k.toLowerCase() === name.toLowerCase());
  return key ? (headers as Record<string, string>)[key] : undefined;
}

async function flushUi(rounds = 6): Promise<void> {
  for (let i = 0; i < rounds; i += 1) {
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
      await Promise.resolve();
    });
  }
}

async function waitForCondition(predicate: () => boolean, maxRounds = 45): Promise<void> {
  for (let i = 0; i < maxRounds; i += 1) {
    if (predicate()) return;
    await flushUi(1);
  }
}

function buildFixtures() {
  const devonGuesses = DAY_TEST.cards.map((c) => fullGuess(c));
  const mayaGuesses = DAY_TEST.cards.map((c) => {
    const g = fullGuess(c);
    return g === 0 ? 1 : g - 1;
  });
  const samGuesses = DAY_TEST.cards.map((c) => {
    const g = fullGuess(c);
    return g <= 1 ? g + 2 : g - 2;
  });
  const devonAnswers = DAY_TEST.cards.map((c, idx) => ({
    card_index: idx,
    card_id: c.id,
    step_index: Math.floor(idx / DAY_TEST.perRound),
    guess_value: devonGuesses[idx],
    abs_error: 0,
    signed_bias: 0,
    is_correct: true,
    points: 10,
  }));
  const devonNamed = {
    ...emptyEntry(DAY_TEST, "Devon", "here"),
    guesses: devonGuesses,
    times: [4, 5, 6],
  };
  const devonUnnamed = {
    ...emptyEntry(DAY_TEST, "You", "here"),
    guesses: devonGuesses,
    times: [4, 5, 6],
  };
  const samNamed = {
    ...emptyEntry(DAY_TEST, "Sam", "here"),
    guesses: samGuesses,
    times: [5, 5, 5],
  };
  const devonBoardRow = {
    entry_id: 101,
    nickname: "Devon",
    answers: devonGuesses,
    step_times: [4, 5, 6],
    points: 225,
    step_points: [50, 75, 100],
    step_labels: ["5 of 5", "5 of 5", "100"],
    total_time_seconds: 15,
  };
  const mayaBoardRow = {
    entry_id: 203,
    nickname: "Maya",
    answers: mayaGuesses,
    step_times: [5, 5, 6],
    points: 160,
    step_points: [40, 60, 60],
    step_labels: ["4 of 5", "4 of 5", "60"],
    total_time_seconds: 16,
  };
  const samBoardRow = {
    entry_id: 205,
    nickname: "Sam",
    answers: samGuesses,
    step_times: [5, 5, 5],
    points: 130,
    step_points: [30, 50, 50],
    step_labels: ["3 of 5", "3 of 5", "50"],
    total_time_seconds: 15,
  };
  const makePublicBoard = (entryParam: string | null) => {
    const devonPublic = {
      entry_id: 101,
      rank: 1,
      nickname: "Devon",
      points: 225,
      step_points: [50, 75, 100],
      step_labels: ["5 of 5", "5 of 5", "100"],
      total_time_seconds: 15,
    };
    return {
      day: DAY_TEST.id,
      edition_code: DAY_TEST.code,
      steps: DAY_TEST.steps.map((s) => ({ name: s.name })),
      total_count: 3,
      page: 1,
      page_size: 20,
      total_pages: 1,
      entries: [
        devonPublic,
        {
          entry_id: 203,
          rank: 2,
          nickname: "Maya",
          points: 160,
          step_points: [40, 60, 60],
          step_labels: ["4 of 5", "4 of 5", "60"],
          total_time_seconds: 16,
        },
        {
          entry_id: 204,
          rank: 3,
          nickname: "Alex",
          points: 140,
          step_points: [40, 50, 50],
          step_labels: ["4 of 5", "3 of 5", "50"],
          total_time_seconds: 18,
        },
      ],
      me: entryParam === "101" ? devonPublic : null,
    };
  };
  return {
    devonGuesses,
    devonAnswers,
    devonNamed,
    devonUnnamed,
    samNamed,
    devonBoardRow,
    mayaBoardRow,
    samBoardRow,
    makePublicBoard,
  };
}

describe("Call 565 — optional Authorization: Bearer on Web Daily group submits", () => {
  const origFetch = globalThis.fetch;
  const origScrollTo = window.scrollTo;
  let host: HTMLDivElement;
  let root: Root | null = null;

  beforeEach(() => {
    jest.useFakeTimers({
      doNotFake: ["nextTick", "setImmediate", "clearImmediate", "setTimeout", "clearTimeout", "queueMicrotask"],
      now: new Date("2025-11-18T19:00:00Z"),
    });
    window.localStorage.clear();
    window.sessionStorage.clear();
    window.history.replaceState(null, "", "/guess?g=crew222222");
    window.scrollTo = jest.fn();
    mockAuthState = {
      user: { uid: "devon-uid", email: "devon@example.com", displayName: "Devon" },
      isLoading: false,
      isAuthenticated: true,
      isAuthAvailable: true,
      authError: null,
      signInWithGoogle: jest.fn(),
      signInWithApple: jest.fn(),
      signOut: jest.fn(),
      getToken: jest.fn(async (): Promise<string | null> => "tok-devon-565"),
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
    window.scrollTo = origScrollTo;
    window.localStorage.clear();
    window.sessionStorage.clear();
    jest.useRealTimers();
  });

  async function triggerAddIfOffered(container: HTMLElement): Promise<void> {
    await waitForCondition(() => Boolean(container.querySelector('[data-testid="add-my-game-btn"]')));
    const btn = container.querySelector('[data-testid="add-my-game-btn"]') as HTMLButtonElement | null;
    if (btn) {
      await act(async () => {
        btn.click();
      });
    }
  }

  function assertSingleSelfOnBoardsAndGraphs(container: HTMLElement) {
    expect(container.querySelector('[data-testid="add-my-game-btn"]')).toBeNull();
    const publicMeRows = container.querySelectorAll('[data-testid="public-board-row-me"]');
    expect(publicMeRows).toHaveLength(1);
    expect(container.querySelector('[data-testid="public-board-you-badge"]')?.textContent).toBe("You");
    expect(container.querySelector('[data-testid="public-board-place"]')?.textContent).toBe("You finished 1st of 3.");

    const groupTable = Array.from(container.querySelectorAll("table")).find(
      (t) => t.getAttribute("data-testid") !== "public-board-table",
    );
    expect(groupTable).toBeDefined();
    const groupRowsText = Array.from(groupTable!.querySelectorAll("tbody tr")).map((r) => r.textContent ?? "");
    expect(groupRowsText.filter((txt) => txt.startsWith("You"))).toHaveLength(1);

    const pointsSvg = container.querySelector('svg[aria-label="Points, card by card"]');
    const chanceSvg = container.querySelector('svg[aria-label="Chance of winning, card by card"]');
    expect(pointsSvg).not.toBeNull();
    expect(chanceSvg).not.toBeNull();
    const pointsLabels = Array.from(pointsSvg?.querySelectorAll("text") ?? []).map((n) => (n.textContent ?? "").trim());
    const chanceLabels = Array.from(chanceSvg?.querySelectorAll("text") ?? []).map((n) => (n.textContent ?? "").trim());
    expect(pointsLabels.filter((t) => /^You(\s|$)/.test(t))).toHaveLength(1);
    expect(chanceLabels.filter((t) => /^You(\s|$)/.test(t))).toHaveLength(1);
  }

  it.each(["unnamed", "named"] as const)(
    "signed-in lost-201 retry (%s) attaches Authorization: Bearer and fresh device shows one self everywhere",
    async (mode) => {
      const fx = buildFixtures();
      const postCalls: Array<{ nickname: string; authHeader: string | undefined }> = [];
      let entryAttempts = 0;

      saveGame({
        packId: DAY_TEST.id,
        phase: "results",
        index: DAY_TEST.cards.length - 1,
        turn: 0,
        here: [mode === "unnamed" ? fx.devonUnnamed : fx.devonNamed],
        link: [],
        groupCode: "crew222222",
      });

      globalThis.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = typeof input === "string" ? input : input.toString();
        const method = (init?.method ?? "GET").toUpperCase();
        if (url.includes("/api/guess/me/games") || url.includes("/api/guess/my/games")) {
          if (method === "POST") return mockJsonResponse(201, { ok: true });
          return mockJsonResponse(200, { day: DAY_TEST.id, daily_streak: 1, daily_played: false, daily_game: null, games: [] });
        }
        if (url.includes("/api/guess/groups/crew222222/entries") && method === "POST") {
          entryAttempts += 1;
          const body = JSON.parse(String(init?.body ?? "{}")) as { nickname: string };
          postCalls.push({
            nickname: body.nickname,
            authHeader: getHeader(init?.headers, "Authorization"),
          });
          if (entryAttempts === 1) {
            // Simulate lost 201 reply on first attempt.
            throw new TypeError("Failed to fetch");
          }
          return mockJsonResponse(200, {
            day: DAY_TEST.id,
            edition_code: DAY_TEST.code,
            group_code: "crew222222",
            entry_id: 101,
            entries: [fx.devonBoardRow, fx.mayaBoardRow],
          });
        }
        if (url.includes("/api/guess/groups/crew222222")) {
          return mockJsonResponse(200, {
            day: DAY_TEST.id,
            edition_code: DAY_TEST.code,
            group_code: "crew222222",
            entries: [fx.mayaBoardRow],
          });
        }
        if (url.includes("/api/guess/board")) {
          const u = new URL(url, "http://localhost");
          return mockJsonResponse(200, fx.makePublicBoard(u.searchParams.get("entry_id")));
        }
        return mockJsonResponse(200, {});
      });

      await act(async () => {
        root?.render(<ChanceGame pack={DAY_TEST} isToday={true} initialGroupCode="crew222222" />);
      });
      await waitForCondition(() => Boolean(host.querySelector('[data-testid="add-my-game-btn"]')) || postCalls.length >= 1);
      const addFirst = host.querySelector('[data-testid="add-my-game-btn"]') as HTMLButtonElement | null;
      if (addFirst) { await act(async () => { addFirst.click(); }); }
      await waitForCondition(() => postCalls.length >= 1);
      await waitForCondition(() => Boolean(host.querySelector('[data-testid="try-save-again-btn"]')) || postCalls.length >= 2);

      const retryBtn = host.querySelector('[data-testid="try-save-again-btn"]') as HTMLButtonElement | null;
      if (retryBtn) {
        await act(async () => {
          retryBtn.click();
        });
        await waitForCondition(() => postCalls.length >= 2);
      }

      expect(postCalls.length).toBeGreaterThanOrEqual(1);
      for (const call of postCalls) {
        expect(call.authHeader).toBe("Bearer tok-devon-565");
      }

      // Now simulate fresh-device reopen reading back #16329's persisted board_entry_id + group_code.
      await act(async () => {
        root?.unmount();
      });
      window.localStorage.clear();
      window.sessionStorage.clear();
      root = createRoot(host);

      globalThis.fetch = jest.fn(async (input: RequestInfo | URL) => {
        const url = typeof input === "string" ? input : input.toString();
        if (url.includes("/api/guess/me/games") || url.includes("/api/guess/my/games")) {
          return mockJsonResponse(200, {
            day: DAY_TEST.id,
            daily_streak: 1,
            daily_played: true,
            daily_game: {
              id: 501,
              game_kind: "daily",
              day_pt: DAY_TEST.id,
              client_game_id: `web-daily-${DAY_TEST.id}`,
              edition_code: DAY_TEST.code,
              board_entry_id: 101,
              score: 225,
              correct_count: 15,
              cards_count: 15,
              avg_miss: 0,
              step_times: [4, 5, 6],
              meta_json: { source: "live", group_code: "crew222222" },
              completed_at: `${DAY_TEST.id}T12:00:00Z`,
              answers: fx.devonAnswers,
            },
            games: [],
          });
        }
        if (url.includes("/api/guess/groups/crew222222")) {
          return mockJsonResponse(200, {
            day: DAY_TEST.id,
            edition_code: DAY_TEST.code,
            group_code: "crew222222",
            entries: [fx.devonBoardRow, fx.mayaBoardRow],
          });
        }
        if (url.includes("/api/guess/board")) {
          const u = new URL(url, "http://localhost");
          return mockJsonResponse(200, fx.makePublicBoard(u.searchParams.get("entry_id")));
        }
        return mockJsonResponse(200, {});
      });

      await act(async () => {
        root?.render(<ChanceGame pack={DAY_TEST} isToday={true} initialGroupCode="crew222222" />);
      });
      await waitForCondition(() => Boolean(host.querySelector('[data-testid="public-board-row-me"]')));
      await flushUi(6);

      assertSingleSelfOnBoardsAndGraphs(host);
    },
  );

  it("signed-in Add after restore attaches Authorization: Bearer and fresh device shows one self everywhere", async () => {
    const fx = buildFixtures();
    const postCalls: Array<{ authHeader: string | undefined }> = [];
    let linkedOnServer = false;

    globalThis.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = (init?.method ?? "GET").toUpperCase();
      if (url.includes("/api/guess/me/games") || url.includes("/api/guess/my/games")) {
        return mockJsonResponse(200, {
          day: DAY_TEST.id,
          daily_streak: 1,
          daily_played: true,
          daily_game: {
            id: 501,
            game_kind: "daily",
            day_pt: DAY_TEST.id,
            client_game_id: `web-daily-${DAY_TEST.id}`,
            edition_code: DAY_TEST.code,
            board_entry_id: linkedOnServer ? 101 : null,
            score: 225,
            correct_count: 15,
            cards_count: 15,
            avg_miss: 0,
            step_times: [4, 5, 6],
            meta_json: linkedOnServer ? { source: "live", group_code: "crew222222" } : { source: "live" },
            completed_at: `${DAY_TEST.id}T12:00:00Z`,
            answers: fx.devonAnswers,
          },
          games: [],
        });
      }
      if (url.includes("/api/guess/groups/crew222222/entries") && method === "POST") {
        const authHeader = getHeader(init?.headers, "Authorization");
        postCalls.push({ authHeader });
        if (authHeader === "Bearer tok-devon-565") {
          linkedOnServer = true;
        }
        return mockJsonResponse(201, {
          day: DAY_TEST.id,
          edition_code: DAY_TEST.code,
          group_code: "crew222222",
          entry_id: 101,
          entry_key: "k101",
          entries: [fx.devonBoardRow, fx.mayaBoardRow],
        });
      }
      if (url.includes("/api/guess/groups/crew222222")) {
        return mockJsonResponse(200, {
          day: DAY_TEST.id,
          edition_code: DAY_TEST.code,
          group_code: "crew222222",
          entries: linkedOnServer ? [fx.devonBoardRow, fx.mayaBoardRow] : [fx.mayaBoardRow],
        });
      }
      if (url.includes("/api/guess/board")) {
        const u = new URL(url, "http://localhost");
        return mockJsonResponse(200, fx.makePublicBoard(u.searchParams.get("entry_id")));
      }
      return mockJsonResponse(200, {});
    });

    await act(async () => {
      root?.render(<ChanceGame pack={DAY_TEST} isToday={true} initialGroupCode="crew222222" />);
    });
    await waitForCondition(() => Boolean(host.querySelector('[data-testid="add-my-game-btn"]')));

    const addBtn = host.querySelector('[data-testid="add-my-game-btn"]') as HTMLButtonElement;
    await act(async () => {
      addBtn.click();
    });
    await waitForCondition(() => postCalls.length === 1);
    expect(postCalls[0].authHeader).toBe("Bearer tok-devon-565");
    expect(linkedOnServer).toBe(true);

    // Reopen on an empty device against the updated server readback.
    await act(async () => {
      root?.unmount();
    });
    window.localStorage.clear();
    window.sessionStorage.clear();
    root = createRoot(host);

    await act(async () => {
      root?.render(<ChanceGame pack={DAY_TEST} isToday={true} initialGroupCode="crew222222" />);
    });
    await waitForCondition(() => Boolean(host.querySelector('[data-testid="public-board-row-me"]')));
    await flushUi(6);

    assertSingleSelfOnBoardsAndGraphs(host);
  });

  it("guest (signed-out) group submit sends NO Authorization header", async () => {
    const fx = buildFixtures();
    mockAuthState = {
      ...mockAuthState,
      user: null,
      isAuthenticated: false,
    };
    const postCalls: Array<{ authHeader: string | undefined }> = [];

    saveGame({
      packId: DAY_TEST.id,
      phase: "results",
      index: DAY_TEST.cards.length - 1,
      turn: 0,
      here: [fx.devonNamed],
      link: [],
      groupCode: "crew222222",
    });

    globalThis.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = (init?.method ?? "GET").toUpperCase();
      if (url.includes("/api/guess/groups/crew222222/entries") && method === "POST") {
        postCalls.push({ authHeader: getHeader(init?.headers, "Authorization") });
        return mockJsonResponse(201, {
          day: DAY_TEST.id,
          edition_code: DAY_TEST.code,
          group_code: "crew222222",
          entry_id: 101,
          entry_key: "k101",
          entries: [fx.devonBoardRow, fx.mayaBoardRow],
        });
      }
      if (url.includes("/api/guess/groups/crew222222")) {
        return mockJsonResponse(200, {
          day: DAY_TEST.id,
          edition_code: DAY_TEST.code,
          group_code: "crew222222",
          entries: [fx.mayaBoardRow],
        });
      }
      if (url.includes("/api/guess/board")) {
        const u = new URL(url, "http://localhost");
        return mockJsonResponse(200, fx.makePublicBoard(u.searchParams.get("entry_id")));
      }
      return mockJsonResponse(200, {});
    });

    await act(async () => {
      root?.render(<ChanceGame pack={DAY_TEST} isToday={true} initialGroupCode="crew222222" />);
    });
    await triggerAddIfOffered(host);
    await waitForCondition(() => postCalls.length >= 1);

    expect(postCalls[0].authHeader).toBeUndefined();
    expect(mockAuthState.getToken).not.toHaveBeenCalled();
  });

  it("pass-and-play secondary player POST sends NO Authorization header while primary player sends Bearer", async () => {
    const fx = buildFixtures();
    const postCalls: Array<{ nickname: string; authHeader: string | undefined }> = [];

    saveGame({
      packId: DAY_TEST.id,
      phase: "results",
      index: DAY_TEST.cards.length - 1,
      turn: 0,
      here: [fx.devonNamed, fx.samNamed],
      link: [],
      groupCode: "crew222222",
    });

    globalThis.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = (init?.method ?? "GET").toUpperCase();
      if (url.includes("/api/guess/me/games") || url.includes("/api/guess/my/games")) {
        if (method === "POST") return mockJsonResponse(201, { ok: true });
        return mockJsonResponse(200, { day: DAY_TEST.id, daily_streak: 1, daily_played: false, daily_game: null, games: [] });
      }
      if (url.includes("/api/guess/groups/crew222222/entries") && method === "POST") {
        const body = JSON.parse(String(init?.body ?? "{}")) as { nickname: string };
        postCalls.push({
          nickname: body.nickname,
          authHeader: getHeader(init?.headers, "Authorization"),
        });
        return mockJsonResponse(201, {
          day: DAY_TEST.id,
          edition_code: DAY_TEST.code,
          group_code: "crew222222",
          entry_id: body.nickname === "Devon" ? 101 : 205,
          entry_key: body.nickname === "Devon" ? "k101" : "k205",
          entries: body.nickname === "Devon"
            ? [fx.devonBoardRow, fx.mayaBoardRow]
            : [fx.devonBoardRow, fx.mayaBoardRow, fx.samBoardRow],
        });
      }
      if (url.includes("/api/guess/groups/crew222222")) {
        return mockJsonResponse(200, {
          day: DAY_TEST.id,
          edition_code: DAY_TEST.code,
          group_code: "crew222222",
          entries: [fx.mayaBoardRow],
        });
      }
      if (url.includes("/api/guess/board")) {
        const u = new URL(url, "http://localhost");
        return mockJsonResponse(200, fx.makePublicBoard(u.searchParams.get("entry_id")));
      }
      return mockJsonResponse(200, {});
    });

    await act(async () => {
      root?.render(<ChanceGame pack={DAY_TEST} isToday={true} initialGroupCode="crew222222" />);
    });
    await triggerAddIfOffered(host);
    await waitForCondition(() => postCalls.length === 2);

    const devonCall = postCalls.find((c) => c.nickname === "Devon");
    const samCall = postCalls.find((c) => c.nickname === "Sam");
    expect(devonCall?.authHeader).toBe("Bearer tok-devon-565");
    expect(samCall?.authHeader).toBeUndefined();
  });

  it("mid-flight account switch never attaches Account B token and token rejection falls back to anonymous submit", async () => {
    const fx = buildFixtures();
    let resolveToken!: (tok: string | null) => void;
    const tokenPromise = new Promise<string | null>((resolve) => {
      resolveToken = resolve;
    });
    mockAuthState.getToken = jest.fn(() => tokenPromise);

    const postCalls: Array<{ authHeader: string | undefined }> = [];
    saveGame({
      packId: DAY_TEST.id,
      phase: "results",
      index: DAY_TEST.cards.length - 1,
      turn: 0,
      here: [fx.devonNamed],
      link: [],
      groupCode: "crew222222",
      resultOwnerUid: "devon-uid",
    });

    globalThis.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = (init?.method ?? "GET").toUpperCase();
      if (url.includes("/api/guess/me/games") || url.includes("/api/guess/my/games")) {
        return mockJsonResponse(200, { day: DAY_TEST.id, daily_streak: 1, daily_played: false, daily_game: null, games: [] });
      }
      if (url.includes("/api/guess/groups/crew222222/entries") && method === "POST") {
        postCalls.push({ authHeader: getHeader(init?.headers, "Authorization") });
        return mockJsonResponse(201, {
          day: DAY_TEST.id,
          edition_code: DAY_TEST.code,
          group_code: "crew222222",
          entry_id: 101,
          entry_key: "k101",
          entries: [fx.devonBoardRow, fx.mayaBoardRow],
        });
      }
      if (url.includes("/api/guess/groups/crew222222")) {
        return mockJsonResponse(200, {
          day: DAY_TEST.id,
          edition_code: DAY_TEST.code,
          group_code: "crew222222",
          entries: [fx.mayaBoardRow],
        });
      }
      if (url.includes("/api/guess/board")) {
        const u = new URL(url, "http://localhost");
        return mockJsonResponse(200, fx.makePublicBoard(u.searchParams.get("entry_id")));
      }
      return mockJsonResponse(200, {});
    });

    await act(async () => {
      root?.render(<ChanceGame pack={DAY_TEST} isToday={true} initialGroupCode="crew222222" />);
    });
    await triggerAddIfOffered(host);
    await waitForCondition(() => mockAuthState.getToken.mock.calls.length === 1);

    // Switch active auth to Account B before getToken resolves.
    mockAuthState = {
      ...mockAuthState,
      user: { uid: "sam-uid", email: "sam@example.com", displayName: "Sam" },
      getToken: jest.fn(async () => "tok-sam-SHOULD-NOT-LEAK"),
    };
    await act(async () => {
      root?.render(<ChanceGame pack={DAY_TEST} isToday={true} initialGroupCode="crew222222" />);
    });
    await act(async () => {
      resolveToken("tok-devon-late");
    });
    await waitForCondition(() => postCalls.length >= 1);
    await flushUi(4);

    for (const call of postCalls) {
      expect(call.authHeader).toBeUndefined();
    }

    // Token rejection still allows anonymous submit without throwing.
    await act(async () => {
      root?.unmount();
    });
    window.localStorage.clear();
    postCalls.length = 0;
    mockAuthState = {
      ...mockAuthState,
      user: { uid: "devon-uid", email: "devon@example.com", displayName: "Devon" },
      getToken: jest.fn(async () => {
        throw new Error("token service down");
      }),
    };
    saveGame({
      packId: DAY_TEST.id,
      phase: "results",
      index: DAY_TEST.cards.length - 1,
      turn: 0,
      here: [fx.devonNamed],
      link: [],
      groupCode: "crew222222",
    });
    root = createRoot(host);
    await act(async () => {
      root?.render(<ChanceGame pack={DAY_TEST} isToday={true} initialGroupCode="crew222222" />);
    });
    await triggerAddIfOffered(host);
    await waitForCondition(() => postCalls.length === 1);
    expect(postCalls[0].authHeader).toBeUndefined();
  });

  it("second-group submit sends Authorization: Bearer while keeping existing first link", async () => {
    const fx = buildFixtures();
    const postCalls: Array<{ url: string; authHeader: string | undefined }> = [];
    window.history.replaceState(null, "", "/guess?g=crew333333");

    saveGame({
      packId: DAY_TEST.id,
      phase: "results",
      index: DAY_TEST.cards.length - 1,
      turn: 0,
      here: [fx.devonNamed],
      link: [],
      groupCode: "crew222222",
      joinedGroups: ["crew222222"],
      groupEntries: {
        crew222222: {
          entryId: 101,
          entryKey: "k101",
          nickname: "Devon",
          answers: fx.devonGuesses,
        },
      },
      boardEntryId: 101,
      boardEntryKey: "k101",
      boardNickname: "Devon",
    });

    globalThis.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = (init?.method ?? "GET").toUpperCase();
      if (url.includes("/api/guess/me/games") || url.includes("/api/guess/my/games")) {
        return mockJsonResponse(200, {
          day: DAY_TEST.id,
          daily_streak: 1,
          daily_played: true,
          daily_game: {
            id: 501,
            game_kind: "daily",
            day_pt: DAY_TEST.id,
            client_game_id: `web-daily-${DAY_TEST.id}`,
            edition_code: DAY_TEST.code,
            board_entry_id: 101,
            score: 225,
            correct_count: 15,
            cards_count: 15,
            avg_miss: 0,
            step_times: [4, 5, 6],
            meta_json: { source: "live", group_code: "crew222222" },
            completed_at: `${DAY_TEST.id}T12:00:00Z`,
            answers: fx.devonAnswers,
          },
          games: [],
        });
      }
      if (url.includes("/api/guess/groups/crew333333/entries") && method === "POST") {
        postCalls.push({ url, authHeader: getHeader(init?.headers, "Authorization") });
        return mockJsonResponse(201, {
          day: DAY_TEST.id,
          edition_code: DAY_TEST.code,
          group_code: "crew333333",
          entry_id: 301,
          entry_key: "k301",
          entries: [{ ...fx.devonBoardRow, entry_id: 301 }, fx.mayaBoardRow],
        });
      }
      if (url.includes("/api/guess/groups/crew333333")) {
        return mockJsonResponse(200, {
          day: DAY_TEST.id,
          edition_code: DAY_TEST.code,
          group_code: "crew333333",
          entries: [fx.mayaBoardRow],
        });
      }
      if (url.includes("/api/guess/groups/crew222222")) {
        return mockJsonResponse(200, {
          day: DAY_TEST.id,
          edition_code: DAY_TEST.code,
          group_code: "crew222222",
          entries: [fx.devonBoardRow, fx.mayaBoardRow],
        });
      }
      if (url.includes("/api/guess/board")) {
        const u = new URL(url, "http://localhost");
        return mockJsonResponse(200, fx.makePublicBoard(u.searchParams.get("entry_id")));
      }
      return mockJsonResponse(200, {});
    });

    await act(async () => {
      root?.render(<ChanceGame pack={DAY_TEST} isToday={true} initialGroupCode="crew333333" />);
    });
    await waitForCondition(() => Boolean(host.querySelector('[data-testid="add-my-game-btn"]')));

    const addBtn = host.querySelector('[data-testid="add-my-game-btn"]') as HTMLButtonElement;
    await act(async () => {
      addBtn.click();
    });
    await waitForCondition(() => postCalls.length === 1);
    expect(postCalls[0].url).toContain("/api/guess/groups/crew333333/entries");
    expect(postCalls[0].authHeader).toBe("Bearer tok-devon-565");
  });
});
