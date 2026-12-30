/** @jest-environment jsdom */
/**
 * #16138 (Checker 7937246346 + 7938438755):
 * - Reject unverified anonymous duplicate 200 peer receipts (different nickname, no entry_key)
 *   before storing locally, marking peer rows as self, or forwarding peer entry_id on account saves.
 * - Preserve valid own receipts on legitimate same-name / already-owned retries.
 * - Clear stale publicBoard when switching accounts/owners/entries so a 503 after switch never
 *   renders the previous account's "You" badge, finish line, or percentile.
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

import ChanceGame from "@/app/guess/ChanceGame";
import { emptyEntry, fullGuess, stepScore, totalPoints } from "@/lib/guess/engine";
import { GUESS_PACK } from "@/lib/guess/pack";
import {
  buildDailySubmissionFingerprint,
  loadGame,
  loadSavedDailySubmission,
  saveBetCheckAnswer,
  saveGame,
} from "@/lib/guess/storage";
import { buildDailySyncPayload } from "@/lib/guess/sync";
import type { GamePack } from "@/lib/guess/types";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const PACK_DAY: GamePack = { ...GUESS_PACK, id: "2020-05-12", code: "t16138" };

function mockJsonResponse(status: number, body: unknown): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
  } as unknown as Response;
}

async function flushUi(rounds = 8): Promise<void> {
  for (let i = 0; i < rounds; i += 1) {
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
  }
}

function makeCompletedEntry(pack: GamePack, name: string) {
  const base = emptyEntry(pack, name, "here");
  return {
    ...base,
    guesses: pack.cards.map((card) => fullGuess(card)),
    times: pack.steps.map(() => 5),
  };
}

function makeBoardRow(pack: GamePack, entryId: number, nickname: string, entry = makeCompletedEntry(pack, nickname)) {
  const answers = entry.guesses.map((g) => (typeof g === "number" ? g : 0));
  return {
    entry_id: entryId,
    nickname,
    answers,
    step_times: pack.steps.map(() => 5),
    step_points: pack.steps.map((_, s) => stepScore(pack, entry, s).points),
    points: totalPoints(pack, entry),
    total_time: pack.steps.length * 5,
    rank: 1,
    created_at: "2020-05-12T18:00:00Z",
  };
}

describe("#16138 — duplicate peer receipt rejection and stale publicBoard clear", () => {
  let host: HTMLDivElement;
  let root: Root;
  let origFetch: typeof global.fetch;

  beforeEach(() => {
    jest.useFakeTimers();
    jest.setSystemTime(new Date("2020-05-12T19:00:00Z"));
    localStorage.clear();
    sessionStorage.clear();
    saveBetCheckAnswer("no");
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
    origFetch = global.fetch;
    host = document.createElement("div");
    document.body.appendChild(host);
    root = createRoot(host);
  });

  afterEach(async () => {
    await act(async () => {
      root.unmount();
    });
    host.remove();
    global.fetch = origFetch;
    window.history.replaceState({}, "", "/guess");
    jest.useRealTimers();
  });

  it("rejects anonymous duplicate 200 peer receipt (different auto-name, no entry_key) before local store and account save", async () => {
    const primary = makeCompletedEntry(PACK_DAY, "You");
    const peerRow = makeBoardRow(PACK_DAY, 777, "Player 1111", primary);
    localStorage.setItem("bainluck_guess_device_player_v1", "Player 2222");
    saveGame({
      packId: PACK_DAY.id,
      groupCode: "grp-dup",
      phase: "results",
      index: PACK_DAY.cards.length - 1,
      turn: 0,
      link: [],
      here: [primary],
      joinedGroups: [],
      groupEntries: {},
    });

    mockAuthState = {
      ...mockAuthState,
      user: { uid: "acc-a", email: "a@example.com", displayName: "Maya" },
      isAuthenticated: true,
      getToken: jest.fn(async () => "tok-a"),
    };

    const accountWrites: Array<Record<string, unknown>> = [];
    const groupPosts: Array<Record<string, unknown>> = [];
    global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = (init?.method ?? "GET").toUpperCase();
      if (url.includes("/api/guess/me/games/carry-in") || (url.includes("/api/guess/me/games") && method === "POST")) {
        accountWrites.push(JSON.parse(String(init?.body ?? "{}")));
        return mockJsonResponse(200, { saved: true, ok: true });
      }
      if (url.includes("/api/guess/me/games") && method === "GET") {
        return mockJsonResponse(200, { games: [] });
      }
      if (url.includes("/api/guess/me/stats")) {
        return mockJsonResponse(200, { total_games: 0, streak: 0, best_score: 0, topics: [] });
      }
      if (url.includes("/api/guess/groups/grp-dup/entries") && method === "POST") {
        groupPosts.push(JSON.parse(String(init?.body ?? "{}")));
        // Duplicate 200 returning peer row (Player 1111, entry_id 777) with NO entry_key.
        return mockJsonResponse(200, {
          day: PACK_DAY.id,
          edition_code: PACK_DAY.code,
          group_code: "grp-dup",
          entry_id: 777,
          entries: [peerRow],
        });
      }
      if (url.includes("/api/guess/groups/grp-dup")) {
        return mockJsonResponse(200, {
          day: PACK_DAY.id,
          edition_code: PACK_DAY.code,
          group_code: "grp-dup",
          entries: [peerRow],
        });
      }
      if (url.includes("/api/guess/board?")) {
        return mockJsonResponse(200, {
          day: PACK_DAY.id,
          total_count: 1,
          entries: [peerRow],
          me: null,
        });
      }
      return mockJsonResponse(200, {});
    }) as typeof global.fetch;

    await act(async () => {
      root.render(<ChanceGame pack={PACK_DAY} isToday />);
    });
    await flushUi(12);

    expect(groupPosts.length).toBeGreaterThanOrEqual(1);
    const savedLocal = loadGame(PACK_DAY);
    expect(savedLocal).not.toBeNull();
    expect(savedLocal?.boardEntryId ?? null).not.toBe(777);
    expect(savedLocal?.groupEntries?.["grp-dup"]).toBeUndefined();
    const fp = buildDailySubmissionFingerprint(
      primary.guesses.map((g) => (typeof g === "number" ? g : 0)),
      primary.times.map((t) => Math.round(t)),
    );
    const dailySub = loadSavedDailySubmission(PACK_DAY.id, fp, "acc-a");
    expect(dailySub?.entryId ?? null).not.toBe(777);

    // No account write may carry peer entry_id 777.
    for (const w of accountWrites) {
      expect(JSON.stringify(w)).not.toContain('"board_entry_id":777');
      expect(JSON.stringify(w)).not.toContain('"entry_id":777');
    }
    expect(host.textContent).toContain("Could not confirm a separate board row");
  });

  it("preserves own first-group receipt when a second group returns an anonymous duplicate 200 peer row", async () => {
    const primary = makeCompletedEntry(PACK_DAY, "You");
    const ownRow = makeBoardRow(PACK_DAY, 101, "Player 2222", primary);
    const peerRow = makeBoardRow(PACK_DAY, 777, "Player 1111", primary);
    localStorage.setItem("bainluck_guess_device_player_v1", "Player 2222");
    window.history.replaceState({}, "", "/guess?group=grp-two");
    saveGame({
      packId: PACK_DAY.id,
      groupCode: "grp-one",
      phase: "results",
      index: PACK_DAY.cards.length - 1,
      turn: 0,
      link: [],
      here: [{ ...primary, entryId: 101 }],
      boardEntryId: 101,
      boardEntryKey: "key-own-101",
      boardNickname: "Player 2222",
      joinedGroups: ["grp-one"],
      groupEntries: {
        "grp-one": {
          entryId: 101,
          entryKey: "key-own-101",
          nickname: "Player 2222",
          answers: primary.guesses.map((g) => (typeof g === "number" ? g : 0)),
          playerEntryIds: { you: 101 },
        },
      },
    });

    const grpTwoPosts: Array<Record<string, unknown>> = [];
    global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = (init?.method ?? "GET").toUpperCase();
      if (url.includes("/api/guess/groups/grp-two/entries") && method === "POST") {
        grpTwoPosts.push(JSON.parse(String(init?.body ?? "{}")));
        return mockJsonResponse(200, {
          day: PACK_DAY.id,
          edition_code: PACK_DAY.code,
          group_code: "grp-two",
          entry_id: 777,
          entries: [peerRow],
        });
      }
      if (url.includes("/api/guess/groups/grp-two")) {
        return mockJsonResponse(200, {
          day: PACK_DAY.id,
          edition_code: PACK_DAY.code,
          group_code: "grp-two",
          entries: [peerRow],
        });
      }
      if (url.includes("/api/guess/groups/grp-one")) {
        return mockJsonResponse(200, {
          day: PACK_DAY.id,
          edition_code: PACK_DAY.code,
          group_code: "grp-one",
          entries: [ownRow],
        });
      }
      if (url.includes("/api/guess/board?")) {
        return mockJsonResponse(200, {
          day: PACK_DAY.id,
          total_count: 1,
          entries: [ownRow],
          me: ownRow,
        });
      }
      return mockJsonResponse(200, {});
    }) as typeof global.fetch;

    await act(async () => {
      root.render(<ChanceGame pack={PACK_DAY} initialGroupCode="grp-two" isToday />);
    });
    await flushUi(10);

    const addBtn = host.querySelector('[data-testid="add-my-game-btn"]') as HTMLButtonElement | null;
    expect(addBtn).not.toBeNull();
    await act(async () => {
      addBtn!.click();
    });
    await flushUi(10);

    expect(grpTwoPosts).toHaveLength(1);
    const stored = loadGame(PACK_DAY);
    expect(stored).not.toBeNull();
    expect(stored?.groupEntries?.["grp-one"]?.entryId).toBe(101);
    expect(stored?.groupEntries?.["grp-two"]).toBeUndefined();
    expect(host.querySelector('[data-testid="add-my-game-btn"]')).not.toBeNull();
  });

  it("preserves own receipt on a legitimate same-name 200 retry", async () => {
    const primary = makeCompletedEntry(PACK_DAY, "You");
    const ownRow = makeBoardRow(PACK_DAY, 202, "Player 2222", primary);
    localStorage.setItem("bainluck_guess_device_player_v1", "Player 2222");
    saveGame({
      packId: PACK_DAY.id,
      groupCode: "grp-retry",
      phase: "results",
      index: PACK_DAY.cards.length - 1,
      turn: 0,
      link: [],
      here: [primary],
      joinedGroups: [],
      groupEntries: {},
    });

    global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = (init?.method ?? "GET").toUpperCase();
      if (url.includes("/api/guess/groups/grp-retry/entries") && method === "POST") {
        // Legitimate retry matching our own candidate nickname "Player 2222".
        return mockJsonResponse(200, {
          day: PACK_DAY.id,
          edition_code: PACK_DAY.code,
          group_code: "grp-retry",
          entry_id: 202,
          entries: [ownRow],
        });
      }
      if (url.includes("/api/guess/groups/grp-retry")) {
        return mockJsonResponse(200, {
          day: PACK_DAY.id,
          edition_code: PACK_DAY.code,
          group_code: "grp-retry",
          entries: [ownRow],
        });
      }
      if (url.includes("/api/guess/board?")) {
        return mockJsonResponse(200, {
          day: PACK_DAY.id,
          total_count: 1,
          entries: [ownRow],
          me: ownRow,
        });
      }
      return mockJsonResponse(200, {});
    }) as typeof global.fetch;

    await act(async () => {
      root.render(<ChanceGame pack={PACK_DAY} isToday />);
    });
    await flushUi(12);

    const stored = loadGame(PACK_DAY);
    expect(stored).not.toBeNull();
    expect(stored?.groupEntries?.["grp-retry"]?.entryId).toBe(202);
    expect(stored?.boardEntryId).toBe(202);
    expect(host.textContent).not.toContain("Could not confirm a separate board row");
  });

  it("clears stale publicBoard on account switch so a 503 never shows Account A's rank or percentile", async () => {
    const entryA = makeCompletedEntry(PACK_DAY, "You");
    const entryB = makeCompletedEntry(PACK_DAY, "You");
    const rowA = { ...makeBoardRow(PACK_DAY, 501, "Maya", entryA), rank: 1, points: totalPoints(PACK_DAY, entryA) };
    const rowB = { ...makeBoardRow(PACK_DAY, 602, "Devon", entryB), rank: 2, points: Math.max(0, totalPoints(PACK_DAY, entryB) - 10) };

    const syncA = buildDailySyncPayload(PACK_DAY, entryA, {
      editionCode: PACK_DAY.code,
      source: "live",
    });
    const syncB = buildDailySyncPayload(PACK_DAY, entryB, {
      editionCode: PACK_DAY.code,
      source: "live",
    });

    let activeBoardMode: "a" | "b-503" | "b-200" = "a";
    mockAuthState = {
      ...mockAuthState,
      user: { uid: "acc-a", email: "a@example.com", displayName: "Maya" },
      isAuthenticated: true,
      getToken: jest.fn(async () => "tok-a"),
    };

    global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = (init?.method ?? "GET").toUpperCase();
      if (url.includes("/api/guess/me/games") && method === "GET") {
        const authHdr = String((init?.headers as Record<string, string> | undefined)?.Authorization ?? "");
        if (authHdr.includes("tok-a")) {
          return mockJsonResponse(200, {
            day_pt: PACK_DAY.id,
            daily_played: true,
            daily_game: {
              ...syncA,
              id: 1,
              board_entry_id: 501,
              meta_json: { ...syncA.meta_json, board_group_code: "grp-a", board_nickname: "Maya" },
            },
          });
        }
        return mockJsonResponse(200, {
          day_pt: PACK_DAY.id,
          daily_played: true,
          daily_game: {
            ...syncB,
            id: 2,
            board_entry_id: 602,
            meta_json: { ...syncB.meta_json, board_group_code: "grp-b", board_nickname: "Devon" },
          },
        });
      }
      if (url.includes("/api/guess/me/stats")) {
        return mockJsonResponse(200, { total_games: 1, streak: 1, best_score: 90, topics: [] });
      }
      if (url.includes("/api/guess/board?")) {
        if (activeBoardMode === "a") {
          return mockJsonResponse(200, {
            day: PACK_DAY.id,
            total_count: 10,
            entries: [rowA],
            me: rowA,
            score_curve: [{ bucket: 0, count: 1 }, { bucket: 9, count: 9 }],
          });
        }
        if (activeBoardMode === "b-503") {
          return mockJsonResponse(503, { detail: "Unavailable" });
        }
        return mockJsonResponse(200, {
          day: PACK_DAY.id,
          total_count: 10,
          entries: [rowB],
          me: rowB,
          score_curve: [{ bucket: 0, count: 5 }, { bucket: 9, count: 5 }],
        });
      }
      return mockJsonResponse(200, { day: PACK_DAY.id, edition_code: PACK_DAY.code, entries: [] });
    }) as typeof global.fetch;

    await act(async () => {
      root.render(<ChanceGame pack={PACK_DAY} isToday />);
    });
    await flushUi(12);
    expect(host.textContent).toContain("You finished 1st of 10.");

    // Switch to Account B while /api/guess/board? returns 503.
    activeBoardMode = "b-503";
    mockAuthState = {
      ...mockAuthState,
      user: { uid: "acc-b", email: "b@example.com", displayName: "Devon" },
      isAuthenticated: true,
      getToken: jest.fn(async () => "tok-b"),
    };
    await act(async () => {
      root.render(<ChanceGame pack={PACK_DAY} isToday />);
    });
    await flushUi(12);

    // Must NOT show Account A's stale finish line or self badge.
    expect(host.textContent).not.toContain("You finished 1st of 10.");

    // Successful retry loads Account B's board cleanly.
    activeBoardMode = "b-200";
    const boardSection = host.querySelector('[data-testid="public-board"]') ?? host;
    const retryBtn = Array.from(boardSection.querySelectorAll("button"))
      .find((b) => /try again|retry/i.test(b.textContent ?? ""));
    expect(retryBtn).toBeTruthy();
    await act(async () => {
      retryBtn!.click();
    });
    await flushUi(12);
    expect(host.textContent).toContain("You finished 2nd of 10.");
  });
});
