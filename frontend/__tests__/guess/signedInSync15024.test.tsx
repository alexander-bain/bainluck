/** @jest-environment jsdom */
/**
 * #15024 (Decision 692: C) — Website signed-in cross-device sync tests:
 *  - Rule 1: Save Daily, Rodeo run, and Showdown round on finish when signed in
 *  - Rule 2: Carry in finished device games on sign-in once; keep account Daily if server already has one
 *  - Rule 3: Read today's Daily on load on a second browser/device with empty localStorage (hydrate results + board row, never re-submit or offer fresh game)
 *  - Signed-out isolation: zero `/api/guess/me/*` calls when signed out
 *  - Decision 692: C wording across play/reveal and results
 */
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

let mockAuthState: {
  user: { uid: string; email?: string | null; displayName?: string | null } | null;
  isLoading: boolean;
  isAuthenticated: boolean;
  isAuthAvailable: boolean;
  authError: string | null;
  signInWithGoogle: jest.Mock;
  signInWithApple: jest.Mock;
  signOut: jest.Mock;
  getToken: jest.Mock;
} = {
  user: null,
  isLoading: false,
  isAuthenticated: false,
  isAuthAvailable: true,
  authError: null,
  signInWithGoogle: jest.fn(),
  signInWithApple: jest.fn(),
  signOut: jest.fn(),
  getToken: jest.fn(async () => null),
};

jest.mock("@/components/AuthProvider", () => ({
  useOptionalAuthContext: () => mockAuthState,
}));

jest.mock("@/lib/firebase", () => ({
  BACKEND_AUTH_KEY: "backend_auth",
  preloadFirebaseAuth: jest.fn(async () => {}),
  getIdTokenAfterAuthReady: jest.fn(async () =>
    mockAuthState.isAuthenticated ? "tok-sync-test" : null,
  ),
}));

import ChanceGame from "@/app/guess/ChanceGame";
import RodeoPage from "@/app/guess/rodeo/page";
import ShowdownPage from "@/app/guess/showdown/page";
import StartPage from "@/app/guess/start/StartPageClient";
import { emptyEntry, fullGuess, packDuo, totalPoints } from "@/lib/guess/engine";
import { GUESS_PACK } from "@/lib/guess/pack";
import { RODEO_BANK } from "@/lib/guess/rodeoBank";
import { saveBetCheckAnswer, saveGame } from "@/lib/guess/storage";
import { buildDailySyncPayload, hydrateDailyFromSyncedGame } from "@/lib/guess/sync";
import type { GamePack } from "@/lib/guess/types";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const DAY_TEST: GamePack = { ...GUESS_PACK, id: "2025-11-15", code: "p145" };

function mockJsonResponse(status: number, body: unknown): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
  } as unknown as Response;
}

async function flushUi(rounds = 5): Promise<void> {
  for (let i = 0; i < rounds; i++) {
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
  }
}

async function finishAllCards(host: HTMLDivElement, pack: GamePack): Promise<void> {
  for (let i = 0; i < pack.cards.length; i += 1) {
    const tapZero = host.querySelector('[data-testid="tap-0"]') as HTMLButtonElement | null;
    if (tapZero) {
      await act(async () => {
        tapZero.click();
      });
    }
    const lockBtn = host.querySelector('[data-testid="lock-button"]') as HTMLButtonElement;
    await act(async () => {
      lockBtn.click();
    });
    await flushUi();

    const nextBtn = host.querySelector('[data-testid="next-button"]') as HTMLButtonElement | null;
    if (nextBtn) {
      await act(async () => {
        nextBtn.click();
      });
      await flushUi();
    }
    const roundBtn = host.querySelector('[data-testid="round-button"]') as HTMLButtonElement | null;
    if (roundBtn) {
      await act(async () => {
        roundBtn.click();
      });
      await flushUi();
    }
  }
}

