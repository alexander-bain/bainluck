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
  user: { uid: "mara-uid", email: "mara@example.com", displayName: "Mara" } as {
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
  getToken: jest.fn(async () => "tok-mara-15493"),
};

jest.mock("@/components/AuthProvider", () => ({
  useOptionalAuthContext: () => mockAuthState,
}));

jest.mock("@/lib/firebase", () => ({
  BACKEND_AUTH_KEY: "bainluck_backendAuth",
  preloadFirebaseAuth: jest.fn(async () => {}),
  getIdTokenAfterAuthReady: jest.fn(async () =>
    mockAuthState.isAuthenticated ? "tok-mara-15493" : null,
  ),
}));

import ChanceGame from "@/app/guess/ChanceGame";
import { emptyEntry, fullGuess } from "@/lib/guess/engine";
import { GUESS_PACK } from "@/lib/guess/pack";
import { saveGame } from "@/lib/guess/storage";
import type { GamePack } from "@/lib/guess/types";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const DAY_TEST: GamePack = { ...GUESS_PACK, id: "2025-11-18", code: "p493" };

function mockJsonResponse(status: number, body: unknown): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
  } as unknown as Response;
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

async function waitForCondition(predicate: () => boolean, maxRounds = 35): Promise<void> {
  for (let i = 0; i < maxRounds; i += 1) {
    if (predicate()) return;
    await flushUi(1);
  }
}

