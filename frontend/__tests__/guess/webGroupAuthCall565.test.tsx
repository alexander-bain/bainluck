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
import {
  attachConfirmedGroupToPendingDailySave,
  enqueuePendingGuessSave,
  loadPendingDailyGroupLink,
  loadPendingGuessSaves,
  savePendingDailyGroupLink,
  type GuessUserGameSavePayload,
} from "@/lib/guess/sync";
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

function urlPath(input: RequestInfo | URL): string {
  const raw = typeof input === "string" ? input : input.toString();
  return new URL(raw, "http://localhost").pathname;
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

function deferred<T = void>() {
  let resolve!: (val: T) => void;
  const promise = new Promise<T>((r) => {
    resolve = r;
  });
  return { promise, resolve };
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

async function waitForCondition(predicate: () => boolean, maxRounds = 60): Promise<void> {
  for (let i = 0; i < maxRounds; i += 1) {
    if (predicate()) return;
    await flushUi(1);
  }
}

interface StoredDailyGame {
  id: number;
  game_kind: "daily";
  day_pt: string;
  client_game_id: string;
  edition_code: string;
  board_entry_id: number | null;
  score: number;
  correct_count: number;
  cards_count: number;
  avg_miss: number;
  step_times: number[];
  meta_json: Record<string, unknown>;
  completed_at: string;
  answers: Array<{
    card_index: number;
    card_id: string;
    step_index: number;
    guess_value: number;
    abs_error: number;
    signed_bias: number;
    is_correct: boolean;
    points: number;
  }>;
}

/**
 * Stateful in-test mirror of #16329's server contract:
 * - POST /me/games and /me/carry-in create the Daily row with whatever fields arrived.
 * - Repeat POST /me/games fills only board_entry_id (never meta_json.group_code).
 * - POST /groups/{code}/entries attaches board_entry_id + meta_json.group_code
 *   ONLY when Authorization: Bearer is present AND the Daily row already exists
 *   AND it does not already hold a group_code.
 */
function createServerSim(fx: ReturnType<typeof buildFixtures>) {
  let savedDaily: StoredDailyGame | null = null;
  const groupRows = new Map<string, Array<typeof fx.devonBoardRow>>();
  const entryPosts: Array<{ groupCode: string; nickname: string; authHeader: string | undefined }> = [];
  const accountPosts: Array<{ path: string; body: Record<string, unknown>; authHeader: string | undefined }> = [];

  const toStored = (body: Record<string, unknown>): StoredDailyGame => ({
    id: 501,
    game_kind: "daily",
    day_pt: String(body.day_pt ?? DAY_TEST.id),
    client_game_id: String(body.client_game_id ?? `web-daily-${DAY_TEST.id}`),
    edition_code: String(body.edition_code ?? DAY_TEST.code),
    board_entry_id: typeof body.board_entry_id === "number" ? body.board_entry_id : null,
    score: 225,
    correct_count: 15,
    cards_count: 15,
    avg_miss: 0,
    step_times: Array.isArray(body.step_times) ? (body.step_times as number[]) : [4, 5, 6],
    meta_json:
      body.meta_json && typeof body.meta_json === "object" && !Array.isArray(body.meta_json)
        ? { ...(body.meta_json as Record<string, unknown>) }
        : {},
    completed_at: `${DAY_TEST.id}T12:00:00Z`,
    answers: fx.devonAnswers,
  });

  const commitAccountSave = (body: Record<string, unknown>): { status: "saved" | "already_saved"; game: StoredDailyGame } => {
    if (!savedDaily) {
      savedDaily = toStored(body);
      return { status: "saved", game: { ...savedDaily, meta_json: { ...savedDaily.meta_json } } };
    }
    // Mirror guess_sync.py: repeat save fills only board_entry_id when empty, never group_code.
    if (savedDaily.board_entry_id === null && typeof body.board_entry_id === "number" && body.board_entry_id > 0) {
      savedDaily.board_entry_id = body.board_entry_id;
    }
    return { status: "already_saved", game: { ...savedDaily, meta_json: { ...savedDaily.meta_json } } };
  };

  const commitGroupEntry = (groupCode: string, nickname: string, entryId: number, authHeader: string | undefined) => {
    const rows = groupRows.get(groupCode) ?? [fx.mayaBoardRow];
    const already = rows.find((r) => r.entry_id === entryId);
    if (!already) {
      rows.unshift({ ...fx.devonBoardRow, entry_id: entryId, nickname });
    }
    groupRows.set(groupCode, rows);
    if (authHeader === "Bearer tok-devon-565" && savedDaily) {
      const existingGroup = typeof savedDaily.meta_json.group_code === "string" ? savedDaily.meta_json.group_code : "";
      if (savedDaily.board_entry_id === null || (savedDaily.board_entry_id === entryId && !existingGroup)) {
        savedDaily.board_entry_id = entryId;
        if (!existingGroup) {
          savedDaily.meta_json = { ...savedDaily.meta_json, group_code: groupCode };
        }
      }
    }
    return rows;
  };

  const readMeGames = () => ({
    day: DAY_TEST.id,
    daily_streak: savedDaily ? 1 : 0,
    daily_played: Boolean(savedDaily),
    daily_game: savedDaily ? { ...savedDaily, meta_json: { ...savedDaily.meta_json } } : null,
    games: [],
  });

  return {
    get savedDaily() {
      return savedDaily;
    },
    set savedDaily(v: StoredDailyGame | null) {
      savedDaily = v;
    },
    groupRows,
    entryPosts,
    accountPosts,
    commitAccountSave,
    commitGroupEntry,
    readMeGames,
  };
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

describe("Call 565 — optional Authorization: Bearer and pending first-write ordering on Web Daily group submits", () => {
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

  async function reopenFreshDevice(
    fx: ReturnType<typeof buildFixtures>,
    sim: ReturnType<typeof createServerSim>,
    groupCode = "crew222222",
  ) {
    await act(async () => {
      root?.unmount();
    });
    window.localStorage.clear();
    window.sessionStorage.clear();
    window.history.replaceState(null, "", `/guess?g=${groupCode}`);
    root = createRoot(host);

    globalThis.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (urlPath(url) === "/api/guess/me/games" || urlPath(url) === "/api/guess/my/games") {
        return mockJsonResponse(200, sim.readMeGames());
      }
      if (url.includes(`/api/guess/groups/${groupCode}`)) {
        return mockJsonResponse(200, {
          day: DAY_TEST.id,
          edition_code: DAY_TEST.code,
          group_code: groupCode,
          entries: sim.groupRows.get(groupCode) ?? [fx.mayaBoardRow],
        });
      }
      if (url.includes("/api/guess/board")) {
        const u = new URL(url, "http://localhost");
        return mockJsonResponse(200, fx.makePublicBoard(u.searchParams.get("entry_id")));
      }
      return mockJsonResponse(200, {});
    });

    await act(async () => {
      root?.render(<ChanceGame pack={DAY_TEST} isToday={true} initialGroupCode={groupCode} />);
    });
    await waitForCondition(() => Boolean(host.querySelector('[data-testid="public-board-row-me"]')));
    await flushUi(6);
  }

  it.each(["unnamed", "named"] as const)(
    "signed-in lost-201 retry (%s) clicks save-retry-button, sends 2 signed requests, and fresh device derives both fields from server state",
    async (mode) => {
      const fx = buildFixtures();
      const sim = createServerSim(fx);
      let entryAttempts = 0;

      // Save without pre-joining so mount auto-submits once (Wait: pass groupCode WITHOUT initialGroupCode on first load so auto-submit runs and fails into save-retry-button!).
      window.history.replaceState(null, "", "/guess?g=crew222222");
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
        if (urlPath(url) === "/api/guess/me/games/carry-in" && method === "POST") {
          const authHeader = getHeader(init?.headers, "Authorization");
          const body = JSON.parse(String(init?.body ?? "{}")) as { games?: Array<Record<string, unknown>> };
          const g = body.games?.[0] ?? {};
          sim.accountPosts.push({ path: "carry-in", body: g, authHeader });
          const res = sim.commitAccountSave(g);
          return mockJsonResponse(200, {
            saved_count: res.status === "saved" ? 1 : 0,
            already_saved_count: res.status === "already_saved" ? 1 : 0,
            kept_existing_daily_count: 0,
            results: [{ status: res.status, client_game_id: res.game.client_game_id, game_kind: "daily", day_pt: DAY_TEST.id, game: res.game }],
          });
        }
        if (urlPath(url) === "/api/guess/me/games" || urlPath(url) === "/api/guess/my/games") {
          if (method === "POST") {
            const authHeader = getHeader(init?.headers, "Authorization");
            const body = JSON.parse(String(init?.body ?? "{}")) as Record<string, unknown>;
            sim.accountPosts.push({ path: "me/games", body, authHeader });
            const res = sim.commitAccountSave(body);
            return mockJsonResponse(201, { game: res.game });
          }
          return mockJsonResponse(200, sim.readMeGames());
        }
        if (url.includes("/api/guess/groups/crew222222/entries") && method === "POST") {
          entryAttempts += 1;
          const body = JSON.parse(String(init?.body ?? "{}")) as { nickname: string };
          const authHeader = getHeader(init?.headers, "Authorization");
          sim.entryPosts.push({ groupCode: "crew222222", nickname: body.nickname, authHeader });
          if (entryAttempts === 1) {
            // Simulate lost 201 reply on first attempt (entry committed on server, network reply lost).
            sim.commitGroupEntry("crew222222", body.nickname, 101, authHeader);
            throw new TypeError("Failed to fetch");
          }
          const rows = sim.commitGroupEntry("crew222222", body.nickname, 101, authHeader);
          return mockJsonResponse(200, {
            day: DAY_TEST.id,
            edition_code: DAY_TEST.code,
            group_code: "crew222222",
            entry_id: 101,
            entries: rows,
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
      await waitForCondition(() => Boolean(host.querySelector('[data-testid="save-retry-button"]')));

      const retryBtn = host.querySelector('[data-testid="save-retry-button"]') as HTMLButtonElement | null;
      expect(retryBtn).not.toBeNull();
      await act(async () => {
        retryBtn!.click();
      });
      await waitForCondition(() => sim.entryPosts.length >= 2);
      await flushUi(8);

      expect(sim.entryPosts.length).toBeGreaterThanOrEqual(2);
      for (const call of sim.entryPosts) {
        expect(call.authHeader).toBe("Bearer tok-devon-565");
      }
      expect(sim.savedDaily?.board_entry_id).toBe(101);
      expect(sim.savedDaily?.meta_json.group_code).toBe("crew222222");

      await reopenFreshDevice(fx, sim);
      assertSingleSelfOnBoardsAndGraphs(host);
    },
  );

  it("held before handler (direct POST /me/games): retry finishes first, releasing unlinked save triggers replay, fresh device restores both fields", async () => {
    const fx = buildFixtures();
    const sim = createServerSim(fx);
    const releaseMeGame = deferred<void>();
    let meGameArrived = false;
    let entryAttempts = 0;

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
      if (urlPath(url) === "/api/guess/me/games/carry-in" && method === "POST") {
        const body = JSON.parse(String(init?.body ?? "{}")) as { games?: Array<Record<string, unknown>> };
        const g = body.games?.[0] ?? {};
        sim.accountPosts.push({ path: "carry-in", body: g, authHeader: getHeader(init?.headers, "Authorization") });
        return mockJsonResponse(503, { detail: "skip carry-in to test direct POST" });
      }
      if (urlPath(url) === "/api/guess/me/games" || urlPath(url) === "/api/guess/my/games") {
        if (method === "POST") {
          const authHeader = getHeader(init?.headers, "Authorization");
          const body = JSON.parse(String(init?.body ?? "{}")) as Record<string, unknown>;
          sim.accountPosts.push({ path: "me/games", body, authHeader });
          if (!meGameArrived) {
            meGameArrived = true;
            // Hold BEFORE server handler runs so retry finishes while GuessUserGame does not yet exist!
            await releaseMeGame.promise;
          }
          const res = sim.commitAccountSave(body);
          return mockJsonResponse(201, { game: res.game });
        }
        return mockJsonResponse(200, sim.readMeGames());
      }
      if (url.includes("/api/guess/groups/crew222222/entries") && method === "POST") {
        entryAttempts += 1;
        const body = JSON.parse(String(init?.body ?? "{}")) as { nickname: string };
        const authHeader = getHeader(init?.headers, "Authorization");
        sim.entryPosts.push({ groupCode: "crew222222", nickname: body.nickname, authHeader });
        if (entryAttempts === 1) {
          sim.commitGroupEntry("crew222222", body.nickname, 101, authHeader);
          throw new TypeError("Failed to fetch");
        }
        const rows = sim.commitGroupEntry("crew222222", body.nickname, 101, authHeader);
        return mockJsonResponse(200, {
          day: DAY_TEST.id,
          edition_code: DAY_TEST.code,
          group_code: "crew222222",
          entry_id: 101,
          entries: rows,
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
    await waitForCondition(() => Boolean(host.querySelector('[data-testid="save-retry-button"]')) && meGameArrived);

    // Verify exact path and flat pending payload (never carry-in envelope).
    const directPosts = sim.accountPosts.filter((c) => c.path === "me/games");
    expect(directPosts.length).toBeGreaterThanOrEqual(1);
    expect(directPosts[0].body.day_pt).toBe(DAY_TEST.id);
    expect(directPosts[0].body.games).toBeUndefined();

    // Retry finishes BEFORE the held unlinked POST /me/games enters the handler.
    const retryBtn = host.querySelector('[data-testid="save-retry-button"]') as HTMLButtonElement | null;
    expect(retryBtn).not.toBeNull();
    await act(async () => {
      retryBtn!.click();
    });
    await waitForCondition(() => sim.entryPosts.length >= 2);
    expect(sim.savedDaily).toBeNull();

    // Now release the held unlinked first POST /me/games.
    await act(async () => {
      releaseMeGame.resolve();
    });
    await waitForCondition(
      () => sim.savedDaily?.board_entry_id === 101 && sim.savedDaily?.meta_json.group_code === "crew222222",
    );
    expect(sim.savedDaily?.board_entry_id).toBe(101);
    expect(sim.savedDaily?.meta_json.group_code).toBe("crew222222");

    await reopenFreshDevice(fx, sim);
    assertSingleSelfOnBoardsAndGraphs(host);
  });

  it("held before handler (sign-in transfer carry-in): retry finishes first, releasing transfer triggers replay, fresh device restores both fields", async () => {
    const fx = buildFixtures();
    const sim = createServerSim(fx);
    const releaseCarryIn = deferred<void>();
    let carryInArrived = false;
    let entryAttempts = 0;

    // Guest finished game first, then signs in so carry-in fires on mount.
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
      if (urlPath(url) === "/api/guess/me/games/carry-in" && method === "POST") {
        const authHeader = getHeader(init?.headers, "Authorization");
        const body = JSON.parse(String(init?.body ?? "{}")) as { games?: Array<Record<string, unknown>> };
        const g = body.games?.[0] ?? {};
        sim.accountPosts.push({ path: "carry-in", body: g, authHeader });
        carryInArrived = true;
        await releaseCarryIn.promise;
        const res = sim.commitAccountSave(g);
        return mockJsonResponse(200, {
          saved_count: res.status === "saved" ? 1 : 0,
          already_saved_count: res.status === "already_saved" ? 1 : 0,
          kept_existing_daily_count: 0,
          results: [{ status: res.status, client_game_id: res.game.client_game_id, game_kind: "daily", day_pt: DAY_TEST.id, game: res.game }],
        });
      }
      if (urlPath(url) === "/api/guess/me/games" || urlPath(url) === "/api/guess/my/games") {
        if (method === "POST") {
          // Simulate direct POST /me/games failing transiently so the held unlinked carry-in
          // is what actually creates the server row AFTER retry finished.
          return mockJsonResponse(503, { detail: "temporarily unavailable" });
        }
        return mockJsonResponse(200, sim.readMeGames());
      }
      if (url.includes("/api/guess/groups/crew222222/entries") && method === "POST") {
        entryAttempts += 1;
        const body = JSON.parse(String(init?.body ?? "{}")) as { nickname: string };
        const authHeader = getHeader(init?.headers, "Authorization");
        sim.entryPosts.push({ groupCode: "crew222222", nickname: body.nickname, authHeader });
        if (entryAttempts === 1) {
          sim.commitGroupEntry("crew222222", body.nickname, 101, authHeader);
          throw new TypeError("Failed to fetch");
        }
        const rows = sim.commitGroupEntry("crew222222", body.nickname, 101, authHeader);
        return mockJsonResponse(200, {
          day: DAY_TEST.id,
          edition_code: DAY_TEST.code,
          group_code: "crew222222",
          entry_id: 101,
          entries: rows,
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

    // Mount as guest first so signing in triggers carry-in (transfer).
    mockAuthState = { ...mockAuthState, user: null, isAuthenticated: false };
    await act(async () => {
      root?.render(<ChanceGame pack={DAY_TEST} isToday={true} initialGroupCode="crew222222" />);
    });
    await triggerAddIfOffered(host);
    await waitForCondition(() => Boolean(host.querySelector('[data-testid="save-retry-button"]')));

    // Now sign in so carry-in fires and is held before the handler runs.
    mockAuthState = {
      ...mockAuthState,
      user: { uid: "devon-uid", email: "devon@example.com", displayName: "Devon" },
      isAuthenticated: true,
    };
    await act(async () => {
      root?.render(<ChanceGame pack={DAY_TEST} isToday={true} initialGroupCode="crew222222" />);
    });
    await waitForCondition(() => carryInArrived);
    expect(carryInArrived).toBe(true);

    // Retry succeeds BEFORE carry-in enters handler.
    const retryBtn = host.querySelector('[data-testid="save-retry-button"]') as HTMLButtonElement | null;
    expect(retryBtn).not.toBeNull();
    await act(async () => {
      retryBtn!.click();
    });
    await waitForCondition(() => sim.entryPosts.length >= 2);
    expect(sim.savedDaily).toBeNull();

    // Release held carry-in -> replay attaches both fields onto the saved Daily row.
    await act(async () => {
      releaseCarryIn.resolve();
    });
    await waitForCondition(
      () => sim.savedDaily?.board_entry_id === 101 && sim.savedDaily?.meta_json.group_code === "crew222222",
    );
    expect(sim.accountPosts[0]?.path).toBe("carry-in");
    expect(sim.entryPosts.length).toBeGreaterThanOrEqual(3);
    expect(sim.savedDaily?.board_entry_id).toBe(101);
    expect(sim.savedDaily?.meta_json.group_code).toBe("crew222222");

    await reopenFreshDevice(fx, sim);
    assertSingleSelfOnBoardsAndGraphs(host);
  });

  it("held reply after commit: retry attaches both fields before the unlinked reply returns, fresh device restores both", async () => {
    const fx = buildFixtures();
    const sim = createServerSim(fx);
    const releaseReply = deferred<void>();
    let committedOnServer = false;
    let entryAttempts = 0;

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
      if (urlPath(url) === "/api/guess/me/games" || urlPath(url) === "/api/guess/my/games") {
        if (method === "POST") {
          const body = JSON.parse(String(init?.body ?? "{}")) as Record<string, unknown>;
          const res = sim.commitAccountSave(body);
          if (!committedOnServer) {
            committedOnServer = true;
            // Reply held AFTER commit so retry hits the committed row.
            await releaseReply.promise;
          }
          return mockJsonResponse(201, { game: res.game });
        }
        return mockJsonResponse(200, sim.readMeGames());
      }
      if (url.includes("/api/guess/groups/crew222222/entries") && method === "POST") {
        entryAttempts += 1;
        const body = JSON.parse(String(init?.body ?? "{}")) as { nickname: string };
        const authHeader = getHeader(init?.headers, "Authorization");
        sim.entryPosts.push({ groupCode: "crew222222", nickname: body.nickname, authHeader });
        if (entryAttempts === 1) {
          sim.commitGroupEntry("crew222222", body.nickname, 101, authHeader);
          throw new TypeError("Failed to fetch");
        }
        const rows = sim.commitGroupEntry("crew222222", body.nickname, 101, authHeader);
        return mockJsonResponse(200, {
          day: DAY_TEST.id,
          edition_code: DAY_TEST.code,
          group_code: "crew222222",
          entry_id: 101,
          entries: rows,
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
    await waitForCondition(() => Boolean(host.querySelector('[data-testid="save-retry-button"]')) && committedOnServer);

    const retryBtn = host.querySelector('[data-testid="save-retry-button"]') as HTMLButtonElement | null;
    expect(retryBtn).not.toBeNull();
    await act(async () => {
      retryBtn!.click();
    });
    await waitForCondition(() => sim.entryPosts.length >= 2);
    await act(async () => {
      releaseReply.resolve();
    });
    await flushUi(8);

    expect(sim.savedDaily?.board_entry_id).toBe(101);
    expect(sim.savedDaily?.meta_json.group_code).toBe("crew222222");

    await reopenFreshDevice(fx, sim);
    assertSingleSelfOnBoardsAndGraphs(host);
  });

  it("signed-in Add after restore attaches Authorization: Bearer and fresh device derives both fields from server state", async () => {
    const fx = buildFixtures();
    const sim = createServerSim(fx);
    sim.savedDaily = {
      id: 501,
      game_kind: "daily",
      day_pt: DAY_TEST.id,
      client_game_id: `web-daily-${DAY_TEST.id}`,
      edition_code: DAY_TEST.code,
      board_entry_id: null,
      score: 225,
      correct_count: 15,
      cards_count: 15,
      avg_miss: 0,
      step_times: [4, 5, 6],
      meta_json: { source: "live" },
      completed_at: `${DAY_TEST.id}T12:00:00Z`,
      answers: fx.devonAnswers,
    };

    globalThis.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = (init?.method ?? "GET").toUpperCase();
      if (urlPath(url) === "/api/guess/me/games" || urlPath(url) === "/api/guess/my/games") {
        return mockJsonResponse(200, sim.readMeGames());
      }
      if (url.includes("/api/guess/groups/crew222222/entries") && method === "POST") {
        const authHeader = getHeader(init?.headers, "Authorization");
        const body = JSON.parse(String(init?.body ?? "{}")) as { nickname: string };
        sim.entryPosts.push({ groupCode: "crew222222", nickname: body.nickname, authHeader });
        const rows = sim.commitGroupEntry("crew222222", body.nickname, 101, authHeader);
        return mockJsonResponse(201, {
          day: DAY_TEST.id,
          edition_code: DAY_TEST.code,
          group_code: "crew222222",
          entry_id: 101,
          entry_key: "k101",
          entries: rows,
        });
      }
      if (url.includes("/api/guess/groups/crew222222")) {
        return mockJsonResponse(200, {
          day: DAY_TEST.id,
          edition_code: DAY_TEST.code,
          group_code: "crew222222",
          entries: sim.groupRows.get("crew222222") ?? [fx.mayaBoardRow],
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
    await waitForCondition(() => sim.entryPosts.length === 1);
    expect(sim.entryPosts[0].authHeader).toBe("Bearer tok-devon-565");
    expect(sim.savedDaily?.board_entry_id).toBe(101);
    expect(sim.savedDaily?.meta_json.group_code).toBe("crew222222");

    await reopenFreshDevice(fx, sim);
    assertSingleSelfOnBoardsAndGraphs(host);
  });

  it("attachConfirmedGroupToPendingDailySave enriches an unlinked pending save and never overwrites an existing first link", () => {
    const base: GuessUserGameSavePayload = {
      game_kind: "daily",
      day_pt: DAY_TEST.id,
      client_game_id: "c-unlinked",
      edition_code: DAY_TEST.code,
      board_entry_id: null,
      score: 225,
      correct_count: 15,
      cards_count: 15,
      avg_miss: 0,
      step_times: [4, 5, 6],
      meta_json: { source: "live" },
      answers: [],
    };
    enqueuePendingGuessSave("devon-uid", base);
    attachConfirmedGroupToPendingDailySave("devon-uid", DAY_TEST.id, 101, "crew222222");
    attachConfirmedGroupToPendingDailySave("devon-uid", DAY_TEST.id, 301, "crew333333");

    const saved = loadPendingGuessSaves("devon-uid");
    expect(saved).toHaveLength(1);
    expect(saved[0].board_entry_id).toBe(101);
    expect(saved[0].meta_json?.group_code).toBe("crew222222");
  });

  it("guest (signed-out) group submit sends NO Authorization header", async () => {
    const fx = buildFixtures();
    mockAuthState = { ...mockAuthState, user: null, isAuthenticated: false };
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
      if (urlPath(url) === "/api/guess/me/games" || urlPath(url) === "/api/guess/my/games") {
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
      if (urlPath(url) === "/api/guess/me/games" || urlPath(url) === "/api/guess/my/games") {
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
    const sim = createServerSim(fx);
    sim.savedDaily = {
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
    };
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
      if (urlPath(url) === "/api/guess/me/games" || urlPath(url) === "/api/guess/my/games") {
        return mockJsonResponse(200, sim.readMeGames());
      }
      if (url.includes("/api/guess/groups/crew333333/entries") && method === "POST") {
        const authHeader = getHeader(init?.headers, "Authorization");
        const body = JSON.parse(String(init?.body ?? "{}")) as { nickname: string };
        sim.entryPosts.push({ groupCode: "crew333333", nickname: body.nickname, authHeader });
        const rows = sim.commitGroupEntry("crew333333", body.nickname, 301, authHeader);
        return mockJsonResponse(201, {
          day: DAY_TEST.id,
          edition_code: DAY_TEST.code,
          group_code: "crew333333",
          entry_id: 301,
          entry_key: "k301",
          entries: rows,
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
    await triggerAddIfOffered(host);
    await waitForCondition(() => sim.entryPosts.length === 1);
    expect(sim.entryPosts[0].groupCode).toBe("crew333333");
    expect(sim.entryPosts[0].authHeader).toBe("Bearer tok-devon-565");
    // Original first link preserved on server.
    expect(sim.savedDaily?.board_entry_id).toBe(101);
    expect(sim.savedDaily?.meta_json.group_code).toBe("crew222222");
  });

  it.each(["unnamed", "named"] as const)(
    "reload before unlinked direct reply (%s): persisted link repairs both fields on reload and clears after fresh read",
    async (mode) => {
      const fx = buildFixtures();
      const sim = createServerSim(fx);
      const releaseDirect = deferred<void>();
      let heldUnlinkedBody: Record<string, unknown> | null = null;
      let entryAttempts = 0;

      // Mark carry-in already done so the exact direct POST /api/guess/me/games path runs.
      window.localStorage.setItem(`bainluck_guess_carry_in_v1:devon-uid`, JSON.stringify([DAY_TEST.id]));
      saveGame({
        packId: DAY_TEST.id,
        phase: "results",
        index: DAY_TEST.cards.length - 1,
        turn: 0,
        here: [mode === "unnamed" ? fx.devonUnnamed : fx.devonNamed],
        link: [],
        groupCode: "crew222222",
      });

      const makeFetch = (opts: { holdFirstDirect: boolean }) =>
        jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
          const path = urlPath(input);
          const method = (init?.method ?? "GET").toUpperCase();
          if (path === "/api/guess/me/games/carry-in" && method === "POST") {
            throw new Error("carry-in must not run in direct reload test");
          }
          if (path === "/api/guess/me/games" || path === "/api/guess/my/games") {
            if (method === "POST") {
              const authHeader = getHeader(init?.headers, "Authorization");
              const body = JSON.parse(String(init?.body ?? "{}")) as Record<string, unknown>;
              sim.accountPosts.push({ path: "me/games", body, authHeader });
              if (opts.holdFirstDirect && !heldUnlinkedBody) {
                heldUnlinkedBody = body;
                await releaseDirect.promise;
                return mockJsonResponse(500, { detail: "reply lost after reload" });
              }
              const res = sim.commitAccountSave(body);
              return mockJsonResponse(201, { game: res.game });
            }
            return mockJsonResponse(200, sim.readMeGames());
          }
          if (path === "/api/guess/groups/crew222222/entries" && method === "POST") {
            entryAttempts += 1;
            const body = JSON.parse(String(init?.body ?? "{}")) as { nickname: string };
            const authHeader = getHeader(init?.headers, "Authorization");
            sim.entryPosts.push({ groupCode: "crew222222", nickname: body.nickname, authHeader });
            if (entryAttempts === 1) {
              sim.commitGroupEntry("crew222222", body.nickname, 101, authHeader);
              throw new TypeError("Failed to fetch");
            }
            const rows = sim.commitGroupEntry("crew222222", body.nickname, 101, authHeader);
            return mockJsonResponse(200, {
              day: DAY_TEST.id,
              edition_code: DAY_TEST.code,
              group_code: "crew222222",
              entry_id: 101,
              entries: rows,
            });
          }
          if (path === "/api/guess/groups/crew222222") {
            return mockJsonResponse(200, {
              day: DAY_TEST.id,
              edition_code: DAY_TEST.code,
              group_code: "crew222222",
              entries: sim.groupRows.get("crew222222") ?? [fx.mayaBoardRow],
            });
          }
          if (path === "/api/guess/board") {
            const u = new URL(typeof input === "string" ? input : input.toString(), "http://localhost");
            return mockJsonResponse(200, fx.makePublicBoard(u.searchParams.get("entry_id")));
          }
          return mockJsonResponse(200, {});
        });

      globalThis.fetch = makeFetch({ holdFirstDirect: true });
      await act(async () => {
        root?.render(<ChanceGame pack={DAY_TEST} isToday={true} initialGroupCode="crew222222" />);
      });
      await triggerAddIfOffered(host);
      await waitForCondition(() => Boolean(host.querySelector('[data-testid="save-retry-button"]')) && Boolean(heldUnlinkedBody));

      // Verify exact flat direct POST /api/guess/me/games payload.
      expect(heldUnlinkedBody).not.toBeNull();
      expect(heldUnlinkedBody!.day_pt).toBe(DAY_TEST.id);
      expect(heldUnlinkedBody!.games).toBeUndefined();

      // Click real Try saving again button while unlinked direct save is held.
      const retryBtn = host.querySelector('[data-testid="save-retry-button"]') as HTMLButtonElement | null;
      expect(retryBtn).not.toBeNull();
      await act(async () => {
        retryBtn!.click();
      });
      await waitForCondition(() => sim.entryPosts.length >= 2);

      // Pending daily save and persisted group link both carry the confirmed ID + group.
      const pending = loadPendingGuessSaves("devon-uid");
      expect(pending).toHaveLength(1);
      expect(pending[0].board_entry_id).toBe(101);
      expect(pending[0].meta_json?.group_code).toBe("crew222222");
      expect(loadPendingDailyGroupLink("devon-uid", DAY_TEST.id)?.groupCode).toBe("crew222222");

      // Original unlinked direct write commits on server BEFORE reload, while reply stays unreturned.
      sim.commitAccountSave(heldUnlinkedBody!);
      expect(sim.savedDaily?.board_entry_id).toBeNull();
      expect(sim.savedDaily?.meta_json.group_code).toBeUndefined();

      // Reload SAME browser (keep localStorage, clear in-memory refs).
      await act(async () => {
        root?.unmount();
      });
      releaseDirect.resolve();
      root = createRoot(host);
      globalThis.fetch = makeFetch({ holdFirstDirect: false });

      await act(async () => {
        root?.render(<ChanceGame pack={DAY_TEST} isToday={true} initialGroupCode="crew222222" />);
      });
      await waitForCondition(
        () =>
          sim.savedDaily?.board_entry_id === 101 &&
          sim.savedDaily?.meta_json.group_code === "crew222222" &&
          loadPendingDailyGroupLink("devon-uid", DAY_TEST.id) === null,
      );
      expect(sim.savedDaily?.board_entry_id).toBe(101);
      expect(sim.savedDaily?.meta_json.group_code).toBe("crew222222");
      expect(loadPendingDailyGroupLink("devon-uid", DAY_TEST.id)).toBeNull();

      // Empty second device reads BOTH fields from server state with one self everywhere and no Add.
      await reopenFreshDevice(fx, sim);
      assertSingleSelfOnBoardsAndGraphs(host);
    },
  );

  it("failed repair POST keeps persisted link until online reconnect succeeds and fresh read confirms both fields", async () => {
    const fx = buildFixtures();
    const sim = createServerSim(fx);
    // Server has ID-only saved Daily (unrepaired group_code).
    sim.savedDaily = {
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
      meta_json: { source: "live" },
      completed_at: `${DAY_TEST.id}T12:00:00Z`,
      answers: fx.devonAnswers,
    };
    sim.groupRows.set("crew222222", [fx.devonBoardRow, fx.mayaBoardRow]);
    savePendingDailyGroupLink("devon-uid", {
      day: DAY_TEST.id,
      groupCode: "crew222222",
      entryId: 101,
      nickname: "Devon",
      answers: fx.devonGuesses,
      stepTimes: [4, 5, 6],
      packVersion: null,
    });

    let repairAttempts = 0;
    globalThis.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = urlPath(input);
      const method = (init?.method ?? "GET").toUpperCase();
      if (path === "/api/guess/me/games" || path === "/api/guess/my/games") {
        return mockJsonResponse(200, sim.readMeGames());
      }
      if (path === "/api/guess/groups/crew222222/entries" && method === "POST") {
        repairAttempts += 1;
        const authHeader = getHeader(init?.headers, "Authorization");
        if (repairAttempts === 1) {
          throw new TypeError("offline during repair");
        }
        const rows = sim.commitGroupEntry("crew222222", "Devon", 101, authHeader);
        return mockJsonResponse(200, {
          day: DAY_TEST.id,
          edition_code: DAY_TEST.code,
          group_code: "crew222222",
          entry_id: 101,
          entries: rows,
        });
      }
      if (path === "/api/guess/groups/crew222222") {
        return mockJsonResponse(200, {
          day: DAY_TEST.id,
          edition_code: DAY_TEST.code,
          group_code: "crew222222",
          entries: sim.groupRows.get("crew222222") ?? [fx.mayaBoardRow],
        });
      }
      if (path === "/api/guess/board") {
        const u = new URL(typeof input === "string" ? input : input.toString(), "http://localhost");
        return mockJsonResponse(200, fx.makePublicBoard(u.searchParams.get("entry_id")));
      }
      return mockJsonResponse(200, {});
    });

    await act(async () => {
      root?.render(<ChanceGame pack={DAY_TEST} isToday={true} initialGroupCode="crew222222" />);
    });
    await waitForCondition(() => repairAttempts === 1);
    await flushUi(6);

    // Failed repair MUST keep the persisted pending link for retry on reconnect.
    expect(loadPendingDailyGroupLink("devon-uid", DAY_TEST.id)?.groupCode).toBe("crew222222");
    expect(sim.savedDaily?.meta_json.group_code).toBeUndefined();

    // Online reconnect retries repair even though main pendingDaily queue is empty.
    await act(async () => {
      window.dispatchEvent(new Event("online"));
    });
    await waitForCondition(
      () =>
        repairAttempts >= 2 &&
        sim.savedDaily?.meta_json.group_code === "crew222222" &&
        loadPendingDailyGroupLink("devon-uid", DAY_TEST.id) === null,
    );
    expect(sim.savedDaily?.board_entry_id).toBe(101);
    expect(sim.savedDaily?.meta_json.group_code).toBe("crew222222");
    expect(loadPendingDailyGroupLink("devon-uid", DAY_TEST.id)).toBeNull();

    await reopenFreshDevice(fx, sim);
    assertSingleSelfOnBoardsAndGraphs(host);
  });
});
