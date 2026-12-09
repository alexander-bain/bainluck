/** @jest-environment jsdom */
/**
 * #15268 (Child E2, Call 259) — Guard tests for signed-in failure & retry:
 *  - Parameterized Daily, Rodeo, Showdown: failure on POST /api/guess/me/games leaves
 *    the run queued on-device with stable client_game_id, shows Call 248 copy
 *    ("Not saved. Tap again."), and replays on manual tap or reload + online reconnect.
 *  - Signed-in "Back tomorrow?" self-forecast checks HTTP status AND `recorded` field,
 *    keeps pending state on failure or `{ recorded: false }`, shows Call 248 copy,
 *    and retries on tap or online reconnect.
 *  - Signed-out games and "Back tomorrow?" never queue account sync entries.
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
    mockAuthState.isAuthenticated ? "tok-e2-test" : null,
  ),
}));

import ChanceGame from "@/app/guess/ChanceGame";
import RodeoPage from "@/app/guess/rodeo/page";
import ShowdownPage from "@/app/guess/showdown/page";
import { GUESS_PACK } from "@/lib/guess/pack";
import { RODEO_BANK } from "@/lib/guess/rodeoBank";
import {
  loadPendingReturnForecastSelection,
  type ReturnForecastResponse,
} from "@/lib/guess/returnForecast";
import { saveBetCheckAnswer } from "@/lib/guess/storage";
import {
  ACCOUNT_SAVE_RETRY_COPY,
  loadPendingGuessSaves,
} from "@/lib/guess/sync";
import type { GamePack } from "@/lib/guess/types";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const DAY_TEST: GamePack = { ...GUESS_PACK, id: "2024-11-15", code: "p145" };
const USER_UID = "user-maya-e2";

function mockJsonResponse(status: number, body: unknown): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
  } as unknown as Response;
}

async function flushUi(rounds = 6): Promise<void> {
  for (let i = 0; i < rounds; i++) {
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
  }
}

function buildFirstSessionForecast(): ReturnForecastResponse {
  return {
    mode: "session",
    stage: "first_session",
    day: DAY_TEST.id,
    base_pct: 38,
    basis: "Of 200 players on their first day, 75 came back the next day.",
    rules: {
      base_pct: 24,
      base_basis: "Based on what you played today.",
      deltas: {
        easy_finished: { delta: 6, reason: "Finished the Easy cards." },
        all_finished: { delta: 12, reason: "Finished all 15 cards." },
        self_yes: { delta: 18, reason: "You said yes to tomorrow." },
        self_maybe: { delta: 4, reason: "You said maybe to tomorrow." },
        self_no: { delta: -10, reason: "You said not tomorrow." },
        ask_challenge: { delta: 6, reason: "Sent a challenge to a friend." },
        ask_follow: { delta: 6, reason: "Followed a team or market." },
        ask_reminder: { delta: 8, reason: "Turned on the daily reminder." },
        ask_account: { delta: 8, reason: "Saved your game to an account." },
      },
      observed_bases: {
        plain: { key: "plain", n: 200, returned: 75, pct: 38, margin_pct: 6, sentence: null },
        easy_finished: { key: "easy_finished", n: 150, returned: 63, pct: 42, margin_pct: 8, sentence: null },
        all_finished: { key: "all_finished", n: 100, returned: 60, pct: 60, margin_pct: 10, sentence: null },
        self_yes: { key: "self_yes", n: 100, returned: 66, pct: 66, margin_pct: 9, sentence: null },
      },
    },
    yesterday: null,
  };
}

async function completeDaily(host: HTMLDivElement): Promise<void> {
  await act(async () => {
    (host.querySelector('[data-testid="start-button"]') as HTMLButtonElement).click();
  });
  await flushUi();
  for (let i = 0; i < DAY_TEST.cards.length; i += 1) {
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

async function completeRodeo(host: HTMLDivElement): Promise<void> {
  const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set;
  for (let step = 0; step < RODEO_BANK.length; step += 1) {
    const slider = host.querySelector('input[type="range"]') as HTMLInputElement | null;
    if (slider) {
      const card = RODEO_BANK.find((c) => host.textContent?.includes(c.prompt)) ?? RODEO_BANK[step % RODEO_BANK.length];
      const farGuess = card.answer >= 50 ? 2 : 98;
      await act(async () => {
        setter?.call(slider, String(farGuess));
        slider.dispatchEvent(new Event("change", { bubbles: true }));
        slider.dispatchEvent(new Event("input", { bubbles: true }));
      });
    }
    const lockBtn = host.querySelector('[data-testid="rodeo-lock"]') as HTMLButtonElement | null;
    if (!lockBtn) break;
    await act(async () => {
      lockBtn.click();
    });
    await flushUi();
    const nextBtn = host.querySelector('[data-testid="rodeo-next"]') as HTMLButtonElement | null;
    if (!nextBtn || nextBtn.textContent?.includes("Ride again")) break;
    await act(async () => {
      nextBtn.click();
    });
    await flushUi();
  }
}

async function completeShowdown(host: HTMLDivElement): Promise<void> {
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
}

describe("#15268 (Child E2, Call 259) — signed-in failure recovery on Daily, Rodeo, Showdown, and Back tomorrow", () => {
  let host: HTMLDivElement;
  let root: Root | null = null;
  let fetchCalls: { method: string; url: string; body: Record<string, unknown> | null }[] = [];
  let gamePostMode: "fail_500" | "network_error" | "ok" = "ok";
  let returnActivityMode: "unrecorded_200" | "network_error" | "recorded_200" = "recorded_200";
  let accountGames: Record<string, unknown>[] = [];
  let returnForecastEnabled = false;
  let nextBoardEntryId = 701;

  function renderGame(kind: "daily" | "rodeo" | "showdown") {
    if (kind === "daily") {
      return <ChanceGame pack={DAY_TEST} initialGroupCode={null} isLegacyPack={false} isToday={true} />;
    }
    if (kind === "rodeo") {
      return <RodeoPage />;
    }
    return <ShowdownPage />;
  }

  function retrySelector(kind: "daily" | "rodeo" | "showdown"): string {
    return `[data-testid="${kind}-account-sync-retry"]`;
  }

  beforeEach(() => {
    jest.useFakeTimers({ now: new Date("2024-11-15T20:00:00Z") });
    window.localStorage.clear();
    window.history.replaceState({}, "", "/guess");
    fetchCalls = [];
    gamePostMode = "ok";
    returnActivityMode = "recorded_200";
    accountGames = [];
    returnForecastEnabled = false;
    nextBoardEntryId = 701;

    mockAuthState = {
      user: { uid: USER_UID, email: "maya@example.com", displayName: "Maya" },
      isLoading: false,
      isAuthenticated: true,
      isAuthAvailable: true,
      authError: null,
      signInWithGoogle: jest.fn(),
      signInWithApple: jest.fn(),
      signOut: jest.fn(),
      getToken: jest.fn(async () => (mockAuthState.isAuthenticated ? "tok-e2-test" : null)),
    };

    host = document.createElement("div");
    document.body.appendChild(host);
    window.scrollTo = jest.fn();

    global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = (init?.method ?? "GET").toUpperCase();
      const body = typeof init?.body === "string" ? (JSON.parse(init.body) as Record<string, unknown>) : null;
      fetchCalls.push({ method, url, body });

      if (url.includes("/api/guess/me/games/carry-in") && method === "POST") {
        return mockJsonResponse(200, {
          saved_count: 0,
          already_saved_count: 0,
          kept_existing_daily_count: 0,
          results: [],
        });
      }

      if (url.includes("/api/guess/me/games") && method === "POST") {
        if (gamePostMode === "network_error") {
          throw new Error("network down");
        }
        if (gamePostMode === "fail_500") {
          return mockJsonResponse(500, { detail: "server unavailable" });
        }
        const saved = {
          id: 900 + accountGames.length + 1,
          ...body,
          completed_at: "2024-11-15T20:00:00+00:00",
        };
        const existingIdx = accountGames.findIndex((g) => g.client_game_id === body?.client_game_id);
        if (existingIdx >= 0) {
          return mockJsonResponse(200, { status: "already_saved", game: accountGames[existingIdx] });
        }
        accountGames.push(saved);
        return mockJsonResponse(200, { status: "saved", game: saved });
      }

      if (url.includes("/api/guess/me/games") && method === "GET") {
        const dailyGame = accountGames.find((g) => g.game_kind === "daily") ?? null;
        return mockJsonResponse(200, {
          day_pt: DAY_TEST.id,
          daily_played: dailyGame !== null,
          daily_game: dailyGame,
          games: accountGames,
          daily_days_played: dailyGame ? 1 : 0,
          daily_streak: dailyGame ? 1 : 0,
        });
      }

      if (url.includes("/api/guess/return-forecast/activity") && method === "POST") {
        if (returnActivityMode === "network_error") {
          throw new Error("network down");
        }
        if (returnActivityMode === "unrecorded_200") {
          return mockJsonResponse(200, { recorded: false });
        }
        return mockJsonResponse(200, { recorded: true, stage: "first_session" });
      }

      if (url.includes("/api/guess/return-forecast")) {
        if (!returnForecastEnabled) {
          return mockJsonResponse(200, { stage: "later", enabled: false });
        }
        return mockJsonResponse(200, buildFirstSessionForecast());
      }

      if (url.includes("/api/guess/groups/") && url.endsWith("/entries") && method === "POST") {
        const entryId = nextBoardEntryId++;
        return mockJsonResponse(201, {
          day: DAY_TEST.id,
          edition_code: DAY_TEST.code,
          group_code: "grp12345678",
          entry_id: entryId,
          entry_key: `key-${entryId}`,
          entries: [
            {
              entry_id: entryId,
              nickname: String(body?.nickname ?? "Maya"),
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
        return mockJsonResponse(200, {
          day: DAY_TEST.id,
          edition_code: DAY_TEST.code,
          steps: DAY_TEST.steps.map((s) => ({ name: s.name })),
          total_count: 0,
          page: 1,
          page_size: 20,
          total_pages: 1,
          entries: [],
          me: null,
        });
      }

      if (url.includes("/api/guess/rodeo/cards")) {
        return mockJsonResponse(503, { detail: "use starter bank" });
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

  it.each(["daily", "rodeo", "showdown"] as const)(
    "%s: queues pending save with Call 248 copy on failure and flushes the same client_game_id once on reload + online",
    async (kind) => {
      saveBetCheckAnswer("no");
      gamePostMode = "fail_500";

      await act(async () => {
        root = createRoot(host);
        root.render(renderGame(kind));
      });
      await flushUi();

      if (kind === "daily") await completeDaily(host);
      else if (kind === "rodeo") await completeRodeo(host);
      else await completeShowdown(host);
      await flushUi(8);

      const pendingAfterFail = loadPendingGuessSaves(USER_UID);
      expect(pendingAfterFail).toHaveLength(1);
      expect(pendingAfterFail[0].game_kind).toBe(kind);
      const clientGameId = pendingAfterFail[0].client_game_id;
      expect(typeof clientGameId).toBe("string");
      expect(clientGameId.length).toBeGreaterThan(0);

      const retryBtn = host.querySelector(retrySelector(kind)) as HTMLButtonElement | null;
      expect(retryBtn).not.toBeNull();
      expect(retryBtn?.textContent).toBe(ACCOUNT_SAVE_RETRY_COPY);
      expect(ACCOUNT_SAVE_RETRY_COPY).toBe("Not saved. Tap again.");
      expect(accountGames).toHaveLength(0);

      // Tapping retry while still offline keeps the pending entry with the same client_game_id
      gamePostMode = "network_error";
      await act(async () => {
        retryBtn!.click();
      });
      await flushUi();
      expect(loadPendingGuessSaves(USER_UID)).toHaveLength(1);
      expect(loadPendingGuessSaves(USER_UID)[0].client_game_id).toBe(clientGameId);
      expect(host.querySelector(retrySelector(kind))).not.toBeNull();

      // Reload (unmount + remount) while still offline keeps pending state and retry affordance
      await act(async () => {
        root?.unmount();
      });
      await act(async () => {
        root = createRoot(host);
        root.render(renderGame(kind));
      });
      await flushUi(8);

      expect(loadPendingGuessSaves(USER_UID)).toHaveLength(1);
      expect(loadPendingGuessSaves(USER_UID)[0].client_game_id).toBe(clientGameId);
      expect(host.querySelector(retrySelector(kind))?.textContent).toBe("Not saved. Tap again.");

      // Reconnect (`online` event) while server accepts -> acknowledged once, pending cleared, button gone
      gamePostMode = "ok";
      const postsBeforeReconnect = fetchCalls.filter(
        (c) => c.method === "POST" && c.url.endsWith("/api/guess/me/games"),
      ).length;

      await act(async () => {
        window.dispatchEvent(new Event("online"));
      });
      await flushUi(8);

      const postCallsAfterReconnect = fetchCalls.filter(
        (c) => c.method === "POST" && c.url.endsWith("/api/guess/me/games"),
      );
      expect(postCallsAfterReconnect.length).toBe(postsBeforeReconnect + 1);
      expect(postCallsAfterReconnect[postCallsAfterReconnect.length - 1].body?.client_game_id).toBe(
        clientGameId,
      );
      expect(loadPendingGuessSaves(USER_UID)).toHaveLength(0);
      expect(host.querySelector(retrySelector(kind))).toBeNull();
      expect(accountGames).toHaveLength(1);
      expect(accountGames[0].client_game_id).toBe(clientGameId);

      // A second `online` event does not replay an already-cleared game
      const postCountAtCleared = fetchCalls.filter(
        (c) => c.method === "POST" && c.url.endsWith("/api/guess/me/games"),
      ).length;
      await act(async () => {
        window.dispatchEvent(new Event("online"));
      });
      await flushUi();
      expect(
        fetchCalls.filter((c) => c.method === "POST" && c.url.endsWith("/api/guess/me/games")),
      ).toHaveLength(postCountAtCleared);
    },
  );

  it.each(["daily", "rodeo", "showdown"] as const)(
    "%s: manual tap on 'Not saved. Tap again.' flushes when server recovers",
    async (kind) => {
      saveBetCheckAnswer("no");
      gamePostMode = "fail_500";

      await act(async () => {
        root = createRoot(host);
        root.render(renderGame(kind));
      });
      await flushUi();

      if (kind === "daily") await completeDaily(host);
      else if (kind === "rodeo") await completeRodeo(host);
      else await completeShowdown(host);
      await flushUi(8);

      const clientGameId = loadPendingGuessSaves(USER_UID)[0].client_game_id;
      const retryBtn = host.querySelector(retrySelector(kind)) as HTMLButtonElement | null;
      expect(retryBtn?.textContent).toBe("Not saved. Tap again.");

      gamePostMode = "ok";
      await act(async () => {
        retryBtn!.click();
      });
      await flushUi(8);

      expect(loadPendingGuessSaves(USER_UID)).toHaveLength(0);
      expect(host.querySelector(retrySelector(kind))).toBeNull();
      expect(accountGames).toHaveLength(1);
      expect(accountGames[0].client_game_id).toBe(clientGameId);
    },
  );

  it("Back tomorrow? self-forecast keeps pending on { recorded: false } and network failure, then flushes on tap or online", async () => {
    saveBetCheckAnswer("no");
    returnForecastEnabled = true;
    returnActivityMode = "unrecorded_200";

    await act(async () => {
      root = createRoot(host);
      root.render(
        <ChanceGame pack={DAY_TEST} initialGroupCode={null} isLegacyPack={false} isToday={true} />,
      );
    });
    await flushUi();

    await completeDaily(host);
    await flushUi(8);

    const yesBtn = host.querySelector('[data-testid="return-self-yes"]') as HTMLButtonElement | null;
    expect(yesBtn).not.toBeNull();

    // 1. Server responds HTTP 200 `{ recorded: false }` -> still pending + Call 248 retry button visible
    await act(async () => {
      yesBtn!.click();
    });
    await flushUi(6);

    expect(loadPendingReturnForecastSelection(DAY_TEST.id)).toEqual(
      expect.objectContaining({ dayPt: DAY_TEST.id, self_forecast: "yes" }),
    );
    const forecastRetry = host.querySelector(
      '[data-testid="return-forecast-sync-retry"]',
    ) as HTMLButtonElement | null;
    expect(forecastRetry?.textContent).toBe("Not saved. Tap again.");

    // 2. Tap retry while network rejects -> stays pending
    returnActivityMode = "network_error";
    await act(async () => {
      forecastRetry!.click();
    });
    await flushUi(6);
    expect(loadPendingReturnForecastSelection(DAY_TEST.id)).toEqual(
      expect.objectContaining({ dayPt: DAY_TEST.id, self_forecast: "yes" }),
    );
    expect(host.querySelector('[data-testid="return-forecast-sync-retry"]')).not.toBeNull();

    // 3. Reconnect (`online`) while server responds `{ recorded: true }` -> clears pending and hides retry button
    returnActivityMode = "recorded_200";
    await act(async () => {
      window.dispatchEvent(new Event("online"));
    });
    await flushUi(6);

    expect(loadPendingReturnForecastSelection(DAY_TEST.id)).toBeNull();
    expect(host.querySelector('[data-testid="return-forecast-sync-retry"]')).toBeNull();

    // 4. Subsequent change while `{ recorded: false }` then manual tap retry -> clears pending
    returnActivityMode = "unrecorded_200";
    const maybeBtn = host.querySelector('[data-testid="return-self-maybe"]') as HTMLButtonElement;
    await act(async () => {
      maybeBtn.click();
    });
    await flushUi(6);
    expect(loadPendingReturnForecastSelection(DAY_TEST.id)).toEqual(
      expect.objectContaining({ dayPt: DAY_TEST.id, self_forecast: "maybe" }),
    );
    const retryAfterMaybe = host.querySelector(
      '[data-testid="return-forecast-sync-retry"]',
    ) as HTMLButtonElement;
    expect(retryAfterMaybe?.textContent).toBe("Not saved. Tap again.");

    returnActivityMode = "recorded_200";
    await act(async () => {
      retryAfterMaybe.click();
    });
    await flushUi(6);
    expect(loadPendingReturnForecastSelection(DAY_TEST.id)).toBeNull();
    expect(host.querySelector('[data-testid="return-forecast-sync-retry"]')).toBeNull();
  });

  it("signed-out Daily finish and Back tomorrow? selection do not queue account sync entries", async () => {
    mockAuthState = {
      ...mockAuthState,
      user: null,
      isAuthenticated: false,
      getToken: jest.fn(async () => null),
    };
    saveBetCheckAnswer("no");
    returnForecastEnabled = true;
    gamePostMode = "network_error";
    returnActivityMode = "unrecorded_200";

    await act(async () => {
      root = createRoot(host);
      root.render(
        <ChanceGame pack={DAY_TEST} initialGroupCode={null} isLegacyPack={false} isToday={true} />,
      );
    });
    await flushUi();

    await completeDaily(host);
    await flushUi(8);

    const yesBtn = host.querySelector('[data-testid="return-self-yes"]') as HTMLButtonElement | null;
    expect(yesBtn).not.toBeNull();
    await act(async () => {
      yesBtn!.click();
    });
    await flushUi(6);

    expect(fetchCalls.filter((c) => c.url.includes("/api/guess/me"))).toHaveLength(0);
    expect(loadPendingGuessSaves(USER_UID)).toEqual([]);
    expect(loadPendingReturnForecastSelection(DAY_TEST.id)).toBeNull();
    expect(host.querySelector('[data-testid="daily-account-sync-retry"]')).toBeNull();
    expect(host.querySelector('[data-testid="return-forecast-sync-retry"]')).toBeNull();
  });
});
