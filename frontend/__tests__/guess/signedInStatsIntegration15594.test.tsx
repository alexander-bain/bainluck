/**
 * @jest-environment jsdom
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

let mockAuthState = {
  user: null as { uid: string; email?: string | null; displayName?: string | null } | null,
  isLoading: false,
  isAuthenticated: false,
  isAuthAvailable: true,
  authError: null as string | null,
  signInWithGoogle: jest.fn(),
  signInWithApple: jest.fn(),
  signOut: jest.fn(),
  getToken: jest.fn(async () => null as string | null),
};

jest.mock("@/components/AuthProvider", () => ({
  useOptionalAuthContext: () => mockAuthState,
}));

jest.mock("@/lib/firebase", () => ({
  BACKEND_AUTH_KEY: "backend_auth",
  preloadFirebaseAuth: jest.fn(async () => {}),
  getIdTokenAfterAuthReady: jest.fn(async () =>
    mockAuthState.isAuthenticated ? "tok-stats-test" : null,
  ),
}));

import ChanceGame from "@/app/guess/ChanceGame";
import { emptyEntry, fullGuess } from "@/lib/guess/engine";
import { GUESS_PACK } from "@/lib/guess/pack";
import { saveBetCheckAnswer, saveGame } from "@/lib/guess/storage";
import type { GamePack } from "@/lib/guess/types";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const DAY_TEST: GamePack = { ...GUESS_PACK, id: "2025-11-15", code: "p155" };

function mockJsonResponse(status: number, body: unknown): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
  } as unknown as Response;
}

async function waitForCondition(predicate: () => boolean, timeoutMs = 1500): Promise<void> {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    if (predicate()) return;
    await act(async () => {
      await new Promise((r) => setTimeout(r, 15));
    });
  }
  throw new Error("Timed out waiting for condition");
}

function seedFinishedLocalDaily(dayId: string): void {
  saveBetCheckAnswer("no");
  const entry = {
    ...emptyEntry(DAY_TEST, "Maya", "here"),
    guesses: DAY_TEST.cards.map((c) => fullGuess(c)),
    entryId: 401,
  };
  saveGame({
    packId: dayId,
    phase: "results",
    index: DAY_TEST.cards.length - 1,
    turn: 0,
    here: [entry],
    link: [],
    boardNickname: "Maya",
    boardEntryId: 401,
    boardEntryKey: "ek-401",
  });
}

describe("#15594 — ChanceGame signed-in stats & public board badge integration", () => {
  const originalFetch = global.fetch;
  let host: HTMLElement;
  let root: Root;

  beforeEach(() => {
    jest.useFakeTimers({
      now: new Date("2025-11-15T20:00:00Z"),
      doNotFake: ["setTimeout", "clearTimeout"],
    });
    window.localStorage.clear();
    window.sessionStorage.clear();
    window.history.replaceState({}, "", "/guess");
    host = document.createElement("div");
    document.body.appendChild(host);
    root = createRoot(host);
    mockAuthState = {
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
  });

  afterEach(async () => {
    await act(async () => {
      root.unmount();
    });
    host.remove();
    global.fetch = originalFetch;
    jest.useRealTimers();
  });

  it("loads /api/guess/me/stats when signed in, renders stats, and shows Signed in pill on matching board rows", async () => {
    seedFinishedLocalDaily(DAY_TEST.id);
    mockAuthState = {
      ...mockAuthState,
      user: { uid: "uid-maya", displayName: "Maya" },
      isAuthenticated: true,
      getToken: jest.fn(async () => "tok-maya"),
    };

    const fetchMock = jest.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/api/guess/me/stats")) {
        return mockJsonResponse(200, {
          available: true,
          error: null,
          days_played: 3,
          current_streak: 3,
          best_streak: 3,
          best_score: 210,
          average_score: 190,
          accuracy_by_topic: {
            Sports: { hits: 9, cards: 10, earned_points: 180, max_points: 200, accuracy: 0.9 },
          },
          recent_plays: [{ day: "2025-11-15", score: 210, correct_count: 11 }],
        });
      }
      if (url.includes("/api/guess/me/games")) {
        return mockJsonResponse(200, {
          daily_played: true,
          daily_streak: 3,
          daily_game: null,
          rodeo_best_run: 0,
          showdown_played: 0,
        });
      }
      if (url.includes("/api/guess/board")) {
        return mockJsonResponse(200, {
          day: DAY_TEST.id,
          total_count: 2,
          page: 1,
          page_size: 25,
          entries: [
            {
              entry_id: 401,
              rank: 1,
              nickname: "Maya",
              points: 210,
              step_points: [50, 70, 90],
              is_signed_in: true,
            },
            {
              entry_id: 402,
              rank: 2,
              nickname: "Devon",
              points: 180,
              step_points: [40, 60, 80],
              is_signed_in: false,
            },
          ],
          pure_luck: null,
        });
      }
      return mockJsonResponse(200, {});
    });
    global.fetch = fetchMock as unknown as typeof fetch;

    await act(async () => {
      root.render(<ChanceGame pack={DAY_TEST} isToday={false} />);
    });

    await waitForCondition(() => host.querySelector('[data-testid="signed-in-stats"]') !== null);
    await waitForCondition(() => host.querySelector('[data-testid="public-board-signed-in-401"]') !== null);

    expect(host.querySelector('[data-testid="stats-current-streak"]')?.textContent).toBe("3-day streak");
    expect(host.querySelector('[data-testid="stats-best-score"]')?.textContent).toBe("210");
    expect(host.querySelector('[data-testid="stats-topic-Sports"]')?.textContent).toContain("90% (9 of 10)");
    expect(host.querySelector('[data-testid="public-board-signed-in-401"]')?.textContent).toBe("Signed in");
    expect(host.querySelector('[data-testid="public-board-signed-in-402"]')).toBeNull();
  });

  it("never fetches /api/guess/me/stats and renders no stats panel when signed out", async () => {
    seedFinishedLocalDaily(DAY_TEST.id);
    const fetchMock = jest.fn(async () =>
      mockJsonResponse(200, {
        day: DAY_TEST.id,
        total_count: 0,
        page: 1,
        page_size: 25,
        entries: [],
        pure_luck: null,
      }),
    );
    global.fetch = fetchMock as unknown as typeof fetch;

    await act(async () => {
      root.render(<ChanceGame pack={DAY_TEST} isToday={false} />);
    });
    await waitForCondition(() => host.querySelector('[data-testid="results"]') !== null);

    const calledUrls = (fetchMock.mock.calls as unknown[][]).map((c) => String(c[0]));
    expect(calledUrls.some((u) => u.includes("/api/guess/me/stats"))).toBe(false);
    expect(host.querySelector('[data-testid="signed-in-stats"]')).toBeNull();
    expect(host.querySelector('[data-testid="signed-in-stats-loading"]')).toBeNull();
  });

  it("keeps the fun vote and daily check-in at the exact same position when stats arrive late", async () => {
    seedFinishedLocalDaily(DAY_TEST.id);
    mockAuthState = {
      ...mockAuthState,
      user: { uid: "uid-maya", displayName: "Maya" },
      isAuthenticated: true,
      getToken: jest.fn(async () => "tok-maya"),
    };

    let resolveStats!: (resp: Response) => void;
    const statsDeferred = new Promise<Response>((resolve) => {
      resolveStats = resolve;
    });

    const fetchMock = jest.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/api/guess/me/stats")) {
        return statsDeferred;
      }
      if (url.includes("/api/guess/me/games")) {
        return mockJsonResponse(200, {
          daily_played: true,
          daily_streak: 3,
          daily_game: null,
          rodeo_best_run: 0,
          showdown_played: 0,
        });
      }
      if (url.includes("/api/guess/board")) {
        return mockJsonResponse(200, {
          day: DAY_TEST.id,
          total_count: 1,
          page: 1,
          page_size: 25,
          entries: [
            {
              entry_id: 401,
              rank: 1,
              nickname: "Maya",
              points: 210,
              step_points: [50, 70, 90],
              is_signed_in: true,
            },
          ],
          pure_luck: null,
        });
      }
      return mockJsonResponse(200, {});
    });
    global.fetch = fetchMock as unknown as typeof fetch;

    await act(async () => {
      root.render(<ChanceGame pack={DAY_TEST} isToday={false} />);
    });
    await waitForCondition(() => host.querySelector('[data-testid="fun-vote"]') !== null);
    await waitForCondition(() => host.querySelector('[data-testid="daily-check-in"]') !== null);

    const resultsEl = host.querySelector('[data-testid="results"]') as HTMLElement;
    const childrenBefore = Array.from(resultsEl.children);
    const detailsIndexBefore = childrenBefore.findIndex((el) =>
      el.querySelector('[data-testid="fun-vote"]') || el.getAttribute("data-testid") === "fun-vote",
    );
    const checkInIndexBefore = childrenBefore.findIndex((el) =>
      el.querySelector('[data-testid="daily-check-in"]') ||
      el.getAttribute("data-testid") === "daily-check-in",
    );
    const siblingsBeforeCheckIn = childrenBefore
      .slice(0, checkInIndexBefore)
      .map((el) => el.getAttribute("data-testid") ?? el.tagName);

    // Beat 4: daily-check-in sits above folded details, which contains fun-vote.
    expect(checkInIndexBefore).toBeGreaterThan(-1);
    expect(detailsIndexBefore).toBeGreaterThan(checkInIndexBefore);
    expect(host.querySelector('[data-testid="signed-in-stats"]')).toBeNull();
    const loadingStatsEl = host.querySelector('[data-testid="signed-in-stats-loading"]') as HTMLElement;
    expect(loadingStatsEl).not.toBeNull();
    expect(loadingStatsEl.className).toContain("h-[292px]");

    await act(async () => {
      resolveStats(
        mockJsonResponse(200, {
          available: true,
          error: null,
          days_played: 3,
          current_streak: 3,
          best_streak: 3,
          best_score: 210,
          average_score: 190,
          accuracy_by_topic: {
            Sports: { hits: 9, cards: 10, earned_points: 180, max_points: 200, accuracy: 0.9 },
          },
          recent_plays: [{ day: "2025-11-15", score: 210, correct_count: 11 }],
        }),
      );
    });
    await waitForCondition(() => host.querySelector('[data-testid="signed-in-stats"]') !== null);

    const childrenAfter = Array.from(resultsEl.children);
    const funVoteEl = host.querySelector('[data-testid="fun-vote"]') as HTMLElement;
    const statsEl = host.querySelector('[data-testid="signed-in-stats"]') as HTMLElement;
    const yourCardsEl = host.querySelector('[data-testid="your-cards-panel"]') as HTMLElement;
    const comeBackEl = host.querySelector('[data-testid="come-back-ask-card"]') as HTMLElement;
    const detailsIndexAfter = childrenAfter.findIndex((el) =>
      el.querySelector('[data-testid="fun-vote"]') || el.getAttribute("data-testid") === "fun-vote",
    );
    const checkInIndexAfter = childrenAfter.findIndex((el) =>
      el.querySelector('[data-testid="daily-check-in"]') ||
      el.getAttribute("data-testid") === "daily-check-in",
    );
    const siblingsAfterCheckIn = childrenAfter
      .slice(0, checkInIndexAfter)
      .map((el) => el.getAttribute("data-testid") ?? el.tagName);

    expect(siblingsAfterCheckIn).toEqual(siblingsBeforeCheckIn);
    expect(checkInIndexAfter).toBe(checkInIndexBefore);
    expect(detailsIndexAfter).toBe(detailsIndexBefore);
    expect(statsEl.className).toContain("h-[292px]");
    expect(
      Boolean(yourCardsEl.compareDocumentPosition(statsEl) & Node.DOCUMENT_POSITION_FOLLOWING),
    ).toBe(true);
    expect(
      Boolean(statsEl.compareDocumentPosition(comeBackEl) & Node.DOCUMENT_POSITION_FOLLOWING),
    ).toBe(true);
    expect(
      Boolean(statsEl.compareDocumentPosition(funVoteEl) & Node.DOCUMENT_POSITION_FOLLOWING),
    ).toBe(true);
  });

  it("chooses first paint from remembered sign-in state and corrects wrong guesses once for subsequent loads", async () => {
    seedFinishedLocalDaily(DAY_TEST.id);
    window.localStorage.removeItem("bainluck_guess_last_auth_v1");

    const fetchMock = jest.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/api/guess/me/stats")) {
        return mockJsonResponse(200, {
          available: true,
          error: null,
          days_played: 3,
          current_streak: 3,
          best_streak: 3,
          best_score: 210,
          average_score: 190,
          accuracy_by_topic: {
            Sports: { hits: 9, cards: 10, earned_points: 180, max_points: 200, accuracy: 0.9 },
          },
          recent_plays: [{ day: "2025-11-15", score: 210, correct_count: 11 }],
        });
      }
      if (url.includes("/api/guess/board")) {
        return mockJsonResponse(200, {
          day: DAY_TEST.id,
          total_count: 1,
          page: 1,
          page_size: 25,
          entries: [],
          pure_luck: null,
        });
      }
      return mockJsonResponse(200, {});
    });
    global.fetch = fetchMock as unknown as typeof fetch;

    // 1. Signed out, nothing remembered, auth loading -> draws compact ask right away, no 280px hole or 20px streak row.
    mockAuthState = {
      ...mockAuthState,
      isLoading: true,
      isAuthenticated: false,
    };
    await act(async () => {
      root.render(<ChanceGame pack={DAY_TEST} isToday={false} />);
    });
    await waitForCondition(() => host.querySelector('[data-testid="fun-vote"]') !== null);
    const askLoading = host.querySelector('[data-testid="results-sign-in-ask"]') as HTMLElement;
    expect(askLoading).not.toBeNull();
    expect(askLoading.className).toContain("space-y-3");
    expect(askLoading.className).not.toContain("h-[292px]");
    expect(host.querySelector('[data-testid="account-streak-slot"]')).toBeNull();

    // Settling signed out keeps the exact compact ask & writes "out".
    mockAuthState = { ...mockAuthState, isLoading: false, isAuthenticated: false };
    await act(async () => {
      root.render(<ChanceGame pack={DAY_TEST} isToday={false} />);
    });
    const askSettled = host.querySelector('[data-testid="results-sign-in-ask"]') as HTMLElement;
    expect(askSettled.className).not.toContain("h-[292px]");
    expect(host.querySelector('[data-testid="account-streak-slot"]')).toBeNull();
    expect(window.localStorage.getItem("bainluck_guess_last_auth_v1")).toBe("out");

    // 2. Wrong guess (out -> settles signed in) updates once and writes "in" for the next load.
    mockAuthState = {
      ...mockAuthState,
      isLoading: false,
      isAuthenticated: true,
      user: { uid: "uid-maya", displayName: "Maya" },
      getToken: jest.fn(async () => "tok-maya"),
    };
    await act(async () => {
      root.render(<ChanceGame pack={DAY_TEST} isToday={false} />);
    });
    await waitForCondition(() => host.querySelector('[data-testid="signed-in-stats"]') !== null);
    expect(host.querySelector('[data-testid="signed-in-stats"]')?.className).toContain("h-[292px]");
    expect(host.querySelector('[data-testid="account-streak-slot"]')).not.toBeNull();
    expect(window.localStorage.getItem("bainluck_guess_last_auth_v1")).toBe("in");

    // 3. Second load while signed-in is remembered + auth delayed -> holds 280px + 20px streak row before auth resolves.
    await act(async () => {
      root.unmount();
    });
    root = createRoot(host);
    mockAuthState = { ...mockAuthState, isLoading: true, isAuthenticated: false, user: null };
    await act(async () => {
      root.render(<ChanceGame pack={DAY_TEST} isToday={false} />);
    });
    await waitForCondition(() => host.querySelector('[data-testid="signed-in-stats-loading"]') !== null);
    expect(host.querySelector('[data-testid="signed-in-stats-loading"]')?.className).toContain("h-[292px]");
    expect(host.querySelector('[data-testid="account-streak-slot"]')).not.toBeNull();

    // Settling signed in holds the same 280px + 20px slots.
    mockAuthState = {
      ...mockAuthState,
      isLoading: false,
      isAuthenticated: true,
      user: { uid: "uid-maya", displayName: "Maya" },
      getToken: jest.fn(async () => "tok-maya"),
    };
    await act(async () => {
      root.render(<ChanceGame pack={DAY_TEST} isToday={false} />);
    });
    await waitForCondition(() => host.querySelector('[data-testid="signed-in-stats"]') !== null);
    expect(host.querySelector('[data-testid="signed-in-stats"]')?.className).toContain("h-[292px]");
    expect(host.querySelector('[data-testid="account-streak-slot"]')).not.toBeNull();

    // 4. Wrong guess the other way (in -> settles signed out) flips back to "out", and next load holds compact ask with 0 hole.
    await act(async () => {
      root.unmount();
    });
    root = createRoot(host);
    mockAuthState = { ...mockAuthState, isLoading: false, isAuthenticated: false, user: null };
    await act(async () => {
      root.render(<ChanceGame pack={DAY_TEST} isToday={false} />);
    });
    await waitForCondition(() => host.querySelector('[data-testid="results-sign-in-ask"]') !== null);
    expect(window.localStorage.getItem("bainluck_guess_last_auth_v1")).toBe("out");
    expect(host.querySelector('[data-testid="account-streak-slot"]')).toBeNull();

    await act(async () => {
      root.unmount();
    });
    root = createRoot(host);
    mockAuthState = { ...mockAuthState, isLoading: true, isAuthenticated: false };
    await act(async () => {
      root.render(<ChanceGame pack={DAY_TEST} isToday={false} />);
    });
    await waitForCondition(() => host.querySelector('[data-testid="results-sign-in-ask"]') !== null);
    expect(host.querySelector('[data-testid="results-sign-in-ask"]')?.className).not.toContain("h-[292px]");
    expect(host.querySelector('[data-testid="account-streak-slot"]')).toBeNull();
  });

  it("keeps the sign-in ask with 'this game's' on legacy packs when signed out and skips stats", async () => {
    const legacyTiny: GamePack = {
      ...DAY_TEST,
      id: "legacy-s5-test",
      perRound: 1,
      steps: [DAY_TEST.steps[0]],
      cards: [DAY_TEST.cards[0]],
    };
    saveBetCheckAnswer("no");
    mockAuthState = {
      ...mockAuthState,
      isLoading: false,
      isAuthenticated: false,
    };
    const fetchMock = jest.fn(async () => mockJsonResponse(200, {}));
    global.fetch = fetchMock as unknown as typeof fetch;

    await act(async () => {
      root.render(<ChanceGame pack={legacyTiny} isLegacyPack={true} isToday={false} autoStartFromDoor />);
    });
    await waitForCondition(() => host.querySelector('[data-testid="lock-button"]') !== null);
    const tapZero = host.querySelector('[data-testid="tap-0"]') as HTMLButtonElement | null;
    if (tapZero) {
      await act(async () => {
        tapZero.click();
      });
    }
    await act(async () => {
      (host.querySelector('[data-testid="lock-button"]') as HTMLButtonElement).click();
    });
    const nextBtn = host.querySelector('[data-testid="next-button"]') as HTMLButtonElement | null;
    if (nextBtn) {
      await act(async () => {
        nextBtn.click();
      });
    }
    const roundBtn = host.querySelector('[data-testid="round-button"]') as HTMLButtonElement | null;
    if (roundBtn) {
      await act(async () => {
        roundBtn.click();
      });
    }
    await waitForCondition(() => host.querySelector('[data-testid="results"]') !== null);

    expect(host.querySelector('[data-testid="results-sign-in-profile-line"]')?.textContent).toBe(
      "Add this game's answers to your profile. Free.",
    );
    expect(host.querySelector('[data-testid="signed-in-stats-loading"]')).toBeNull();
  });

  it("renders nothing for legacy packs while auth loads or when signed in so no stats or empty slot shifts", async () => {
    const legacyTiny: GamePack = {
      ...DAY_TEST,
      id: "legacy-s5-auth",
      perRound: 1,
      steps: [DAY_TEST.steps[0]],
      cards: [DAY_TEST.cards[0]],
    };
    saveBetCheckAnswer("no");
    mockAuthState = {
      ...mockAuthState,
      isLoading: true,
      isAuthenticated: false,
    };
    global.fetch = jest.fn(async () => mockJsonResponse(200, {})) as unknown as typeof fetch;

    await act(async () => {
      root.render(<ChanceGame pack={legacyTiny} isLegacyPack={true} isToday={false} autoStartFromDoor />);
    });
    await waitForCondition(() => host.querySelector('[data-testid="lock-button"]') !== null);
    const tapZero = host.querySelector('[data-testid="tap-0"]') as HTMLButtonElement | null;
    if (tapZero) {
      await act(async () => {
        tapZero.click();
      });
    }
    await act(async () => {
      (host.querySelector('[data-testid="lock-button"]') as HTMLButtonElement).click();
    });
    const nextBtn = host.querySelector('[data-testid="next-button"]') as HTMLButtonElement | null;
    if (nextBtn) {
      await act(async () => {
        nextBtn.click();
      });
    }
    await waitForCondition(() => host.querySelector('[data-testid="results"]') !== null);
    expect(host.querySelector('[data-testid="signed-in-stats-loading"]')).toBeNull();
    expect(host.querySelector('[data-testid="results-sign-in-ask"]')).toBeNull();
  });
});