describe("#15024 Decision 692: C — website signed-in cross-device sync", () => {
  let host: HTMLDivElement;
  let root: Root | null = null;
  let fetchCalls: { method: string; url: string; headers: Record<string, string>; body: Record<string, unknown> | null }[] = [];

  let storedAccountDaily: Record<string, unknown> | null = null;
  let accountStreak = 0;
  let nextBoardEntryId = 901;

  beforeEach(() => {
    jest.useFakeTimers({ now: new Date("2025-11-15T20:00:00Z") });
    window.localStorage.clear();
    window.history.replaceState({}, "", "/guess");
    fetchCalls = [];
    storedAccountDaily = null;
    accountStreak = 0;
    nextBoardEntryId = 901;
    mockAuthState = {
      user: { uid: "user-alpha", email: "private-user@example.com", displayName: "Secret Real Name" },
      isLoading: false,
      isAuthenticated: true,
      isAuthAvailable: true,
      authError: null,
      signInWithGoogle: jest.fn(),
      signInWithApple: jest.fn(),
      signOut: jest.fn(),
      getToken: jest.fn(async () => (mockAuthState.isAuthenticated ? "tok-sync-test" : null)),
    };

    host = document.createElement("div");
    document.body.appendChild(host);
    window.scrollTo = jest.fn();

    global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = (init?.method ?? "GET").toUpperCase();
      const body = typeof init?.body === "string" ? (JSON.parse(init.body) as Record<string, unknown>) : null;
      const headers = (init?.headers ?? {}) as Record<string, string>;
      fetchCalls.push({ method, url, headers, body });

      if (url.includes("/api/guess/me/games/carry-in") && method === "POST") {
        const games = (body?.games ?? []) as Record<string, unknown>[];
        const results = games.map((g) => {
          if (g.game_kind === "daily" && storedAccountDaily) {
            return {
              status: "kept_existing_daily",
              client_game_id: g.client_game_id,
              game_kind: "daily",
              day_pt: g.day_pt,
              game: storedAccountDaily,
            };
          }
          if (g.game_kind === "daily") {
            storedAccountDaily = {
              id: 501,
              ...g,
              completed_at: "2025-11-15T20:00:00+00:00",
            };
            accountStreak = Math.max(accountStreak, 1);
            return {
              status: "saved",
              client_game_id: g.client_game_id,
              game_kind: "daily",
              day_pt: g.day_pt,
              game: storedAccountDaily,
            };
          }
          return {
            status: "saved",
            client_game_id: g.client_game_id,
            game_kind: g.game_kind,
            day_pt: g.day_pt,
            game: { id: 502, ...g, completed_at: "2025-11-15T20:00:00+00:00" },
          };
        });
        return mockJsonResponse(200, {
          saved_count: results.filter((r) => r.status === "saved").length,
          already_saved_count: 0,
          kept_existing_daily_count: results.filter((r) => r.status === "kept_existing_daily").length,
          results,
        });
      }

      if (url.includes("/api/guess/me/games") && method === "POST") {
        const saved = {
          id: 501,
          ...body,
          completed_at: "2025-11-15T20:00:00+00:00",
        };
        if (body?.game_kind === "daily") {
          if (!storedAccountDaily) accountStreak += 1;
          storedAccountDaily = saved;
        }
        return mockJsonResponse(200, { status: "saved", game: saved });
      }

      if (url.includes("/api/guess/me/games") && method === "GET") {
        return mockJsonResponse(200, {
          day_pt: DAY_TEST.id,
          daily_played: storedAccountDaily !== null,
          daily_game: storedAccountDaily,
          games: storedAccountDaily ? [storedAccountDaily] : [],
          daily_days_played: storedAccountDaily ? 1 : 0,
          daily_streak: accountStreak,
        });
      }

      if (url.includes("/api/guess/groups/") && url.endsWith("/entries") && method === "POST") {
        const entryId = nextBoardEntryId++;
        const nick = String(body?.nickname ?? "Player 1234");
        return mockJsonResponse(201, {
          day: DAY_TEST.id,
          edition_code: DAY_TEST.code,
          group_code: "grp12345678",
          entry_id: entryId,
          entry_key: `key-${entryId}`,
          entries: [
            {
              entry_id: entryId,
              nickname: nick,
              answers: body?.answers ?? [],
              step_times: body?.step_times ?? [],
              points: 100,
              step_points: [30, 30, 40],
              total_time_seconds: 12,
            },
          ],
        });
      }

      if (url.includes("/api/guess/board")) {
        const parsed = new URL(url, "https://example.test");
        const reqEntryId = parsed.searchParams.get("entry_id");
        const entryRow =
          storedAccountDaily && reqEntryId
            ? {
                entry_id: Number(reqEntryId),
                rank: 1,
                nickname: "Player 4421",
                points: Number(storedAccountDaily.score ?? 0),
                step_points: [0, 0, 0],
                step_labels: DAY_TEST.steps.map((s) => s.name),
                total_time_seconds: 0,
              }
            : null;
        return mockJsonResponse(200, {
          day: DAY_TEST.id,
          edition_code: DAY_TEST.code,
          steps: DAY_TEST.steps.map((s) => ({ name: s.name })),
          total_count: entryRow ? 1 : 0,
          page: 1,
          page_size: 20,
          total_pages: 1,
          entries: entryRow ? [entryRow] : [],
          me: entryRow,
        });
      }

      if (url.includes("/api/guess/rodeo/cards")) {
        return mockJsonResponse(503, { detail: "use starter bank" });
      }
      if (url.includes("/api/guess/return-forecast")) {
        return mockJsonResponse(200, { stage: "later", enabled: false });
      }
      return mockJsonResponse(200, { entries: [] });
    }) as typeof fetch;
  });

  afterEach(async () => {
    if (root) {
      await act(async () => {
        root?.unmount();
      });
      root = null;
    }
    host.remove();
    jest.useRealTimers();
    jest.restoreAllMocks();
  });

  test("shows the new streak immediately when a returning player finishes", async () => {
    accountStreak = 1;
    saveBetCheckAnswer("no");
    await act(async () => {
      root = createRoot(host);
      root.render(<ChanceGame pack={DAY_TEST} autoStartFromDoor />);
    });
    await flushUi();
    await finishAllCards(host, DAY_TEST);
    await flushUi();
    expect(accountStreak).toBe(2);
    expect(host.querySelector('[data-testid="account-daily-streak"]')?.textContent).toBe(
      "2-day streak on your account.",
    );
  });

  test("Rule 1 & Rule 3 two-device flow: Device A saves Daily to account; Device B (empty localStorage) opens straight to results + marked board row without re-submitting", async () => {
    saveBetCheckAnswer("no");
    await act(async () => {
      root = createRoot(host);
      root.render(
        <ChanceGame pack={DAY_TEST} initialGroupCode={null} isLegacyPack={false} isToday={true} />,
      );
    });
    await flushUi();

    await act(async () => {
      (host.querySelector('[data-testid="start-button"]') as HTMLButtonElement).click();
    });
    await flushUi();

    await finishAllCards(host, DAY_TEST);
    await flushUi(8);

    const saveCallsA = fetchCalls.filter((c) => c.method === "POST" && c.url.includes("/api/guess/me/games") && !c.url.includes("carry-in"));
    expect(saveCallsA).toHaveLength(1);
    const savedPayload = saveCallsA[0].body!;
    expect(savedPayload.game_kind).toBe("daily");
    expect(savedPayload.client_game_id).toBe(`web-daily-${DAY_TEST.id}`);
    expect(savedPayload.board_entry_id).toBe(901);
    expect((savedPayload.answers as unknown[]).length).toBe(DAY_TEST.cards.length);
    const serialized = JSON.stringify(savedPayload);
    expect(serialized).not.toContain("Secret Real Name");
    expect(serialized).not.toContain("private-user@example.com");
    expect(saveCallsA[0].headers.Authorization).toBe("Bearer tok-sync-test");

    const deviceAScoreText = host.querySelector('[data-testid="results-totals-line"]')?.textContent ?? "";

    // Switch to Device B: fresh root + wiped localStorage + clean fetchCalls
    await act(async () => {
      root?.unmount();
      root = null;
    });
    window.localStorage.clear();
    window.history.replaceState({}, "", "/guess");
    fetchCalls = [];
    accountStreak = 3;

    await act(async () => {
      root = createRoot(host);
      root.render(
        <ChanceGame pack={DAY_TEST} initialGroupCode={null} isLegacyPack={false} isToday={true} autoStartFromDoor={true} />,
      );
    });
    await flushUi(8);

    // Device B opens directly on results, never offers play, never re-submits group entry
    expect(host.querySelector('[data-testid="results"]')).not.toBeNull();
    expect(host.querySelector('[data-testid="lock-button"]')).toBeNull();
    expect(host.querySelector('[data-testid="results-totals-line"]')?.textContent).toBe(deviceAScoreText);
    expect(host.querySelector('[data-testid="account-daily-streak"]')?.textContent).toContain("3-day streak on your account.");

    const boardEntryPostsB = fetchCalls.filter((c) => c.method === "POST" && c.url.includes("/entries"));
    expect(boardEntryPostsB).toHaveLength(0);

    const publicBoardReadsB = fetchCalls.filter((c) => c.method === "GET" && c.url.includes("/api/guess/board"));
    expect(publicBoardReadsB.some((c) => c.url.includes("entry_id=901"))).toBe(true);
  });

  test("Rule 2 carry-in on sign-in: uploads signed-out Daily once with source='device'", async () => {
    const guestEntry = emptyEntry(DAY_TEST, "You", "here");
    guestEntry.guesses = DAY_TEST.cards.map((c) => fullGuess(c));
    saveGame({
      packId: DAY_TEST.id,
      groupCode: "grpold12345",
      joinedGroups: ["grpold12345"],
      boardNickname: "Player 1111",
      boardEntryId: 777,
      boardEntryKey: "k-777",
      phase: "results",
      index: DAY_TEST.cards.length - 1,
      turn: 0,
      here: [guestEntry],
      link: [],
    });

    await act(async () => {
      root = createRoot(host);
      root.render(
        <ChanceGame pack={DAY_TEST} initialGroupCode={null} isLegacyPack={false} isToday={true} />,
      );
    });
    await flushUi(8);

    const carryCalls = fetchCalls.filter((c) => c.method === "POST" && c.url.includes("/api/guess/me/games/carry-in"));
    expect(carryCalls).toHaveLength(1);
    const games = carryCalls[0].body!.games as Record<string, unknown>[];
    expect(games).toHaveLength(1);
    expect(games[0].board_entry_id).toBe(777);
    expect((games[0].meta_json as Record<string, unknown>).source).toBe("device");

    // Re-mounting the same user+day must NOT call carry-in a second time
    fetchCalls = [];
    await act(async () => {
      root?.unmount();
      root = null;
    });
    await act(async () => {
      root = createRoot(host);
      root.render(
        <ChanceGame pack={DAY_TEST} initialGroupCode={null} isLegacyPack={false} isToday={true} />,
      );
    });
    await flushUi(8);
    expect(fetchCalls.filter((c) => c.url.includes("/carry-in"))).toHaveLength(0);
  });

  test("Rule 2 carry-in kept_existing_daily: account Daily stays and replaces local finished Daily without touching board row", async () => {
    const otherAnswers = DAY_TEST.cards.map((card, i) => ({
      card_index: i,
      card_id: card.id,
      card_kind: card.kind,
      market_id: null,
      outcome_id: null,
      topic: card.topic,
      categories_snapshot: [],
      guess_value: fullGuess(card),
      answer_value: 50,
      abs_error: 0,
      signed_bias: 0,
      is_correct: true,
      points: 10,
    }));
    const existingServerDaily = {
      id: 400,
      game_kind: "daily",
      day_pt: DAY_TEST.id,
      client_game_id: `web-daily-${DAY_TEST.id}`,
      edition_code: DAY_TEST.code,
      board_entry_id: 555,
      score: 195,
      correct_count: 15,
      cards_count: DAY_TEST.cards.length,
      avg_miss: 0,
      step_times: [4, 4, 4],
      meta_json: { source: "live", group_code: "grpsrv55555" },
      completed_at: "2025-11-15T18:00:00+00:00",
      answers: otherAnswers,
    };

    const guestWrong = emptyEntry(DAY_TEST, "You", "here");
    guestWrong.guesses = DAY_TEST.cards.map((c) => (c.kind === "chance" ? 0 : 0));
    saveGame({
      packId: DAY_TEST.id,
      groupCode: "grploc77777",
      joinedGroups: ["grploc77777"],
      boardNickname: "Player 8888",
      boardEntryId: 888,
      boardEntryKey: "k-888",
      phase: "results",
      index: DAY_TEST.cards.length - 1,
      turn: 0,
      here: [guestWrong],
      link: [],
    });

    // Simulate race: GET first saw no daily, then carry-in returns kept_existing_daily and refresh returns existingServerDaily
    let getCount = 0;
    const origFetch = global.fetch;
    global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = (init?.method ?? "GET").toUpperCase();
      if (url.includes("/api/guess/me/games") && !url.includes("carry-in") && method === "GET") {
        getCount += 1;
        if (getCount === 1) {
          fetchCalls.push({ method, url, headers: {}, body: null });
          return mockJsonResponse(200, {
            day_pt: DAY_TEST.id,
            daily_played: false,
            daily_game: null,
            games: [],
            daily_days_played: 0,
            daily_streak: 0,
          });
        }
        storedAccountDaily = existingServerDaily;
        accountStreak = 2;
      }
      if (url.includes("/api/guess/me/games/carry-in") && method === "POST") {
        storedAccountDaily = existingServerDaily;
      }
      return origFetch(input, init);
    }) as typeof fetch;

    await act(async () => {
      root = createRoot(host);
      root.render(
        <ChanceGame pack={DAY_TEST} initialGroupCode={null} isLegacyPack={false} isToday={true} />,
      );
    });
    await flushUi(10);

    const expectedAccountTotal = totalPoints(DAY_TEST, {
      ...emptyEntry(DAY_TEST, "You", "here"),
      guesses: DAY_TEST.cards.map((c) => fullGuess(c)),
    });
    expect(host.querySelector('[data-testid="results-totals-line"]')?.textContent).toContain(
      `You ${expectedAccountTotal} of 225,`,
    );
    expect(fetchCalls.filter((c) => c.method === "DELETE")).toHaveLength(0);
    expect(fetchCalls.filter((c) => c.method === "POST" && c.url.includes("/entries"))).toHaveLength(0);
  });

  test("Signed-out isolation + Decision 692: C browser-save and results wording", async () => {
    mockAuthState = {
      ...mockAuthState,
      user: null,
      isAuthenticated: false,
      getToken: jest.fn(async () => null),
    };
    saveBetCheckAnswer("no");

    await act(async () => {
      root = createRoot(host);
      root.render(
        <ChanceGame pack={DAY_TEST} initialGroupCode={null} isLegacyPack={false} isToday={true} />,
      );
    });
    await flushUi();

    await act(async () => {
      (host.querySelector('[data-testid="start-button"]') as HTMLButtonElement).click();
    });
    await flushUi();

    // Before card 1 is answered, in-progress note stays hidden
    expect(host.querySelector('[data-testid="in-progress-browser-save-note"]')).toBeNull();

    // Answer card 1 -> first reveal shows Decision 692: C note below the rating bar in 14px main ink
    await act(async () => {
      (host.querySelector('[data-testid="tap-0"]') as HTMLButtonElement).click();
    });
    await act(async () => {
      (host.querySelector('[data-testid="lock-button"]') as HTMLButtonElement).click();
    });
    await flushUi();

    const firstRevealNote = host.querySelector('[data-testid="in-progress-browser-save-note"]');
    const ratingBar = host.querySelector('[data-testid="card-rating-bar"]');
    expect(firstRevealNote?.textContent).toBe(
      "Your answers are saved in this browser. Come back here to finish.",
    );
    expect(firstRevealNote?.className).toContain("text-sm");
    expect(firstRevealNote?.className).toContain("text-text-primary");
    expect(firstRevealNote?.className).not.toContain("text-xs");
    expect(firstRevealNote?.className).not.toContain("text-text-secondary");
    expect(ratingBar).not.toBeNull();
    expect(
      Boolean(ratingBar!.compareDocumentPosition(firstRevealNote!) & Node.DOCUMENT_POSITION_FOLLOWING),
    ).toBe(true);

    // Move to card 2 -> absent on card screen and on later reveals; shown again at step-end
    await act(async () => {
      (host.querySelector('[data-testid="next-button"]') as HTMLButtonElement).click();
    });
    await flushUi();
    expect(host.querySelector('[data-testid="in-progress-browser-save-note"]')).toBeNull();

    // Finish remaining cards while signed out; check step-end shows the note too
    let sawLaterRevealWithoutNote = false;
    let sawStepEndNote = false;
    for (let i = 1; i < DAY_TEST.cards.length; i += 1) {
      const tapZero = host.querySelector('[data-testid="tap-0"]') as HTMLButtonElement | null;
      if (tapZero) {
        await act(async () => {
          tapZero.click();
        });
      }
      await act(async () => {
        (host.querySelector('[data-testid="lock-button"]') as HTMLButtonElement).click();
      });
      await flushUi();
      expect(host.querySelector('[data-testid="in-progress-browser-save-note"]')).toBeNull();
      sawLaterRevealWithoutNote = true;
      const nextBtn = host.querySelector('[data-testid="next-button"]') as HTMLButtonElement | null;
      if (nextBtn) {
        await act(async () => {
          nextBtn.click();
        });
        await flushUi();
      }
      const roundBtn = host.querySelector('[data-testid="round-button"]') as HTMLButtonElement | null;
      if (roundBtn) {
        const stepEndNote = host.querySelector('[data-testid="in-progress-browser-save-note"]');
        if (roundBtn.textContent?.includes("On to")) {
          // #15273 Block 4: browser-resume confirmation is shown only once (card 1 reveal).
          expect(stepEndNote).toBeNull();
          sawStepEndNote = true;
        }
        await act(async () => {
          roundBtn.click();
        });
        await flushUi();
      }
    }
    expect(sawLaterRevealWithoutNote).toBe(true);
    expect(sawStepEndNote).toBe(true);

    // Zero `/api/guess/me/*` calls when signed out
    expect(fetchCalls.filter((c) => c.url.includes("/api/guess/me"))).toHaveLength(0);
    // Decision 692: C results lines
    expect(host.querySelector('[data-testid="results-sign-in-profile-line"]')?.textContent).toBe(
      "Add today's answers to your profile. Free.",
    );
    expect(host.querySelector('[data-testid="results-sign-in-button"]')?.textContent).toBe("Sign in");
    expect(host.querySelector('[data-testid="results-board-context"]')?.textContent).toBe(
      "Your score is on today's board.",
    );
  });

  test("Start page Rule 3: signed-in player with empty localStorage flips to played when GET /api/guess/me/games returns daily_played=true", async () => {
    storedAccountDaily = {
      id: 600,
      game_kind: "daily",
      day_pt: DAY_TEST.id,
      client_game_id: `web-daily-${DAY_TEST.id}`,
      edition_code: DAY_TEST.code,
      board_entry_id: 901,
      score: 120,
      correct_count: 10,
      cards_count: 15,
      avg_miss: 8,
      step_times: [5, 5, 5],
      meta_json: { source: "live" },
      completed_at: "2025-11-15T19:00:00+00:00",
    };

    await act(async () => {
      root = createRoot(host);
      root.render(<StartPage />);
    });
    await flushUi(6);

    expect(host.querySelector('[data-testid="start-today"]')?.textContent).toBe("See today's game");
    const link = host.querySelector<HTMLAnchorElement>('[data-testid="start-today"]')!;
    // The bare game URL sends a browser without a local game back to the door,
    // and today's address never names `day` (Call 283).
    expect(new URL(link.href).pathname).toBe("/guess");
    expect(new URL(link.href).searchParams.get("day")).toBeNull();
    expect(host.querySelector('[data-testid="start-way-rodeo"]')).not.toBeNull();
    expect(host.querySelector('[data-testid="start-way-showdown"]')).not.toBeNull();
  });

  test("Rodeo finish syncs run to POST /api/guess/me/games when signed in", async () => {
    await act(async () => {
      root = createRoot(host);
      root.render(<RodeoPage />);
    });
    await flushUi(6);

    // Move slider away from 50 (>20 off from every bank answer or repeat up to 3 cards to trigger end)
    for (let step = 0; step < 5; step += 1) {
      const slider = host.querySelector('input[type="range"]') as HTMLInputElement | null;
      if (slider) {
        const currentAnswer = RODEO_BANK[0].answer;
        const farGuess = currentAnswer >= 50 ? 5 : 95;
        const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set;
        await act(async () => {
          setter?.call(slider, String(farGuess));
          slider.dispatchEvent(new Event("change", { bubbles: true }));
          slider.dispatchEvent(new Event("input", { bubbles: true }));
        });
      }
      const lockBtn = host.querySelector('[data-testid="rodeo-lock"]') as HTMLButtonElement | null;
      if (lockBtn) {
        await act(async () => {
          lockBtn.click();
        });
        await flushUi();
      }
      const syncPost = fetchCalls.find((c) => c.method === "POST" && c.url.includes("/api/guess/me/games"));
      if (syncPost) break;
      const nextBtn = host.querySelector('[data-testid="rodeo-next"]') as HTMLButtonElement | null;
      if (nextBtn) {
        await act(async () => {
          nextBtn.click();
        });
        await flushUi();
      }
    }

    const rodeoPosts = fetchCalls.filter((c) => c.method === "POST" && c.url.includes("/api/guess/me/games"));
    expect(rodeoPosts.length).toBeGreaterThanOrEqual(1);
    expect(rodeoPosts[0].body!.game_kind).toBe("rodeo");
    expect((rodeoPosts[0].body!.answers as unknown[]).length).toBeGreaterThanOrEqual(1);
  });

  test("Showdown finish syncs round to POST /api/guess/me/games without leaking opponent names", async () => {
    await act(async () => {
      root = createRoot(host);
      root.render(<ShowdownPage />);
    });
    await flushUi(6);

    const inputs = host.querySelectorAll('input[type="text"]');
    if (inputs[0] && inputs[1]) {
      const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set;
      await act(async () => {
        setter?.call(inputs[0], "AliceSecret");
        inputs[0].dispatchEvent(new Event("input", { bubbles: true }));
        setter?.call(inputs[1], "BobSecret");
        inputs[1].dispatchEvent(new Event("input", { bubbles: true }));
      });
    }

    await act(async () => {
      (host.querySelector('[data-testid="showdown-start"]') as HTMLButtonElement).click();
    });
    await flushUi();

    for (let cardIdx = 0; cardIdx < 10; cardIdx += 1) {
      await act(async () => {
        (host.querySelector('[data-testid="showdown-show"]') as HTMLButtonElement).click();
      });
      await flushUi();
      await act(async () => {
        (host.querySelector('[data-testid="showdown-next"]') as HTMLButtonElement).click();
      });
      await flushUi();
    }

    const sdPosts = fetchCalls.filter((c) => c.method === "POST" && c.url.includes("/api/guess/me/games"));
    expect(sdPosts).toHaveLength(1);
    const body = sdPosts[0].body!;
    expect(body.game_kind).toBe("showdown");
    expect((body.answers as unknown[]).length).toBe(10);
    const meta = body.meta_json as Record<string, unknown>;
    expect(meta.opponent).toBe("in_person");
    expect(["win", "loss", "tie"]).toContain(meta.result);
    const rawJson = JSON.stringify(body);
    expect(rawJson).not.toContain("AliceSecret");
    expect(rawJson).not.toContain("BobSecret");
    expect(rawJson).not.toContain("Secret Real Name");
  });

  test("Duo guess with a = 0 (packDuo(0, 40) <= 100) round-trips losslessly through sync payload and hydration", () => {
    const duoPack: GamePack = {
      ...DAY_TEST,
      cards: DAY_TEST.cards.map((card, idx) =>
        idx === 0
          ? {
              id: "duo-zero",
              flavor: "duo",
              kind: "duo",
              ours: false,
              topic: card.topic,
              emoji: "🎯",
              prompt: "Two targets",
              short: "Two targets",
              context: "Test duo card",
              parts: [
                { label: "First", short: "First", emoji: "1️⃣", answer: 10 },
                { label: "Second", short: "Second", emoji: "2️⃣", answer: 40 },
              ],
              roastFar: "{part} missed.",
            }
          : card,
      ),
    };
    const entry = emptyEntry(duoPack, "You", "here");
    entry.guesses = duoPack.cards.map((card, idx) => (idx === 0 ? packDuo(0, 40) : fullGuess(card)));

    const payload = buildDailySyncPayload(duoPack, entry, {
      editionCode: duoPack.code,
      boardEntryId: 912,
      groupCode: "grp12345678",
      source: "live",
    });
    expect(payload.answers[0].guess_value).toBe(20);
    const hydrated = hydrateDailyFromSyncedGame(duoPack, {
      id: 700,
      game_kind: "daily",
      day_pt: duoPack.id,
      client_game_id: payload.client_game_id,
      edition_code: payload.edition_code,
      board_entry_id: payload.board_entry_id,
      score: payload.score,
      correct_count: payload.correct_count,
      cards_count: payload.cards_count,
      avg_miss: payload.avg_miss,
      step_times: payload.step_times,
      meta_json: payload.meta_json,
      completed_at: "2025-11-15T20:00:00+00:00",
      answers: payload.answers.map((a) => ({ ...a, answered_at: "2025-11-15T20:00:00+00:00" })),
    });

    expect(hydrated.entry.guesses[0]).toBe(packDuo(0, 40));
    expect(totalPoints(duoPack, hydrated.entry)).toBe(payload.score);
  });
});