describe("#15493 — signed-in Daily restored from account treats own board row as You everywhere", () => {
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
    window.history.replaceState(null, "", "/guess");
    window.scrollTo = jest.fn();
    mockAuthState = {
      ...mockAuthState,
      user: { uid: "mara-uid", email: "mara@example.com", displayName: "Mara" },
      isLoading: false,
      isAuthenticated: true,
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

  it("recovers own group entry when restored board_entry_id is null, marks public row You, hides Report/Hide, and never says See how you and <own name>", async () => {
    const maraGuesses = DAY_TEST.cards.map((c) => fullGuess(c));
    const friendGuesses = DAY_TEST.cards.map((c, idx) => (idx < 2 ? 0 : fullGuess(c)));
    const maraAnswers = DAY_TEST.cards.map((card, idx) => ({
      card_index: idx,
      card_id: card.id,
      card_kind: card.kind,
      market_id: null,
      outcome_id: null,
      topic: card.topic,
      categories_snapshot: [],
      guess_value: maraGuesses[idx],
      answer_value: 50,
      abs_error: 0,
      signed_bias: 0,
      is_correct: true,
      points: 10,
    }));

    globalThis.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/guess/me/games") || url.includes("/api/guess/my/games")) {
        return mockJsonResponse(200, {
          day: DAY_TEST.id,
          daily_streak: 2,
          daily_played: true,
          daily_game: {
            id: 501,
            game_kind: "daily",
            day_pt: DAY_TEST.id,
            client_game_id: `web-daily-${DAY_TEST.id}`,
            edition_code: DAY_TEST.code,
            board_entry_id: null,
            score: 180,
            correct_count: 15,
            cards_count: 15,
            avg_miss: 2.0,
            step_times: [8, 9, 10],
            meta_json: { source: "live", group_code: "grpmara493" },
            completed_at: `${DAY_TEST.id}T12:00:00Z`,
            answers: maraAnswers,
          },
          games: [],
        });
      }
      if (url.includes("/api/guess/groups/grpmara493")) {
        return mockJsonResponse(200, {
          day: DAY_TEST.id,
          edition_code: DAY_TEST.code,
          group_code: "grpmara493",
          entries: [
            {
              entry_id: 9401,
              nickname: "Mara",
              answers: maraGuesses,
              step_times: [8, 9, 10],
              points: 180,
              step_points: [50, 60, 70],
              total_time_seconds: 27,
            },
            {
              entry_id: 9402,
              nickname: "Devon",
              answers: friendGuesses,
              step_times: [9, 9, 9],
              points: 150,
              step_points: [40, 50, 60],
              total_time_seconds: 27,
            },
          ],
        });
      }
      if (url.includes("/api/guess/board")) {
        const u = new URL(url, "http://localhost");
        const entryParam = u.searchParams.get("entry_id");
        const meRow =
          entryParam === "9401"
            ? {
                entry_id: 9401,
                rank: 1,
                nickname: "Quiet Harbor",
                points: 180,
                step_points: [50, 60, 70],
                step_labels: ["5 of 5", "4 of 5", "70"],
                total_time_seconds: 27,
              }
            : null;
        return mockJsonResponse(200, {
          day: DAY_TEST.id,
          edition_code: DAY_TEST.code,
          steps: DAY_TEST.steps.map((s) => ({ name: s.name })),
          total_count: 3,
          page: 1,
          page_size: 20,
          total_pages: 1,
          entries: [
            {
              entry_id: 9401,
              rank: 1,
              nickname: "Quiet Harbor",
              points: 180,
              step_points: [50, 60, 70],
              step_labels: ["5 of 5", "4 of 5", "70"],
              total_time_seconds: 27,
            },
            {
              entry_id: 9402,
              rank: 2,
              nickname: "Bright Otter",
              points: 150,
              step_points: [40, 50, 60],
              step_labels: ["4 of 5", "3 of 5", "60"],
              total_time_seconds: 27,
            },
            {
              entry_id: 9403,
              rank: 3,
              nickname: "Meadow Wren",
              points: 120,
              step_points: [30, 40, 50],
              step_labels: ["3 of 5", "2 of 5", "50"],
              total_time_seconds: 31,
            },
          ],
          me: meRow,
        });
      }
      return mockJsonResponse(200, {});
    }) as typeof fetch;

    await act(async () => {
      root?.render(<ChanceGame pack={DAY_TEST} isToday={true} />);
    });

    await waitForCondition(
      () =>
        host.querySelector('[data-testid="public-board-row-me"]') !== null &&
        host.querySelector('[data-testid="step-table"]') !== null,
    );

    const stepText = host.querySelector('[data-testid="step-table"]')?.textContent ?? "";
    expect(stepText).toContain("You");
    expect(stepText).toContain("Devon");
    expect(stepText).not.toContain("Mara");

    const ctxLine = host.querySelector('[data-testid="results-board-context"]')?.textContent ?? "";
    expect(ctxLine).not.toContain("See how you and Mara");

    expect(host.querySelector('[data-testid="public-board-row-me"]')?.textContent).toContain("Quiet Harbor");
    expect(host.querySelector('[data-testid="public-board-you-badge"]')?.textContent).toBe("You");
    expect(host.querySelector('[data-testid="public-board-row-me"] button')).toBeNull();
    expect(host.querySelector('[data-testid="group-row-menu-9401"]')).toBeNull();
    expect(host.querySelector('[data-testid="group-report-9401"]')).toBeNull();
    await act(async () => {
      host.querySelector<HTMLButtonElement>('[data-testid="group-row-menu-9402"]')?.click();
    });
    expect(host.querySelector('[data-testid="group-report-9402"]')).not.toBeNull();
  }, 15_000);

  it("handles a solo restored entry on another group under a different entry_id and ignores ?n=<own name> invite fallback and hides Hide/Report", async () => {
    const maraGuesses = DAY_TEST.cards.map((c) => fullGuess(c));
    const maraAnswers = DAY_TEST.cards.map((card, idx) => ({
      card_index: idx,
      card_id: card.id,
      card_kind: card.kind,
      market_id: null,
      outcome_id: null,
      topic: card.topic,
      categories_snapshot: [],
      guess_value: maraGuesses[idx],
      answer_value: 50,
      abs_error: 0,
      signed_bias: 0,
      is_correct: true,
      points: 10,
    }));

    window.localStorage.setItem("bainluck_previouslySignedIn", "true");
    saveGame({
      packId: DAY_TEST.id,
      groupCode: "grpother2",
      joinedGroups: ["grpother2"],
      groupEntries: {
        grpother2: {
          entryId: 9505,
          entryKey: "key-9505",
          nickname: null,
          ownerUid: "mara-uid",
        },
      },
      phase: "results",
      index: DAY_TEST.cards.length - 1,
      turn: 0,
      here: [{ ...emptyEntry(DAY_TEST, "You", "here"), guesses: maraGuesses, times: [8, 9, 10], entryId: 9505 }],
      link: [],
    });
    window.history.replaceState(null, "", "/guess?group=grpother2&n=Mara");

    globalThis.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/guess/admin/hidden")) {
        return mockJsonResponse(200, { authorized: true, entries: [] });
      }
      if (url.includes("/api/guess/me/games") || url.includes("/api/guess/my/games")) {
        return mockJsonResponse(200, {
          day: DAY_TEST.id,
          daily_streak: 1,
          daily_played: true,
          daily_game: {
            id: 502,
            game_kind: "daily",
            day_pt: DAY_TEST.id,
            client_game_id: `web-daily-${DAY_TEST.id}`,
            edition_code: DAY_TEST.code,
            board_entry_id: 9401,
            score: 180,
            correct_count: 15,
            cards_count: 15,
            avg_miss: 2.0,
            step_times: [8, 9, 10],
            meta_json: { source: "live", group_code: "grpmara493" },
            completed_at: `${DAY_TEST.id}T12:00:00Z`,
            answers: maraAnswers,
          },
          games: [],
        });
      }
      if (url.includes("/api/guess/groups/grpother2")) {
        return mockJsonResponse(200, {
          day: DAY_TEST.id,
          edition_code: DAY_TEST.code,
          group_code: "grpother2",
          entries: [
            {
              entry_id: 9505,
              nickname: "Mara",
              answers: maraGuesses,
              step_times: [8, 9, 10],
              points: 180,
              step_points: [50, 60, 70],
              total_time_seconds: 27,
            },
            {
              entry_id: 9506,
              nickname: "Sam",
              answers: maraGuesses.map((v, i) => (i < 2 ? 0 : v)),
              step_times: [9, 9, 9],
              points: 140,
              step_points: [40, 50, 50],
              total_time_seconds: 27,
            },
          ],
        });
      }
      if (url.includes("/api/guess/board")) {
        return mockJsonResponse(200, {
          day: DAY_TEST.id,
          edition_code: DAY_TEST.code,
          steps: DAY_TEST.steps.map((s) => ({ name: s.name })),
          total_count: 3,
          page: 1,
          page_size: 20,
          total_pages: 1,
          entries: [
            {
              entry_id: 9401,
              rank: 1,
              nickname: "Quiet Harbor",
              points: 180,
              step_points: [50, 60, 70],
              step_labels: ["5 of 5", "4 of 5", "70"],
              total_time_seconds: 27,
            },
            {
              entry_id: 9402,
              rank: 2,
              nickname: "Bright Otter",
              points: 150,
              step_points: [40, 50, 60],
              step_labels: ["4 of 5", "3 of 5", "60"],
              total_time_seconds: 27,
            },
            {
              entry_id: 9403,
              rank: 3,
              nickname: "Meadow Wren",
              points: 120,
              step_points: [30, 40, 50],
              step_labels: ["3 of 5", "2 of 5", "50"],
              total_time_seconds: 31,
            },
          ],
          me: {
            entry_id: 9401,
            rank: 1,
            nickname: "Quiet Harbor",
            points: 180,
            step_points: [50, 60, 70],
            step_labels: ["5 of 5", "4 of 5", "70"],
            total_time_seconds: 27,
          },
        });
      }
      return mockJsonResponse(200, {});
    }) as typeof fetch;

    await act(async () => {
      root?.render(<ChanceGame pack={DAY_TEST} isToday={true} initialGroupCode="grpother2" />);
    });

    await waitForCondition(
      () =>
        host.querySelector('[data-testid="public-board-row-me"]') !== null &&
        host.querySelector('[data-testid="public-row-menu-9402"]') !== null &&
        host.querySelector('[data-testid="group-row-menu-9506"]') !== null,
    );

    const stepText = host.querySelector('[data-testid="step-table"]')?.textContent ?? "";
    expect(stepText).toContain("You");
    expect(stepText).toContain("Sam");
    expect(stepText).not.toContain("Mara");
    expect(host.querySelector('[data-testid="results-board-context"]')?.textContent).toBe("See how you and Sam did.");
    expect(host.querySelector('[data-testid="results-board-context"]')?.textContent).not.toContain("Mara");
    expect(host.querySelector('[data-testid="public-board-you-badge"]')?.textContent).toBe("You");
    expect(host.querySelector('[data-testid="public-board-row-me"] button')).toBeNull();
    expect(host.querySelector('[data-testid="group-row-menu-9505"]')).toBeNull();
    expect(host.querySelector('[data-testid="public-row-menu-9401"]')).toBeNull();
    expect(host.querySelector('[data-testid="group-report-9505"]')).toBeNull();
    expect(host.querySelector('[data-testid="group-hide-9505"]')).toBeNull();
    expect(host.querySelector('[data-testid="public-hide-9401"]')).toBeNull();
    await act(async () => {
      host.querySelector<HTMLButtonElement>('[data-testid="group-row-menu-9506"]')?.click();
      host.querySelector<HTMLButtonElement>('[data-testid="public-row-menu-9402"]')?.click();
    });
    expect(host.querySelector('[data-testid="group-report-9506"]')).not.toBeNull();
    expect(host.querySelector('[data-testid="group-hide-9506"]')).not.toBeNull();
    expect(host.querySelector('[data-testid="public-hide-9402"]')).not.toBeNull();
  }, 15_000);

  it("does not absorb another group player with identical guesses when restored board_entry_id matches a row, and prefers readyBoard.me.entry_id for the You badge", async () => {
    const maraGuesses = DAY_TEST.cards.map((c) => fullGuess(c));
    const maraAnswers = DAY_TEST.cards.map((card, idx) => ({
      card_index: idx,
      card_id: card.id,
      card_kind: card.kind,
      market_id: null,
      outcome_id: null,
      topic: card.topic,
      categories_snapshot: [],
      guess_value: maraGuesses[idx],
      answer_value: 50,
      abs_error: 0,
      signed_bias: 0,
      is_correct: true,
      points: 20,
      answered_at: "2025-11-18T18:30:00Z",
    }));

    window.localStorage.setItem("bainluck_previouslySignedIn", "true");
    window.history.replaceState(null, "", "/guess?group=grpcol1&n=Mara");

    globalThis.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input instanceof URL ? input.toString() : input.url;
      if (url.includes("/api/guess/admin/hidden")) {
        return mockJsonResponse(200, { authorized: true, entries: [] });
      }
      if (url.includes("/api/guess/me/games")) {
        return mockJsonResponse(200, {
          day_pt: DAY_TEST.id,
          daily_played: true,
          daily_streak: 2,
          daily_days_played: 2,
          games: [],
          daily_game: {
            id: 21,
            game_kind: "daily",
            day_pt: DAY_TEST.id,
            client_game_id: "cg-15493-col",
            edition_code: DAY_TEST.code,
            board_entry_id: 9511,
            score: 180,
            correct_count: 9,
            cards_count: DAY_TEST.cards.length,
            avg_miss: 4,
            step_times: [10, 10, 10],
            meta_json: { group_code: "grpcol1" },
            completed_at: "2025-11-18T18:31:00Z",
            answers: maraAnswers,
          },
        });
      }
      if (url.includes("/api/guess/groups/grpcol1")) {
        return mockJsonResponse(200, {
          group_code: "grpcol1",
          day: DAY_TEST.id,
          edition_code: DAY_TEST.code,
          entries: [
            {
              entry_id: 9511,
              nickname: "Mara",
              answers: maraGuesses,
              step_times: [10, 10, 10],
              points: 180,
              step_points: [60, 60, 60],
              total_time_seconds: 30,
            },
            {
              entry_id: 9512,
              nickname: "Devon",
              answers: maraGuesses,
              step_times: [11, 11, 11],
              points: 180,
              step_points: [60, 60, 60],
              total_time_seconds: 33,
            },
          ],
        });
      }
      if (url.includes("/api/guess/board")) {
        return mockJsonResponse(200, {
          day: DAY_TEST.id,
          edition_code: DAY_TEST.code,
          steps: DAY_TEST.steps.map((s) => ({ name: s.name })),
          total_count: 2,
          page: 1,
          page_size: 20,
          total_pages: 1,
          entries: [
            {
              entry_id: 9500,
              rank: 1,
              nickname: "Quiet Harbor",
              points: 180,
              step_points: [60, 60, 60],
              step_labels: ["4 of 5", "4 of 5", "60"],
              total_time_seconds: 30,
            },
            {
              entry_id: 9512,
              rank: 2,
              nickname: "Silver Pine",
              points: 180,
              step_points: [60, 60, 60],
              step_labels: ["4 of 5", "4 of 5", "60"],
              total_time_seconds: 33,
            },
          ],
          me: {
            entry_id: 9500,
            rank: 1,
            nickname: "Quiet Harbor",
            points: 180,
            step_points: [60, 60, 60],
            step_labels: ["4 of 5", "4 of 5", "60"],
            total_time_seconds: 30,
          },
        });
      }
      return mockJsonResponse(200, {});
    }) as typeof fetch;

    await act(async () => {
      root?.render(<ChanceGame pack={DAY_TEST} isToday={true} initialGroupCode="grpcol1" />);
    });

    await waitForCondition(
      () =>
        host.querySelector('[data-testid="public-board-you-badge"]') !== null &&
        host.querySelector('[data-testid="group-row-menu-9512"]') !== null &&
        host.querySelector('[data-testid="public-row-menu-9512"]') !== null,
    );

    const stepText = host.querySelector('[data-testid="step-table"]')?.textContent ?? "";
    expect(stepText).toContain("You");
    expect(stepText).toContain("Devon");
    expect(stepText).not.toContain("Mara");
    expect(host.querySelector('[data-testid="group-row-menu-9511"]')).toBeNull();
    expect(host.querySelector('[data-testid="public-row-menu-9500"]')).toBeNull();
    expect(host.querySelector('[data-testid="group-report-9511"]')).toBeNull();
    expect(host.querySelector('[data-testid="public-hide-9500"]')).toBeNull();
    expect(host.querySelector('[data-testid="results-board-context"]')?.textContent).toBe(
      "See how you and Devon did.",
    );
    expect(host.querySelector('[data-testid="public-board-you-badge"]')?.textContent).toBe("You");
    expect(host.querySelector('[data-testid="public-board-here-badge"]')).toBeNull();
    await act(async () => {
      host.querySelector<HTMLButtonElement>('[data-testid="group-row-menu-9512"]')?.click();
      host.querySelector<HTMLButtonElement>('[data-testid="public-row-menu-9512"]')?.click();
    });
    expect(host.querySelector('[data-testid="group-report-9512"]')).not.toBeNull();
    expect(host.querySelector('[data-testid="group-hide-9512"]')).not.toBeNull();
    expect(host.querySelector('[data-testid="public-hide-9512"]')).not.toBeNull();
  }, 15_000);

  it("never shows See how you and <own name> while group is loading or when restored with no group", async () => {
    const maraGuesses = DAY_TEST.cards.map((c) => fullGuess(c));
    const maraAnswers = DAY_TEST.cards.map((card, idx) => ({
      card_index: idx,
      card_id: card.id,
      card_kind: card.kind,
      market_id: null,
      outcome_id: null,
      topic: card.topic,
      categories_snapshot: [],
      guess_value: maraGuesses[idx],
      answer_value: 50,
      abs_error: 0,
      signed_bias: 0,
      is_correct: true,
      points: 20,
      answered_at: "2025-11-18T18:30:00Z",
    }));

    window.history.replaceState(null, "", "/guess?group=grpload1&n=Mara");
    let resolveGroup: ((resp: Response) => void) | null = null;

    globalThis.fetch = jest.fn((input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input instanceof URL ? input.toString() : input.url;
      if (url.includes("/api/guess/me/games")) {
        return Promise.resolve(
          mockJsonResponse(200, {
            day_pt: DAY_TEST.id,
            daily_played: true,
            daily_streak: 1,
            daily_days_played: 1,
            games: [],
            daily_game: {
              id: 22,
              game_kind: "daily",
              day_pt: DAY_TEST.id,
              client_game_id: "cg-15493-load",
              edition_code: DAY_TEST.code,
              board_entry_id: null,
              score: 180,
              correct_count: 9,
              cards_count: DAY_TEST.cards.length,
              avg_miss: 4,
              step_times: [10, 10, 10],
              meta_json: {},
              completed_at: "2025-11-18T18:31:00Z",
              answers: maraAnswers,
            },
          }),
        );
      }
      if (url.includes("/api/guess/groups/grpload1")) {
        return new Promise<Response>((resolve) => {
          resolveGroup = resolve;
        });
      }
      return Promise.resolve(mockJsonResponse(200, {}));
    }) as typeof fetch;

    await act(async () => {
      root?.render(<ChanceGame pack={DAY_TEST} isToday={true} initialGroupCode="grpload1" />);
    });

    await waitForCondition(() => host.querySelector('[data-testid="results"]') !== null && resolveGroup !== null);
    // While the group board is still loading, ?n=Mara must not flash a self-invite heading.
    expect(host.querySelector('[data-testid="results-board-context"]')?.textContent ?? "").not.toContain(
      "See how you and Mara",
    );

    await act(async () => {
      resolveGroup?.(
        mockJsonResponse(200, {
          group_code: "grpload1",
          day: DAY_TEST.id,
          edition_code: DAY_TEST.code,
          entries: [],
        }),
      );
    });
    await flushUi(8);
    // Even after a loaded group with no matching friend row, ?n=Mara must not produce a self-invite.
    expect(host.querySelector('[data-testid="results-board-context"]')?.textContent ?? "").not.toContain(
      "See how you and Mara",
    );

    // Case c: restored solo daily with no group at all (?n=Mara) must also suppress self-invite.
    window.history.replaceState(null, "", "/guess?n=Mara");
    await act(async () => {
      root?.render(<ChanceGame key="no-group-self-invite" pack={DAY_TEST} isToday={true} initialGroupCode={null} />);
    });
    await waitForCondition(() => host.querySelector('[data-testid="results"]') !== null);
    await flushUi(6);
    expect(host.querySelector('[data-testid="results-board-context"]')?.textContent ?? "").not.toContain(
      "See how you and Mara",
    );
  }, 15_000);

  it("never falls back to the URL ?n= sender for an account-restored game even when the group request fails", async () => {
    const maraGuesses = DAY_TEST.cards.map((c) => fullGuess(c));
    const maraAnswers = DAY_TEST.cards.map((card, idx) => ({
      card_index: idx,
      card_id: card.id,
      card_kind: card.kind,
      market_id: null,
      outcome_id: null,
      topic: card.topic,
      categories_snapshot: [],
      guess_value: maraGuesses[idx],
      answer_value: 50,
      abs_error: 0,
      signed_bias: 0,
      is_correct: true,
      points: 20,
      answered_at: "2025-11-18T18:30:00Z",
    }));

    window.history.replaceState(null, "", "/guess?group=grpfail1&n=BrightCedar");

    globalThis.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input instanceof URL ? input.toString() : input.url;
      if (url.includes("/api/guess/me/games")) {
        return mockJsonResponse(200, {
          day_pt: DAY_TEST.id,
          daily_played: true,
          daily_streak: 1,
          daily_days_played: 1,
          games: [],
          daily_game: {
            id: 23,
            game_kind: "daily",
            day_pt: DAY_TEST.id,
            client_game_id: "cg-15493-fail",
            edition_code: DAY_TEST.code,
            board_entry_id: 9521,
            score: 180,
            correct_count: 9,
            cards_count: DAY_TEST.cards.length,
            avg_miss: 4,
            step_times: [10, 10, 10],
            meta_json: { group_code: "grpfail1" },
            completed_at: "2025-11-18T18:31:00Z",
            answers: maraAnswers,
          },
        });
      }
      if (url.includes("/api/guess/groups/grpfail1")) {
        return mockJsonResponse(500, { detail: "group unavailable" });
      }
      if (url.includes("/api/guess/board")) {
        return mockJsonResponse(200, {
          day: DAY_TEST.id,
          edition_code: DAY_TEST.code,
          steps: DAY_TEST.steps.map((s) => ({ name: s.name })),
          total_count: 1,
          page: 1,
          page_size: 20,
          total_pages: 1,
          entries: [
            {
              entry_id: 9521,
              rank: 1,
              nickname: "Quiet Harbor",
              points: 180,
              step_points: [60, 60, 60],
              step_labels: ["4 of 5", "4 of 5", "60"],
              total_time_seconds: 30,
            },
          ],
          me: {
            entry_id: 9521,
            rank: 1,
            nickname: "Quiet Harbor",
            points: 180,
            step_points: [60, 60, 60],
            step_labels: ["4 of 5", "4 of 5", "60"],
            total_time_seconds: 30,
          },
        });
      }
      return mockJsonResponse(200, {});
    }) as typeof fetch;

    await act(async () => {
      root?.render(<ChanceGame pack={DAY_TEST} isToday={true} initialGroupCode="grpfail1" />);
    });

    await waitForCondition(
      () =>
        host.querySelector('[data-testid="public-board-you-badge"]') !== null &&
        host.querySelector('[data-testid="results-board-context"]') !== null,
    );

    const ctx = host.querySelector('[data-testid="results-board-context"]')?.textContent ?? "";
    expect(ctx).not.toContain("See how you and BrightCedar");
    expect(ctx).toBe("Your score is on today's board.");
  }, 15_000);
});
