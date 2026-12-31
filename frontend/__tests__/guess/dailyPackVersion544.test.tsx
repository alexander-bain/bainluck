/** @jest-environment jsdom */
/**
 * Call 544 (#15843) — Daily pack_version binding and 409 daily_pack_changed handling:
 * - Reads nested detail.reason = "daily_pack_changed" (Daily 543 contract) and top-level reason.
 * - Sends displayed pack_version in submitGroupEntry; omits when missing/empty (never invents one).
 * - Handles 409 daily_pack_changed before name collision/refusal on both auto unnamed and manual named paths.
 * - Preserves genuine 409 string-detail collision retries and 422 nickname_refused handling + MIXED_ERROR version retention.
 * - Restores saved packVersion without attaching a newer fetched edition's version to old answers.
 * - Clears only the current day on "Start fresh" and ignores delayed stale submission responses.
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
import {
  DAILY_PACK_CHANGED_COPY,
  GuessApiError,
  readErrorInfo,
  readerSafeBoardError,
  submitGroupEntry,
} from "@/lib/guess/api";
import { emptyEntry, fullGuess, stepScore, totalPoints } from "@/lib/guess/engine";
import { GUESS_PACK } from "@/lib/guess/pack";
import {
  buildDailySubmissionFingerprint,
  loadGame,
  loadLastPlayerName,
  loadSavedDailySubmission,
  saveBetCheckAnswer,
  saveGame,
  saveLastPlayerName,
  saveSavedDailySubmission,
} from "@/lib/guess/storage";
import { buildDailySyncPayload } from "@/lib/guess/sync";
import type { GamePack } from "@/lib/guess/types";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const PACK_DAY: GamePack = { ...GUESS_PACK, id: "2020-05-12", code: "t544" };
const PRIOR_DAY: GamePack = { ...GUESS_PACK, id: "2020-05-11", code: "t543" };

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
    });
  }
}

function setInputValue(input: HTMLInputElement, value: string): void {
  const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set;
  setter?.call(input, value);
  input.dispatchEvent(new Event("input", { bubbles: true }));
}

function makeCompletedEntry(pack: GamePack, name: string) {
  const base = emptyEntry(pack, name, "here");
  return {
    ...base,
    guesses: pack.cards.map((card) => fullGuess(card)),
    times: pack.steps.map(() => 5),
  };
}

function makeBoard(day: string, groupCode: string) {
  return {
    day,
    edition_code: "t544",
    group_code: groupCode,
    entries: [],
  };
}

describe("Call 544 — web Daily pack_version and 409 daily_pack_changed", () => {
  let host: HTMLDivElement;
  let root: Root;
  let origFetch: typeof global.fetch;

  beforeEach(() => {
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
    jest.restoreAllMocks();
  });

  it("readErrorInfo reads nested detail.reason and detail.message, top-level reason, and genuine 409/422 errors", async () => {
    const nested = await readErrorInfo(
      mockJsonResponse(409, {
        detail: {
          reason: "daily_pack_changed",
          day: "2020-05-12",
          message: "Pack updated.",
        },
      }),
      "fallback",
    );
    expect(nested).toEqual({ detail: "Pack updated.", reason: "daily_pack_changed" });

    const topLevel = await readErrorInfo(
      mockJsonResponse(409, {
        detail: "Updated.",
        reason: "daily_pack_changed",
      }),
      "fallback",
    );
    expect(topLevel).toEqual({ detail: "Updated.", reason: "daily_pack_changed" });

    const collision = await readErrorInfo(
      mockJsonResponse(409, {
        detail: "That name is already on this board. Pick another name.",
      }),
      "fallback",
    );
    expect(collision).toEqual({
      detail: "That name is already on this board. Pick another name.",
      reason: null,
    });

    const refused = await readErrorInfo(
      mockJsonResponse(422, {
        detail: "Pick another name.",
        reason: "nickname_refused",
      }),
      "fallback",
    );
    expect(refused).toEqual({ detail: "Pick another name.", reason: "nickname_refused" });

    expect(
      readerSafeBoardError(
        new GuessApiError(409, "Pack updated.", "daily_pack_changed"),
        "fallback",
      ),
    ).toBe(DAILY_PACK_CHANGED_COPY);
  });

  it("submitGroupEntry sends pack_version when provided and omits it when missing or blank", async () => {
    const sentBodies: Record<string, unknown>[] = [];
    global.fetch = jest.fn(async (_url: string, init?: RequestInit) => {
      sentBodies.push(JSON.parse(String(init?.body ?? "{}")) as Record<string, unknown>);
      return mockJsonResponse(201, makeBoard(PACK_DAY.id, "grp5440001"));
    }) as unknown as typeof global.fetch;

    await submitGroupEntry("grp5440001", {
      day: PACK_DAY.id,
      nickname: "Maya",
      answers: [0],
      step_times: [5],
      pack_version: "pv-alpha-1",
    });
    await submitGroupEntry("grp5440001", {
      day: PACK_DAY.id,
      nickname: "Maya",
      answers: [0],
      step_times: [5],
      pack_version: null,
    });
    await submitGroupEntry("grp5440001", {
      day: PACK_DAY.id,
      nickname: "Maya",
      answers: [0],
      step_times: [5],
      pack_version: "   ",
    });

    expect(sentBodies[0].pack_version).toBe("pv-alpha-1");
    expect("pack_version" in sentBodies[1]).toBe(false);
    expect("pack_version" in sentBodies[2]).toBe(false);
  });

  it("saveGame and loadGame preserve packVersion and omit it when unset", () => {
    saveGame({
      packId: PACK_DAY.id,
      packVersion: "pv-saved-1",
      phase: "results",
      index: PACK_DAY.cards.length - 1,
      turn: 0,
      here: [makeCompletedEntry(PACK_DAY, "Maya")],
      link: [],
    });
    expect(loadGame(PACK_DAY)?.packVersion).toBe("pv-saved-1");

    saveGame({
      packId: PRIOR_DAY.id,
      phase: "results",
      index: PRIOR_DAY.cards.length - 1,
      turn: 0,
      here: [makeCompletedEntry(PRIOR_DAY, "Devon")],
      link: [],
    });
    expect(loadGame(PRIOR_DAY)?.packVersion).toBeUndefined();
  });

  it("automatic unnamed path sends displayed pack_version, stops after 1 send on nested 409 daily_pack_changed, and clears only current day on Start fresh", async () => {
    const groupCode = "grpauto544";
    const posts: Record<string, unknown>[] = [];
    const onRestart = jest.fn();

    saveGame({
      packId: PRIOR_DAY.id,
      packVersion: "pv-prior",
      phase: "results",
      index: PRIOR_DAY.cards.length - 1,
      turn: 0,
      here: [makeCompletedEntry(PRIOR_DAY, "Devon")],
      link: [],
    });
    saveGame({
      packId: PACK_DAY.id,
      packVersion: "pv-played-1",
      phase: "results",
      index: PACK_DAY.cards.length - 1,
      turn: 0,
      here: [makeCompletedEntry(PACK_DAY, "You")],
      link: [],
    });
    window.history.replaceState({}, "", `/guess?group=${groupCode}&day=${PACK_DAY.id}`);

    global.fetch = jest.fn(async (url: string, init?: RequestInit) => {
      if (init?.method === "POST" && url.includes(`/groups/${groupCode}/entries`)) {
        posts.push(JSON.parse(String(init.body ?? "{}")) as Record<string, unknown>);
        return mockJsonResponse(409, {
          detail: {
            reason: "daily_pack_changed",
            day: PACK_DAY.id,
            message: "This daily game changed.",
          },
        });
      }
      if (url.includes(`/api/guess/groups/${groupCode}`)) {
        return mockJsonResponse(200, makeBoard(PACK_DAY.id, groupCode));
      }
      return mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null });
    }) as unknown as typeof global.fetch;

    await act(async () => {
      root.render(
        <ChanceGame
          pack={PACK_DAY}
          packVersion="pv-played-1"
          initialGroupCode={groupCode}
          onPackChangedRestart={onRestart}
        />,
      );
    });
    await flushUi(10);

    const addBtn = host.querySelector('[data-testid="add-my-game-btn"]') as HTMLButtonElement | null;
    expect(addBtn).not.toBeNull();
    await act(async () => {
      addBtn!.click();
    });
    await flushUi(10);

    // Must send the SAVED played version ("pv-played-1"), never the newer prop ("pv-newer-2"), and stop after 1 POST.
    expect(posts).toHaveLength(1);
    expect(posts[0].pack_version).toBe("pv-played-1");
    expect(host.querySelector('[data-testid="conflict-name-input"]')).toBeNull();
    expect(host.querySelector('[data-testid="save-error"]')?.textContent).toContain(DAILY_PACK_CHANGED_COPY);

    const restartBtn = host.querySelector('[data-testid="save-pack-changed-restart"]') as HTMLButtonElement | null;
    expect(restartBtn).not.toBeNull();
    await act(async () => {
      restartBtn!.click();
    });
    await flushUi(6);

    expect(onRestart).toHaveBeenCalledTimes(1);
    expect(loadGame(PACK_DAY)).toBeNull();
    expect(loadGame(PRIOR_DAY)?.packVersion).toBe("pv-prior");
  });

  it("manual named path keeps remembered name and sends 1 POST on nested 409 daily_pack_changed", async () => {
    const groupCode = "grpman544";
    const posts: Record<string, unknown>[] = [];
    saveLastPlayerName("Maya");
    saveGame({
      packId: PACK_DAY.id,
      packVersion: "pv-manual-1",
      phase: "results",
      index: PACK_DAY.cards.length - 1,
      turn: 0,
      here: [makeCompletedEntry(PACK_DAY, "Maya")],
      link: [],
    });
    window.history.replaceState({}, "", `/guess?group=${groupCode}&day=${PACK_DAY.id}`);

    global.fetch = jest.fn(async (url: string, init?: RequestInit) => {
      if (init?.method === "POST" && url.includes(`/groups/${groupCode}/entries`)) {
        posts.push(JSON.parse(String(init.body ?? "{}")) as Record<string, unknown>);
        return mockJsonResponse(409, {
          detail: { reason: "daily_pack_changed", day: PACK_DAY.id, message: "Updated." },
        });
      }
      if (url.includes(`/api/guess/groups/${groupCode}`)) {
        return mockJsonResponse(200, makeBoard(PACK_DAY.id, groupCode));
      }
      return mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null });
    }) as unknown as typeof global.fetch;

    await act(async () => {
      root.render(
        <ChanceGame pack={PACK_DAY} packVersion="pv-manual-1" initialGroupCode={groupCode} />,
      );
    });
    await flushUi(10);

    const addBtn = host.querySelector('[data-testid="add-my-game-btn"]') as HTMLButtonElement | null;
    await act(async () => {
      addBtn!.click();
    });
    await flushUi(10);

    expect(posts).toHaveLength(1);
    expect(posts[0].pack_version).toBe("pv-manual-1");
    expect(loadLastPlayerName()).toBe("Maya");
    expect(host.querySelector('[data-testid="conflict-name-input"]')).toBeNull();
    expect(host.querySelector('[data-testid="save-pack-changed-restart"]')).not.toBeNull();
  });

  it("preserves displayed pack_version across 422 nickname_refused correction (MIXED_ERROR), then stops on 409 daily_pack_changed", async () => {
    const groupCode = "grpmix544";
    const posts: Record<string, unknown>[] = [];
    saveGame({
      packId: PACK_DAY.id,
      packVersion: "pv-mix-1",
      phase: "results",
      index: PACK_DAY.cards.length - 1,
      turn: 0,
      here: [makeCompletedEntry(PACK_DAY, "Badname")],
      link: [],
    });
    window.history.replaceState({}, "", `/guess?group=${groupCode}&day=${PACK_DAY.id}`);

    global.fetch = jest.fn(async (url: string, init?: RequestInit) => {
      if (init?.method === "POST" && url.includes(`/groups/${groupCode}/entries`)) {
        posts.push(JSON.parse(String(init.body ?? "{}")) as Record<string, unknown>);
        if (posts.length === 1) {
          return mockJsonResponse(422, { detail: "Pick another name.", reason: "nickname_refused" });
        }
        return mockJsonResponse(409, {
          detail: { reason: "daily_pack_changed", day: PACK_DAY.id, message: "Updated." },
        });
      }
      if (url.includes(`/api/guess/groups/${groupCode}`)) {
        return mockJsonResponse(200, makeBoard(PACK_DAY.id, groupCode));
      }
      return mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null });
    }) as unknown as typeof global.fetch;

    await act(async () => {
      root.render(
        <ChanceGame pack={PACK_DAY} packVersion="pv-mix-1" initialGroupCode={groupCode} />,
      );
    });
    await flushUi(10);

    await act(async () => {
      (host.querySelector('[data-testid="add-my-game-btn"]') as HTMLButtonElement).click();
    });
    await flushUi(10);

    const input = host.querySelector('[data-testid="conflict-name-input"]') as HTMLInputElement | null;
    expect(input).not.toBeNull();
    await act(async () => {
      setInputValue(input!, "Devon");
    });
    await flushUi(2);
    await act(async () => {
      (host.querySelector('[data-testid="conflict-save-button"]') as HTMLButtonElement).click();
    });
    await flushUi(10);

    expect(posts).toHaveLength(2);
    expect(posts[0].pack_version).toBe("pv-mix-1");
    expect(posts[1].pack_version).toBe("pv-mix-1");
    expect(posts[1].nickname).toBe("Devon");
    expect(host.querySelector('[data-testid="save-pack-changed-restart"]')).not.toBeNull();
  });

  it("never attaches a newer edition packVersion to a legacy saved game without packVersion", async () => {
    const groupCode = "grpleg544";
    const posts: Record<string, unknown>[] = [];
    saveGame({
      packId: PACK_DAY.id,
      phase: "results",
      index: PACK_DAY.cards.length - 1,
      turn: 0,
      here: [makeCompletedEntry(PACK_DAY, "You")],
      link: [],
    });
    window.history.replaceState({}, "", `/guess?group=${groupCode}&day=${PACK_DAY.id}`);

    global.fetch = jest.fn(async (url: string, init?: RequestInit) => {
      if (init?.method === "POST" && url.includes(`/groups/${groupCode}/entries`)) {
        posts.push(JSON.parse(String(init.body ?? "{}")) as Record<string, unknown>);
        return mockJsonResponse(409, {
          detail: { reason: "daily_pack_changed", day: PACK_DAY.id, message: "Updated." },
        });
      }
      if (url.includes(`/api/guess/groups/${groupCode}`)) {
        return mockJsonResponse(200, makeBoard(PACK_DAY.id, groupCode));
      }
      return mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null });
    }) as unknown as typeof global.fetch;

    await act(async () => {
      root.render(
        <ChanceGame pack={PACK_DAY} packVersion="pv-newer-2" initialGroupCode={groupCode} />,
      );
    });
    await flushUi(10);

    await act(async () => {
      (host.querySelector('[data-testid="add-my-game-btn"]') as HTMLButtonElement).click();
    });
    await flushUi(10);

    expect(posts).toHaveLength(1);
    expect("pack_version" in posts[0]).toBe(false);
    expect(host.querySelector('[data-testid="save-pack-changed-restart"]')).not.toBeNull();
  });

  it("retains genuine 409 string-detail auto-retry behavior", async () => {
    const groupCode = "grpcol544";
    let attempts = 0;
    const completedEntry = makeCompletedEntry(PACK_DAY, "You");
    const completedScore = totalPoints(PACK_DAY, completedEntry);
    saveGame({
      packId: PACK_DAY.id,
      packVersion: "pv-col-1",
      phase: "results",
      index: PACK_DAY.cards.length - 1,
      turn: 0,
      here: [completedEntry],
      link: [],
    });
    window.history.replaceState({}, "", `/guess?group=${groupCode}&day=${PACK_DAY.id}`);

    global.fetch = jest.fn(async (url: string, init?: RequestInit) => {
      if (init?.method === "POST" && url.includes(`/groups/${groupCode}/entries`)) {
        attempts += 1;
        if (attempts < 3) {
          return mockJsonResponse(409, {
            detail: "That name is already on this board. Pick another name.",
          });
        }
        return mockJsonResponse(201, {
          ...makeBoard(PACK_DAY.id, groupCode),
          pack_version: "pv-col-1",
          entry_id: 77,
          entries: [
            {
              entry_id: 77,
              nickname: "Player 9999",
              answers: completedEntry.guesses,
              step_times: PACK_DAY.steps.map(() => 5),
              points: completedScore,
              step_points: PACK_DAY.steps.map((_, s) => stepScore(PACK_DAY, completedEntry, s).points),
              total_time_seconds: 15,
            },
          ],
        });
      }
      if (url.includes(`/api/guess/groups/${groupCode}`)) {
        return mockJsonResponse(200, makeBoard(PACK_DAY.id, groupCode));
      }
      return mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null });
    }) as unknown as typeof global.fetch;

    await act(async () => {
      root.render(
        <ChanceGame pack={PACK_DAY} packVersion="pv-col-1" initialGroupCode={groupCode} />,
      );
    });
    await flushUi(10);

    await act(async () => {
      (host.querySelector('[data-testid="add-my-game-btn"]') as HTMLButtonElement).click();
    });
    await flushUi(12);

    expect(attempts).toBe(3);
    expect(host.querySelector('[data-testid="save-pack-changed-restart"]')).toBeNull();
  });

  it("ignores a delayed stale submission response after leaving or starting a fresh run", async () => {
    const groupCode = "grpstale544";
    let resolveStalePost: ((res: Response) => void) | null = null;
    saveGame({
      packId: PACK_DAY.id,
      packVersion: "pv-stale-1",
      phase: "results",
      index: PACK_DAY.cards.length - 1,
      turn: 0,
      here: [makeCompletedEntry(PACK_DAY, "You")],
      link: [],
    });
    window.history.replaceState({}, "", `/guess?group=${groupCode}&day=${PACK_DAY.id}`);

    global.fetch = jest.fn((url: string, init?: RequestInit) => {
      if (init?.method === "POST" && url.includes(`/groups/${groupCode}/entries`)) {
        return new Promise<Response>((resolve) => {
          resolveStalePost = resolve;
        });
      }
      if (url.includes(`/api/guess/groups/${groupCode}`)) {
        return Promise.resolve(mockJsonResponse(200, makeBoard(PACK_DAY.id, groupCode)));
      }
      return Promise.resolve(mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null }));
    }) as unknown as typeof global.fetch;

    await act(async () => {
      root.render(
        <ChanceGame pack={PACK_DAY} packVersion="pv-stale-1" initialGroupCode={groupCode} />,
      );
    });
    await flushUi(10);

    await act(async () => {
      (host.querySelector('[data-testid="add-my-game-btn"]') as HTMLButtonElement).click();
    });
    await flushUi(6);
    expect(resolveStalePost).not.toBeNull();

    // Unmount (invalidates submitGenRef), then resolve stale POST with 409 daily_pack_changed.
    await act(async () => {
      root.unmount();
    });
    await act(async () => {
      resolveStalePost!(
        mockJsonResponse(409, {
          detail: { reason: "daily_pack_changed", day: PACK_DAY.id, message: "Updated." },
        }),
      );
    });
    await flushUi(6);
    // Re-mount fresh root on home without stale save overwriting storage.
    expect(loadGame(PACK_DAY)?.packVersion).toBe("pv-stale-1");
    root = createRoot(host);
  });

  it("RESPONSE_VERSION_UNCHECKED: rejects 201 with mismatched version, answers, or points without saving receipt", async () => {
    const cases: {
      label: string;
      name: string;
      respVersion: string;
      tamperAnswers?: boolean;
      tamperPoints?: boolean;
    }[] = [
      { label: "unnamed version mismatch", name: "You", respVersion: "pv-b" },
      { label: "named answer mismatch", name: "Maya", respVersion: "pv-a", tamperAnswers: true },
      { label: "named points-only mismatch", name: "Devon", respVersion: "pv-a", tamperPoints: true },
    ];

    for (const tc of cases) {
      localStorage.clear();
      saveBetCheckAnswer("no");
      const groupCode = `grpchk${tc.name.toLowerCase()}`;
      const entry = makeCompletedEntry(PACK_DAY, tc.name);
      const expectedScore = totalPoints(PACK_DAY, entry);
      const answers = entry.guesses.map((g) => (typeof g === "number" ? g : 0));
      const times = PACK_DAY.steps.map(() => 5);
      saveGame({
        packId: PACK_DAY.id,
        packVersion: "pv-a",
        phase: "results",
        index: PACK_DAY.cards.length - 1,
        turn: 0,
        here: [entry],
        link: [],
      });
      window.history.replaceState({}, "", `/guess?group=${groupCode}&day=${PACK_DAY.id}`);

      global.fetch = jest.fn(async (url: string, init?: RequestInit) => {
        if (init?.method === "POST" && url.includes(`/groups/${groupCode}/entries`)) {
          return mockJsonResponse(201, {
            ...makeBoard(PACK_DAY.id, groupCode),
            pack_version: tc.respVersion,
            entry_id: 91,
            entries: [
              {
                entry_id: 91,
                nickname: tc.name === "You" ? "Player 1234" : tc.name,
                answers: tc.tamperAnswers ? answers.map((v, i) => (i === 0 ? v + 1 : v)) : answers,
                step_times: times,
                points: tc.tamperPoints ? expectedScore + 7 : expectedScore,
                step_points: PACK_DAY.steps.map(() => 0),
                total_time_seconds: 15,
              },
            ],
          });
        }
        if (url.includes(`/api/guess/groups/${groupCode}`)) {
          return mockJsonResponse(200, makeBoard(PACK_DAY.id, groupCode));
        }
        return mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null });
      }) as unknown as typeof global.fetch;

      await act(async () => {
        root.render(
          <ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupCode} />,
        );
      });
      await flushUi(10);

      await act(async () => {
        (host.querySelector('[data-testid="add-my-game-btn"]') as HTMLButtonElement).click();
      });
      await flushUi(10);

      expect(host.querySelector('[data-testid="save-error"]')?.textContent).toContain(DAILY_PACK_CHANGED_COPY);
      expect(host.querySelector('[data-testid="save-pack-changed-restart"]')).not.toBeNull();
      expect(host.querySelector('[data-testid="results-hero-summary"]')).toBeNull();
      expect(loadSavedDailySubmission(PACK_DAY.id, buildDailySubmissionFingerprint(answers, times, "pv-a"))).toBeNull();
      expect(loadGame(PACK_DAY)?.packChanged).toBe(true);

      await act(async () => {
        root.unmount();
      });
      root = createRoot(host);
    }
  });

  it("RESPONSE_VERSION_UNCHECKED: detects changed version or points on board reload GET for an accepted entry", async () => {
    const groupCode = "grprel544";
    const entry = makeCompletedEntry(PACK_DAY, "Maya");
    const answers = entry.guesses.map((g) => (typeof g === "number" ? g : 0));
    const expectedScore = totalPoints(PACK_DAY, entry);
    const times = PACK_DAY.steps.map(() => 5);
    saveGame({
      packId: PACK_DAY.id,
      packVersion: "pv-a",
      groupCode,
      joinedGroups: [groupCode],
      groupEntries: {
        [groupCode]: { entryId: 55, entryKey: "k-55", nickname: "Maya", answers },
      },
      boardEntryId: 55,
      boardEntryKey: "k-55",
      boardNickname: "Maya",
      phase: "results",
      index: PACK_DAY.cards.length - 1,
      turn: 0,
      here: [{ ...entry, entryId: 55 }],
      link: [],
    });
    window.history.replaceState({}, "", `/guess?group=${groupCode}&day=${PACK_DAY.id}`);

    global.fetch = jest.fn(async (url: string) => {
      if (url.includes(`/api/guess/groups/${groupCode}`)) {
        return mockJsonResponse(200, {
          ...makeBoard(PACK_DAY.id, groupCode),
          pack_version: "pv-b",
          entries: [
            {
              entry_id: 55,
              nickname: "Maya",
              answers,
              step_times: times,
              points: expectedScore + 12,
              step_points: PACK_DAY.steps.map(() => 0),
              total_time_seconds: 15,
            },
          ],
        });
      }
      return mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null });
    }) as unknown as typeof global.fetch;

    await act(async () => {
      root.render(
        <ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupCode} />,
      );
    });
    await flushUi(10);

    expect(host.querySelector('[data-testid="save-error"]')?.textContent).toContain(DAILY_PACK_CHANGED_COPY);
    expect(host.querySelector('[data-testid="results-hero-summary"]')).toBeNull();
  });

  it("RECEIPT_REUSE: scopes daily submission fingerprints by packVersion while preserving prior receipts", () => {
    const answers = [1, 0, 1];
    const times = [4, 5, 6];
    const fpA = buildDailySubmissionFingerprint(answers, times, "pv-a");
    const fpB = buildDailySubmissionFingerprint(answers, times, "pv-b");
    const fpLegacy = buildDailySubmissionFingerprint(answers, times);

    expect(fpA).not.toBe(fpB);
    expect(fpA).not.toBe(fpLegacy);
    expect(fpB).not.toBe(fpLegacy);

    saveSavedDailySubmission(PACK_DAY.id, {
      fingerprint: fpA,
      groupCode: "grpa5440",
      entryId: 101,
      nickname: "Maya",
      packVersion: "pv-a",
    });

    expect(loadSavedDailySubmission(PACK_DAY.id, fpA)?.groupCode).toBe("grpa5440");
    expect(loadSavedDailySubmission(PACK_DAY.id, fpA)?.packVersion).toBe("pv-a");
    expect(loadSavedDailySubmission(PACK_DAY.id, fpB)).toBeNull();
    expect(loadSavedDailySubmission(PACK_DAY.id, fpLegacy)).toBeNull();
  });

  it("RESTORE_VERSION_MISMATCH & MIXED_RESTORE: blocks partial resume across versions and clears only current day on Start fresh", async () => {
    const onRestart = jest.fn();
    saveGame({
      packId: PRIOR_DAY.id,
      packVersion: "pv-prior",
      phase: "results",
      index: PRIOR_DAY.cards.length - 1,
      turn: 0,
      here: [makeCompletedEntry(PRIOR_DAY, "Devon")],
      link: [],
    });
    const partial = emptyEntry(PACK_DAY, "Maya", "here");
    partial.guesses = PACK_DAY.cards.map((c, idx) => (idx < PACK_DAY.cards.length - 1 ? fullGuess(c) : null));
    partial.times = PACK_DAY.steps.map(() => 5);
    saveGame({
      packId: PACK_DAY.id,
      packVersion: "pv-a",
      phase: "play",
      index: PACK_DAY.cards.length - 1,
      turn: 0,
      here: [partial],
      link: [],
    });

    global.fetch = jest.fn(async () =>
      mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null }),
    ) as unknown as typeof global.fetch;

    await act(async () => {
      root.render(
        <ChanceGame pack={PACK_DAY} packVersion="pv-b" onPackChangedRestart={onRestart} />,
      );
    });
    await flushUi(8);

    expect(host.querySelector('[data-testid="carry-on"]')).toBeNull();
    expect(host.querySelector('[data-testid="start-button"]')).toBeNull();
    expect(host.querySelector('[data-testid="save-error"]')?.textContent).toContain(DAILY_PACK_CHANGED_COPY);

    await act(async () => {
      (host.querySelector('[data-testid="save-pack-changed-restart"]') as HTMLButtonElement).click();
    });
    await flushUi(6);

    expect(onRestart).toHaveBeenCalledTimes(1);
    expect(loadGame(PACK_DAY)).toBeNull();
    expect(loadGame(PRIOR_DAY)?.packVersion).toBe("pv-prior");
    expect(host.querySelector('[data-testid="start-button"]')).not.toBeNull();
  });

  it("ACCEPTED_SCORE_DRIFT: completed game from version A reloaded on version B suppresses score hero and sends 0 POSTs", async () => {
    const groupCode = "grpdrift544";
    const posts: string[] = [];
    saveGame({
      packId: PACK_DAY.id,
      packVersion: "pv-a",
      groupCode,
      phase: "results",
      index: PACK_DAY.cards.length - 1,
      turn: 0,
      here: [makeCompletedEntry(PACK_DAY, "You")],
      link: [],
    });

    global.fetch = jest.fn(async (url: string, init?: RequestInit) => {
      if (init?.method === "POST") posts.push(url);
      return mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null });
    }) as unknown as typeof global.fetch;

    await act(async () => {
      root.render(
        <ChanceGame pack={PACK_DAY} packVersion="pv-b" />,
      );
    });
    await flushUi(10);

    expect(posts).toHaveLength(0);
    expect(host.querySelector('[data-testid="save-error"]')?.textContent).toContain(DAILY_PACK_CHANGED_COPY);
    expect(host.querySelector('[data-testid="results-hero-summary"]')).toBeNull();
    expect(loadGame(PACK_DAY)?.packVersion).toBe("pv-a");
    expect(loadGame(PACK_DAY)?.packChanged).toBe(true);
  });

  it("CONFLICT_REPOST_ON_RELOAD: persists packChanged on 409 daily_pack_changed so reload sends 0 additional POSTs", async () => {
    const groupCode = "grprepost544";
    let postCount = 0;
    saveGame({
      packId: PACK_DAY.id,
      packVersion: "pv-a",
      phase: "results",
      index: PACK_DAY.cards.length - 1,
      turn: 0,
      here: [makeCompletedEntry(PACK_DAY, "You")],
      link: [],
    });
    window.history.replaceState({}, "", `/guess?group=${groupCode}&day=${PACK_DAY.id}`);

    global.fetch = jest.fn(async (url: string, init?: RequestInit) => {
      if (init?.method === "POST" && url.includes(`/groups/${groupCode}/entries`)) {
        postCount += 1;
        return mockJsonResponse(409, {
          detail: { reason: "daily_pack_changed", day: PACK_DAY.id, message: "Updated." },
        });
      }
      if (url.includes(`/api/guess/groups/${groupCode}`)) {
        return mockJsonResponse(200, makeBoard(PACK_DAY.id, groupCode));
      }
      return mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null });
    }) as unknown as typeof global.fetch;

    await act(async () => {
      root.render(
        <ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupCode} />,
      );
    });
    await flushUi(10);
    await act(async () => {
      (host.querySelector('[data-testid="add-my-game-btn"]') as HTMLButtonElement).click();
    });
    await flushUi(10);
    expect(postCount).toBe(1);
    expect(loadGame(PACK_DAY)?.packChanged).toBe(true);

    // Reload before clicking Start fresh: must perform 0 additional POSTs.
    await act(async () => {
      root.unmount();
    });
    root = createRoot(host);
    await act(async () => {
      root.render(
        <ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupCode} />,
      );
    });
    await flushUi(10);
    expect(postCount).toBe(1);
    expect(host.querySelector('[data-testid="save-pack-changed-restart"]')).not.toBeNull();
  });

  it("ACCOUNT_READBACK_REBOUND & LATE_ACCOUNT_OVERWRITE: stores pack_version only in meta_json, refuses crossed account readback, and ignores delayed GET after input", async () => {
    const entry = makeCompletedEntry(PACK_DAY, "Maya");
    const syncPayload = buildDailySyncPayload(PACK_DAY, entry, {
      editionCode: PACK_DAY.code,
      packVersion: "pv-a",
      source: "live",
    });
    expect("pack_version" in syncPayload).toBe(false);
    expect(syncPayload.meta_json.pack_version).toBe("pv-a");

    mockAuthState = {
      user: { uid: "u-544", email: null, displayName: null },
      isLoading: false,
      isAuthenticated: true,
      isAuthAvailable: true,
      authError: null,
      signInWithGoogle: jest.fn(),
      signInWithApple: jest.fn(),
      signOut: jest.fn(),
      getToken: jest.fn(async () => "tok-544"),
    };

    const groupPosts: string[] = [];
    global.fetch = jest.fn(async (url: string, init?: RequestInit) => {
      if (init?.method === "POST" && url.includes("/api/guess/groups/")) {
        groupPosts.push(url);
      }
      if (url.includes("/api/guess/me/games")) {
        return mockJsonResponse(200, {
          day_pt: PACK_DAY.id,
          daily_played: true,
          daily_game: {
            id: 1,
            game_kind: "daily",
            day_pt: PACK_DAY.id,
            client_game_id: `web-daily-${PACK_DAY.id}`,
            edition_code: PACK_DAY.code,
            board_entry_id: null,
            score: syncPayload.score,
            correct_count: syncPayload.correct_count,
            cards_count: syncPayload.cards_count,
            avg_miss: syncPayload.avg_miss,
            step_times: syncPayload.step_times,
            meta_json: { source: "live", pack_version: "pv-a" },
            completed_at: "2020-05-12T12:00:00Z",
            answers: syncPayload.answers,
          },
          games: [],
          daily_days_played: 1,
          daily_streak: 1,
        });
      }
      return mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null });
    }) as unknown as typeof global.fetch;

    await act(async () => {
      root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-b" />);
    });
    await flushUi(10);

    // Crossed account history (pv-a on pv-b) must NOT rebind, display results, store under pv-b, or POST.
    expect(groupPosts).toHaveLength(0);
    expect(host.querySelector('[data-testid="results"]')).toBeNull();
    expect(host.querySelector('[data-testid="start-button"]')).not.toBeNull();
    expect(loadGame(PACK_DAY)).toBeNull();

    // Now test LATE_ACCOUNT_OVERWRITE: delayed matching GET arrives after player clicks Start.
    await act(async () => {
      root.unmount();
    });
    root = createRoot(host);
    let resolveDelayedGet: ((res: Response) => void) | null = null;
    global.fetch = jest.fn((url: string) => {
      if (url.includes("/api/guess/me/games")) {
        return new Promise<Response>((resolve) => {
          resolveDelayedGet = resolve;
        });
      }
      return Promise.resolve(mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null }));
    }) as unknown as typeof global.fetch;

    await act(async () => {
      root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" />);
    });
    await flushUi(6);
    expect(resolveDelayedGet).not.toBeNull();

    await act(async () => {
      (host.querySelector('[data-testid="start-button"]') as HTMLButtonElement).click();
    });
    await flushUi(4);

    await act(async () => {
      resolveDelayedGet!(
        mockJsonResponse(200, {
          day_pt: PACK_DAY.id,
          daily_played: true,
          daily_game: {
            id: 2,
            game_kind: "daily",
            day_pt: PACK_DAY.id,
            client_game_id: `web-daily-${PACK_DAY.id}`,
            edition_code: PACK_DAY.code,
            board_entry_id: null,
            score: syncPayload.score,
            correct_count: syncPayload.correct_count,
            cards_count: syncPayload.cards_count,
            avg_miss: syncPayload.avg_miss,
            step_times: syncPayload.step_times,
            meta_json: { source: "live", pack_version: "pv-a" },
            completed_at: "2020-05-12T12:00:00Z",
            answers: syncPayload.answers,
          },
          games: [],
          daily_days_played: 1,
          daily_streak: 1,
        }),
      );
    });
    await flushUi(8);

    // Delayed GET must NOT overwrite active play with results.
    expect(host.querySelector('[data-testid="results"]')).toBeNull();
  });

  it("EQUAL_TOTAL_STEP_DRIFT: refuses account readback when per-card points disagree even with matching total score and one version missing", async () => {
    const entry = makeCompletedEntry(PACK_DAY, "Maya");
    const syncPayload = buildDailySyncPayload(PACK_DAY, entry, {
      editionCode: PACK_DAY.code,
      packVersion: "pv-a",
      source: "live",
    });
    // Swap points between positions 0 and 1 (preserving total score).
    const swappedAnswers = syncPayload.answers.map((ans) => ({ ...ans }));
    const pts0 = swappedAnswers[0].points;
    const pts1 = swappedAnswers[1].points;
    if (pts0 !== pts1) {
      swappedAnswers[0].points = pts1;
      swappedAnswers[1].points = pts0;
    } else {
      swappedAnswers[0].points = pts0 + 3;
      swappedAnswers[1].points = pts1 - 3;
    }

    const cases = [
      { label: "earlier version missing, current pv-b", metaVersion: undefined as string | undefined, currentVersion: "pv-b" as string | null },
      { label: "earlier pv-a, current version missing", metaVersion: "pv-a" as string | undefined, currentVersion: null as string | null },
    ];

    for (const tc of cases) {
      localStorage.clear();
      saveBetCheckAnswer("no");
      mockAuthState = {
        user: { uid: "u-544-eq", email: null, displayName: null },
        isLoading: false,
        isAuthenticated: true,
        isAuthAvailable: true,
        authError: null,
        signInWithGoogle: jest.fn(),
        signInWithApple: jest.fn(),
        signOut: jest.fn(),
        getToken: jest.fn(async () => "tok-544-eq"),
      };
      const posts: string[] = [];
      global.fetch = jest.fn(async (url: string, init?: RequestInit) => {
        if (init?.method === "POST") posts.push(url);
        if (url.includes("/api/guess/me/games")) {
          return mockJsonResponse(200, {
            day_pt: PACK_DAY.id,
            daily_played: true,
            daily_game: {
              id: 9,
              game_kind: "daily",
              day_pt: PACK_DAY.id,
              client_game_id: `web-daily-${PACK_DAY.id}`,
              edition_code: PACK_DAY.code,
              board_entry_id: null,
              score: syncPayload.score,
              correct_count: syncPayload.correct_count,
              cards_count: syncPayload.cards_count,
              avg_miss: syncPayload.avg_miss,
              step_times: syncPayload.step_times,
              meta_json: tc.metaVersion ? { source: "live", pack_version: tc.metaVersion } : { source: "live" },
              completed_at: "2020-05-12T12:00:00Z",
              answers: swappedAnswers,
            },
            games: [],
            daily_days_played: 1,
            daily_streak: 1,
          });
        }
        return mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null });
      }) as unknown as typeof global.fetch;

      await act(async () => {
        root.render(<ChanceGame pack={PACK_DAY} packVersion={tc.currentVersion} />);
      });
      await flushUi(10);

      expect(host.querySelector('[data-testid="results"]')).toBeNull();
      expect(host.querySelector('[data-testid="start-button"]')).not.toBeNull();
      expect(posts).toHaveLength(0);

      await act(async () => { root.unmount(); });
      root = createRoot(host);
    }
  });

  it("ADOPTED_SCORE_DRIFT: does not adopt an old-version board row with conflicting points into a new-version receipt", async () => {
    const groupCode = "grpadopt544";
    const entry = makeCompletedEntry(PACK_DAY, "You");
    const answers = entry.guesses.map((g) => (typeof g === "number" ? g : 0));
    const expectedScore = totalPoints(PACK_DAY, entry);
    const times = PACK_DAY.steps.map(() => 5);
    const posts: Record<string, unknown>[] = [];

    saveGame({
      packId: PACK_DAY.id,
      packVersion: "pv-b",
      phase: "results",
      index: PACK_DAY.cards.length - 1,
      turn: 0,
      here: [entry],
      link: [],
    });
    window.history.replaceState({}, "", `/guess?group=${groupCode}&day=${PACK_DAY.id}`);

    global.fetch = jest.fn(async (url: string, init?: RequestInit) => {
      if (init?.method === "POST" && url.includes(`/groups/${groupCode}/entries`)) {
        const body = JSON.parse(String(init.body ?? "{}")) as Record<string, unknown>;
        posts.push(body);
        return mockJsonResponse(201, {
          ...makeBoard(PACK_DAY.id, groupCode),
          pack_version: "pv-b",
          entry_id: 202,
          entries: [
            {
              entry_id: 101,
              nickname: "Player 1111",
              answers,
              step_times: times,
              points: expectedScore + 15,
              step_points: PACK_DAY.steps.map(() => 0),
              total_time_seconds: 15,
            },
            {
              entry_id: 202,
              nickname: body.nickname,
              answers,
              step_times: times,
              points: expectedScore,
              step_points: PACK_DAY.steps.map((_, s) => stepScore(PACK_DAY, entry, s).points),
              total_time_seconds: 15,
            },
          ],
        });
      }
      if (url.includes(`/api/guess/groups/${groupCode}`)) {
        return mockJsonResponse(200, {
          ...makeBoard(PACK_DAY.id, groupCode),
          pack_version: "pv-b",
          entries: [
            {
              entry_id: 101,
              nickname: "Player 1111",
              answers,
              step_times: times,
              points: expectedScore + 15,
              step_points: PACK_DAY.steps.map(() => 0),
              total_time_seconds: 15,
            },
          ],
        });
      }
      return mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null });
    }) as unknown as typeof global.fetch;

    await act(async () => {
      root.render(
        <ChanceGame pack={PACK_DAY} packVersion="pv-b" initialGroupCode={groupCode} />,
      );
    });
    await flushUi(10);

    await act(async () => {
      (host.querySelector('[data-testid="add-my-game-btn"]') as HTMLButtonElement).click();
    });
    await flushUi(10);

    expect(posts).toHaveLength(1);
    expect(posts[0].pack_version).toBe("pv-b");
    const receipt = loadSavedDailySubmission(PACK_DAY.id, buildDailySubmissionFingerprint(answers, times, "pv-b"));
    expect(receipt?.entryId).toBe(202);
  });

  it("RELOAD_SCORE_REAPPEARS: keeps scores and share hidden after reloading a conflicting 201 with board GET 503", async () => {
    const groupCode = "grphide544";
    const entry = makeCompletedEntry(PACK_DAY, "You");
    const answers = entry.guesses.map((g) => (typeof g === "number" ? g : 0));
    const expectedScore = totalPoints(PACK_DAY, entry);
    const times = PACK_DAY.steps.map(() => 5);
    let postCount = 0;

    saveGame({
      packId: PACK_DAY.id,
      packVersion: "pv-a",
      phase: "results",
      index: PACK_DAY.cards.length - 1,
      turn: 0,
      here: [entry],
      link: [],
    });
    window.history.replaceState({}, "", `/guess?group=${groupCode}&day=${PACK_DAY.id}`);

    global.fetch = jest.fn(async (url: string, init?: RequestInit) => {
      if (init?.method === "POST" && url.includes(`/groups/${groupCode}/entries`)) {
        postCount += 1;
        return mockJsonResponse(201, {
          ...makeBoard(PACK_DAY.id, groupCode),
          pack_version: "pv-a",
          entry_id: 303,
          entries: [
            {
              entry_id: 303,
              nickname: "Player 3333",
              answers,
              step_times: times,
              points: expectedScore + 9,
              step_points: PACK_DAY.steps.map(() => 0),
              total_time_seconds: 15,
            },
          ],
        });
      }
      if (url.includes(`/api/guess/groups/${groupCode}`)) {
        return mockJsonResponse(503, { detail: "Unavailable" });
      }
      return mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null });
    }) as unknown as typeof global.fetch;

    await act(async () => {
      root.render(
        <ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupCode} />,
      );
    });
    await flushUi(10);
    await act(async () => {
      (host.querySelector('[data-testid="add-my-game-btn"]') as HTMLButtonElement).click();
    });
    await flushUi(10);

    expect(postCount).toBe(1);
    expect(host.querySelector('[data-testid="results-hero-summary"]')).toBeNull();
    expect(host.querySelector('[data-testid="share"]')).toBeNull();

    // Reload before Start fresh with same local version and board GET 503.
    await act(async () => { root.unmount(); });
    root = createRoot(host);
    await act(async () => {
      root.render(
        <ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupCode} />,
      );
    });
    await flushUi(10);

    expect(postCount).toBe(1);
    expect(host.querySelector('[data-testid="results-hero-summary"]')).toBeNull();
    expect(host.querySelector('[data-testid="share"]')).toBeNull();
    expect(host.querySelector('[data-testid="save-error"]')?.textContent).toContain(DAILY_PACK_CHANGED_COPY);
    expect(host.querySelector('[data-testid="save-pack-changed-restart"]')).not.toBeNull();
  });

  it("BOARD_STEP_DRIFT: rejects equal-total swapped step_points on board adoption and on 201", async () => {
    const groupCode = "grpstep544";
    const entry = makeCompletedEntry(PACK_DAY, "You");
    const answers = entry.guesses.map((g) => (typeof g === "number" ? g : 0));
    const expectedScore = totalPoints(PACK_DAY, entry);
    const trueSteps = PACK_DAY.steps.map((_, s) => stepScore(PACK_DAY, entry, s).points);
    const swappedSteps = [...trueSteps];
    if (swappedSteps[0] !== swappedSteps[1]) {
      [swappedSteps[0], swappedSteps[1]] = [swappedSteps[1], swappedSteps[0]];
    } else {
      swappedSteps[0] += 5;
      swappedSteps[1] -= 5;
    }
    const times = PACK_DAY.steps.map(() => 5);
    const posts: Record<string, unknown>[] = [];

    saveGame({
      packId: PACK_DAY.id,
      packVersion: "pv-b",
      phase: "results",
      index: PACK_DAY.cards.length - 1,
      turn: 0,
      here: [entry],
      link: [],
    });
    window.history.replaceState({}, "", `/guess?group=${groupCode}&day=${PACK_DAY.id}`);

    global.fetch = jest.fn(async (url: string, init?: RequestInit) => {
      if (init?.method === "POST" && url.includes(`/groups/${groupCode}/entries`)) {
        const body = JSON.parse(String(init.body ?? "{}")) as Record<string, unknown>;
        posts.push(body);
        return mockJsonResponse(201, {
          ...makeBoard(PACK_DAY.id, groupCode),
          pack_version: "pv-b",
          entry_id: 402,
          entries: [
            {
              entry_id: 401,
              nickname: "Player 4011",
              answers,
              step_times: times,
              points: expectedScore,
              step_points: swappedSteps,
              total_time_seconds: 15,
            },
            {
              entry_id: 402,
              nickname: body.nickname,
              answers,
              step_times: times,
              points: expectedScore,
              step_points: trueSteps,
              total_time_seconds: 15,
            },
          ],
        });
      }
      if (url.includes(`/api/guess/groups/${groupCode}`)) {
        return mockJsonResponse(200, {
          ...makeBoard(PACK_DAY.id, groupCode),
          pack_version: "pv-b",
          entries: [
            {
              entry_id: 401,
              nickname: "Player 4011",
              answers,
              step_times: times,
              points: expectedScore,
              step_points: swappedSteps,
              total_time_seconds: 15,
            },
          ],
        });
      }
      return mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null });
    }) as unknown as typeof global.fetch;

    await act(async () => {
      root.render(
        <ChanceGame pack={PACK_DAY} packVersion="pv-b" initialGroupCode={groupCode} />,
      );
    });
    await flushUi(10);
    await act(async () => {
      (host.querySelector('[data-testid="add-my-game-btn"]') as HTMLButtonElement).click();
    });
    await flushUi(10);

    expect(posts).toHaveLength(1);
    const receipt = loadSavedDailySubmission(PACK_DAY.id, buildDailySubmissionFingerprint(answers, times, "pv-b"));
    expect(receipt?.entryId).toBe(402);

    // Also verify a 201 returning swapped step_points with equal total triggers pack_changed.
    await act(async () => { root.unmount(); });
    root = createRoot(host);
    localStorage.clear();
    saveBetCheckAnswer("no");
    const groupCode2 = "grpstep201";
    saveGame({
      packId: PACK_DAY.id,
      packVersion: "pv-b",
      phase: "results",
      index: PACK_DAY.cards.length - 1,
      turn: 0,
      here: [entry],
      link: [],
    });
    window.history.replaceState({}, "", `/guess?group=${groupCode2}&day=${PACK_DAY.id}`);
    global.fetch = jest.fn(async (url: string, init?: RequestInit) => {
      if (init?.method === "POST" && url.includes(`/groups/${groupCode2}/entries`)) {
        const body = JSON.parse(String(init.body ?? "{}")) as Record<string, unknown>;
        return mockJsonResponse(201, {
          ...makeBoard(PACK_DAY.id, groupCode2),
          pack_version: "pv-b",
          entry_id: 403,
          entries: [
            {
              entry_id: 403,
              nickname: body.nickname,
              answers,
              step_times: times,
              points: expectedScore,
              step_points: swappedSteps,
              total_time_seconds: 15,
            },
          ],
        });
      }
      if (url.includes(`/api/guess/groups/${groupCode2}`)) {
        return mockJsonResponse(200, makeBoard(PACK_DAY.id, groupCode2));
      }
      return mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null });
    }) as unknown as typeof global.fetch;

    await act(async () => {
      root.render(
        <ChanceGame pack={PACK_DAY} packVersion="pv-b" initialGroupCode={groupCode2} />,
      );
    });
    await flushUi(10);
    await act(async () => {
      (host.querySelector('[data-testid="add-my-game-btn"]') as HTMLButtonElement).click();
    });
    await flushUi(10);

    expect(host.querySelector('[data-testid="save-error"]')?.textContent).toContain(DAILY_PACK_CHANGED_COPY);
    expect(host.querySelector('[data-testid="results-hero-summary"]')).toBeNull();
  });

  it("RECOMPUTED_ENTRY: refuses to adopt an unversioned board row into a versioned receipt, while still reusing a matching versioned row", async () => {
    const entry = makeCompletedEntry(PACK_DAY, "You");
    const answers = entry.guesses.map((g) => (typeof g === "number" ? g : 0));
    const expectedScore = totalPoints(PACK_DAY, entry);
    const trueSteps = PACK_DAY.steps.map((_, s) => stepScore(PACK_DAY, entry, s).points);
    const times = PACK_DAY.steps.map(() => 5);

    const runCase = async (
      groupCode: string,
      boardPackVersion: string | undefined,
      withOwnReceipt = false,
    ) => {
      localStorage.clear();
      saveBetCheckAnswer("no");
      if (withOwnReceipt) {
        saveSavedDailySubmission(PACK_DAY.id, {
          fingerprint: buildDailySubmissionFingerprint(answers, times, "pv-b"),
          groupCode,
          entryId: 501,
          nickname: "Player 5011",
          packVersion: "pv-b",
          ownerUid: null,
        });
      }
      const posts: Record<string, unknown>[] = [];
      saveGame({
        packId: PACK_DAY.id,
        packVersion: "pv-b",
        phase: "results",
        index: PACK_DAY.cards.length - 1,
        turn: 0,
        here: [entry],
        link: [],
      });
      window.history.replaceState({}, "", `/guess?group=${groupCode}&day=${PACK_DAY.id}`);
      global.fetch = jest.fn(async (url: string, init?: RequestInit) => {
        if (init?.method === "POST" && url.includes(`/groups/${groupCode}/entries`)) {
          const body = JSON.parse(String(init.body ?? "{}")) as Record<string, unknown>;
          posts.push(body);
          return mockJsonResponse(201, {
            ...makeBoard(PACK_DAY.id, groupCode),
            pack_version: "pv-b",
            entry_id: 502,
            entries: [
              {
                entry_id: 502,
                nickname: body.nickname,
                answers,
                step_times: times,
                points: expectedScore,
                step_points: trueSteps,
                total_time_seconds: 15,
              },
            ],
          });
        }
        if (url.includes(`/api/guess/groups/${groupCode}`)) {
          return mockJsonResponse(200, {
            ...makeBoard(PACK_DAY.id, groupCode),
            ...(boardPackVersion ? { pack_version: boardPackVersion } : {}),
            entries: [
              {
                entry_id: 501,
                nickname: "Player 5011",
                answers,
                step_times: times,
                points: expectedScore,
                step_points: trueSteps,
                total_time_seconds: 15,
              },
            ],
          });
        }
        return mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null });
      }) as unknown as typeof global.fetch;

      await act(async () => {
        root.render(
          <ChanceGame pack={PACK_DAY} packVersion="pv-b" initialGroupCode={groupCode} />,
        );
      });
      await flushUi(10);
      const addBtn = host.querySelector('[data-testid="add-my-game-btn"]') as HTMLButtonElement | null;
      if (withOwnReceipt) {
        // Explicit own receipt auto-recovers without showing Add or reposting.
        expect(addBtn).toBeNull();
      } else {
        expect(addBtn).not.toBeNull();
        await act(async () => {
          addBtn!.click();
        });
        await flushUi(10);
      }
      const receipt = loadSavedDailySubmission(PACK_DAY.id, buildDailySubmissionFingerprint(answers, times, "pv-b"));
      await act(async () => { root.unmount(); });
      root = createRoot(host);
      return { posts, receipt };
    };

    const unversioned = await runCase("grpunver544", undefined);
    expect(unversioned.posts).toHaveLength(1);
    expect(unversioned.receipt?.entryId).toBe(502);

    // Fresh guest with NO receipt must NOT adopt another player's matching versioned row.
    const freshGuestMatchingVersion = await runCase("grpverfresh544", "pv-b", false);
    expect(freshGuestMatchingVersion.posts).toHaveLength(1);
    expect(freshGuestMatchingVersion.receipt?.entryId).toBe(502);

    // Guest WITH an explicit own receipt still reuses matching versioned row without reposting.
    const matchingVersion = await runCase("grpver544", "pv-b", true);
    expect(matchingVersion.posts).toHaveLength(0);
    expect(matchingVersion.receipt?.entryId).toBe(501);
  });

  it("RENAME_AFTER_RESTART: rejects a late conflicting rename response and ignores a stale rename after unmount", async () => {
    const groupCode = "grpren544";
    const entry = makeCompletedEntry(PACK_DAY, "You");
    const answers = entry.guesses.map((g) => (typeof g === "number" ? g : 0));
    const expectedScore = totalPoints(PACK_DAY, entry);
    const trueSteps = PACK_DAY.steps.map((_, s) => stepScore(PACK_DAY, entry, s).points);
    const times = PACK_DAY.steps.map(() => 5);
    let resolvePatch: ((res: Response) => void) | null = null;

    saveGame({
      packId: PACK_DAY.id,
      packVersion: "pv-a",
      groupCode,
      joinedGroups: [groupCode],
      groupEntries: {
        [groupCode]: { entryId: 601, entryKey: "k-601", nickname: "Player 6011", answers },
      },
      boardEntryId: 601,
      boardEntryKey: "k-601",
      boardNickname: "Player 6011",
      phase: "results",
      index: PACK_DAY.cards.length - 1,
      turn: 0,
      here: [{ ...entry, entryId: 601 }],
      link: [],
    });
    window.history.replaceState({}, "", `/guess?group=${groupCode}&day=${PACK_DAY.id}`);

    global.fetch = jest.fn((url: string, init?: RequestInit) => {
      if (init?.method === "PATCH" && url.includes(`/entries/601`)) {
        return new Promise<Response>((resolve) => {
          resolvePatch = resolve;
        });
      }
      if (url.includes(`/api/guess/groups/${groupCode}`)) {
        return Promise.resolve(
          mockJsonResponse(200, {
            ...makeBoard(PACK_DAY.id, groupCode),
            pack_version: "pv-a",
            entries: [
              {
                entry_id: 601,
                nickname: "Player 6011",
                answers,
                step_times: times,
                points: expectedScore,
                step_points: trueSteps,
                total_time_seconds: 15,
              },
            ],
          }),
        );
      }
      return Promise.resolve(mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null }));
    }) as unknown as typeof global.fetch;

    await act(async () => {
      root.render(
        <ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupCode} />,
      );
    });
    await flushUi(10);

    const nameInput = host.querySelector('[data-testid="board-name-input"]') as HTMLInputElement;
    const saveNameBtn = host.querySelector('[data-testid="board-save-button"]') as HTMLButtonElement;
    expect(nameInput).not.toBeNull();
    expect(saveNameBtn).not.toBeNull();

    await act(async () => {
      setInputValue(nameInput, "Maya");
    });
    await flushUi(2);
    await act(async () => {
      saveNameBtn.click();
    });
    await flushUi(4);
    expect(resolvePatch).not.toBeNull();

    await act(async () => {
      resolvePatch!(
        mockJsonResponse(200, {
          ...makeBoard(PACK_DAY.id, groupCode),
          pack_version: "pv-b",
          entries: [
            {
              entry_id: 601,
              nickname: "Maya",
              answers,
              step_times: times,
              points: expectedScore,
              step_points: trueSteps,
              total_time_seconds: 15,
            },
          ],
        }),
      );
    });
    await flushUi(10);

    expect(loadLastPlayerName()).toBe("");
    expect(host.querySelector('[data-testid="save-error"]')?.textContent).toContain(DAILY_PACK_CHANGED_COPY);
    expect(host.querySelector('[data-testid="results-hero-summary"]')).toBeNull();
  });

  it("STEP_ARRAY_LENGTH: rejects truncated or extended step_points arrays on board adoption and 201", async () => {
    const entry = makeCompletedEntry(PACK_DAY, "You");
    const answers = entry.guesses.map((g) => (typeof g === "number" ? g : 0));
    const expectedScore = totalPoints(PACK_DAY, entry);
    const trueSteps = PACK_DAY.steps.map((_, s) => stepScore(PACK_DAY, entry, s).points);
    const times = PACK_DAY.steps.map(() => 5);
    const badArrays = [trueSteps.slice(0, -1), [...trueSteps, 0]];

    for (let i = 0; i < badArrays.length; i += 1) {
      const badSteps = badArrays[i];
      localStorage.clear();
      saveBetCheckAnswer("no");
      const groupCode = `grplen${i}544`;
      const posts: Record<string, unknown>[] = [];
      saveGame({
        packId: PACK_DAY.id,
        packVersion: "pv-b",
        phase: "results",
        index: PACK_DAY.cards.length - 1,
        turn: 0,
        here: [entry],
        link: [],
      });
      window.history.replaceState({}, "", `/guess?group=${groupCode}&day=${PACK_DAY.id}`);
      global.fetch = jest.fn(async (url: string, init?: RequestInit) => {
        if (init?.method === "POST" && url.includes(`/groups/${groupCode}/entries`)) {
          const body = JSON.parse(String(init.body ?? "{}")) as Record<string, unknown>;
          posts.push(body);
          return mockJsonResponse(201, {
            ...makeBoard(PACK_DAY.id, groupCode),
            pack_version: "pv-b",
            entry_id: 710 + i,
            entries: [
              {
                entry_id: 710 + i,
                nickname: body.nickname,
                answers,
                step_times: times,
                points: expectedScore,
                step_points: badSteps,
                total_time_seconds: 15,
              },
            ],
          });
        }
        if (url.includes(`/api/guess/groups/${groupCode}`)) {
          return mockJsonResponse(200, {
            ...makeBoard(PACK_DAY.id, groupCode),
            pack_version: "pv-b",
            entries: [
              {
                entry_id: 700 + i,
                nickname: "Player 7001",
                answers,
                step_times: times,
                points: expectedScore,
                step_points: badSteps,
                total_time_seconds: 15,
              },
            ],
          });
        }
        return mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null });
      }) as unknown as typeof global.fetch;

      await act(async () => {
        root.render(
          <ChanceGame pack={PACK_DAY} packVersion="pv-b" initialGroupCode={groupCode} />,
        );
      });
      await flushUi(10);
      await act(async () => {
        (host.querySelector('[data-testid="add-my-game-btn"]') as HTMLButtonElement).click();
      });
      await flushUi(10);

      expect(posts).toHaveLength(1);
      expect(host.querySelector('[data-testid="save-error"]')?.textContent).toContain(DAILY_PACK_CHANGED_COPY);
      expect(host.querySelector('[data-testid="results-hero-summary"]')).toBeNull();
      expect(loadSavedDailySubmission(PACK_DAY.id, buildDailySubmissionFingerprint(answers, times, "pv-b"))).toBeNull();

      await act(async () => { root.unmount(); });
      root = createRoot(host);
    }
  });

  it("RENAME_AFTER_BOARD_WARNING: ignores a matching PATCH arriving after a board GET conflict warning", async () => {
    const groupCode = "grprwarn544";
    const entry = makeCompletedEntry(PACK_DAY, "You");
    const answers = entry.guesses.map((g) => (typeof g === "number" ? g : 0));
    const expectedScore = totalPoints(PACK_DAY, entry);
    const trueSteps = PACK_DAY.steps.map((_, s) => stepScore(PACK_DAY, entry, s).points);
    const times = PACK_DAY.steps.map(() => 5);
    let resolveBoardGet: ((res: Response) => void) | null = null;
    let resolvePatch: ((res: Response) => void) | null = null;

    saveGame({
      packId: PACK_DAY.id,
      packVersion: "pv-a",
      groupCode,
      joinedGroups: [groupCode],
      groupEntries: {
        [groupCode]: { entryId: 801, entryKey: "k-801", nickname: "Player 8011", answers },
      },
      boardEntryId: 801,
      boardEntryKey: "k-801",
      boardNickname: "Player 8011",
      phase: "results",
      index: PACK_DAY.cards.length - 1,
      turn: 0,
      here: [{ ...entry, entryId: 801 }],
      link: [],
    });
    window.history.replaceState({}, "", `/guess?group=${groupCode}&day=${PACK_DAY.id}`);

    global.fetch = jest.fn((url: string, init?: RequestInit) => {
      if (init?.method === "PATCH" && url.includes(`/entries/801`)) {
        return new Promise<Response>((resolve) => {
          resolvePatch = resolve;
        });
      }
      if (url.includes(`/api/guess/groups/${groupCode}`)) {
        return new Promise<Response>((resolve) => {
          resolveBoardGet = resolve;
        });
      }
      return Promise.resolve(mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null }));
    }) as unknown as typeof global.fetch;

    await act(async () => {
      root.render(
        <ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupCode} />,
      );
    });
    await flushUi(6);
    expect(resolveBoardGet).not.toBeNull();

    const nameInput = host.querySelector('[data-testid="board-name-input"]') as HTMLInputElement;
    const saveNameBtn = host.querySelector('[data-testid="board-save-button"]') as HTMLButtonElement;
    await act(async () => {
      setInputValue(nameInput, "Devon");
    });
    await flushUi(2);
    await act(async () => {
      saveNameBtn.click();
    });
    await flushUi(4);
    expect(resolvePatch).not.toBeNull();

    // Board GET returns conflicting version FIRST -> triggers warning and invalidates in-flight rename.
    await act(async () => {
      resolveBoardGet!(
        mockJsonResponse(200, {
          ...makeBoard(PACK_DAY.id, groupCode),
          pack_version: "pv-b",
          entries: [
            {
              entry_id: 801,
              nickname: "Player 8011",
              answers,
              step_times: times,
              points: expectedScore,
              step_points: trueSteps,
              total_time_seconds: 15,
            },
          ],
        }),
      );
    });
    await flushUi(6);

    // Matching PATCH resolves AFTER warning -> must NOT save name or hide warning.
    await act(async () => {
      resolvePatch!(
        mockJsonResponse(200, {
          ...makeBoard(PACK_DAY.id, groupCode),
          pack_version: "pv-a",
          entries: [
            {
              entry_id: 801,
              nickname: "Devon",
              answers,
              step_times: times,
              points: expectedScore,
              step_points: trueSteps,
              total_time_seconds: 15,
            },
          ],
        }),
      );
    });
    await flushUi(8);

    expect(loadLastPlayerName()).toBe("");
    expect(host.querySelector('[data-testid="save-error"]')?.textContent).toContain(DAILY_PACK_CHANGED_COPY);
    expect(host.querySelector('[data-testid="results-hero-summary"]')).toBeNull();
  });

  it("NEXT_TURN_AFTER_409 & SHARE_AFTER_409: hides hero, share, and next-turn controls on 409 daily_pack_changed", async () => {
    const groupCode = "grp409hide544";
    saveGame({
      packId: PACK_DAY.id,
      packVersion: "pv-a",
      phase: "results",
      index: PACK_DAY.cards.length - 1,
      turn: 0,
      here: [makeCompletedEntry(PACK_DAY, "You")],
      link: [],
    });
    window.history.replaceState({}, "", `/guess?group=${groupCode}&day=${PACK_DAY.id}`);

    global.fetch = jest.fn(async (url: string, init?: RequestInit) => {
      if (init?.method === "POST" && url.includes(`/groups/${groupCode}/entries`)) {
        return mockJsonResponse(409, {
          detail: { reason: "daily_pack_changed", day: PACK_DAY.id, message: "Updated." },
        });
      }
      if (url.includes(`/api/guess/groups/${groupCode}`)) {
        return mockJsonResponse(200, makeBoard(PACK_DAY.id, groupCode));
      }
      return mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null });
    }) as unknown as typeof global.fetch;

    await act(async () => {
      root.render(
        <ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupCode} />,
      );
    });
    await flushUi(10);
    await act(async () => {
      (host.querySelector('[data-testid="add-my-game-btn"]') as HTMLButtonElement).click();
    });
    await flushUi(10);

    expect(host.querySelector('[data-testid="save-error"]')?.textContent).toContain(DAILY_PACK_CHANGED_COPY);
    expect(host.querySelector('[data-testid="save-pack-changed-restart"]')).not.toBeNull();
    expect(host.querySelector('[data-testid="results-hero-summary"]')).toBeNull();
    expect(host.querySelector('[data-testid="share"]')).toBeNull();
    expect(host.querySelector('[data-testid="play-again"]')).toBeNull();
  });

  it("HOLD_MATCHING_PATCH_THEN_SKIP_THEN_RELEASE: Skip invalidates held PATCH so share fires once", async () => {
    const groupCode = "grpskip544";
    const entry = makeCompletedEntry(PACK_DAY, "You");
    const answers = entry.guesses.map((g) => (typeof g === "number" ? g : 0));
    const expectedScore = totalPoints(PACK_DAY, entry);
    const trueSteps = PACK_DAY.steps.map((_, s) => stepScore(PACK_DAY, entry, s).points);
    const times = PACK_DAY.steps.map(() => 5);
    const origShare = navigator.share;
    const shareMock = jest.fn(async () => {});
    Object.defineProperty(navigator, "share", { value: shareMock, configurable: true });

    let resolvePatch: ((res: Response) => void) | null = null;
    saveGame({
      packId: PACK_DAY.id,
      packVersion: "pv-a",
      groupCode,
      joinedGroups: [groupCode],
      groupEntries: {
        [groupCode]: { entryId: 901, entryKey: "k-901", nickname: "Player 9011", answers },
      },
      boardEntryId: 901,
      boardEntryKey: "k-901",
      boardNickname: "Player 9011",
      phase: "results",
      index: PACK_DAY.cards.length - 1,
      turn: 0,
      here: [{ ...entry, entryId: 901 }],
      link: [],
    });
    window.history.replaceState({}, "", `/guess?group=${groupCode}&day=${PACK_DAY.id}`);

    global.fetch = jest.fn((url: string, init?: RequestInit) => {
      if (init?.method === "PATCH" && url.includes(`/entries/901`)) {
        return new Promise<Response>((resolve) => {
          resolvePatch = resolve;
        });
      }
      if (url.includes(`/api/guess/groups/${groupCode}`)) {
        return Promise.resolve(
          mockJsonResponse(200, {
            ...makeBoard(PACK_DAY.id, groupCode),
            pack_version: "pv-a",
            entries: [
              {
                entry_id: 901,
                nickname: "Player 9011",
                answers,
                step_times: times,
                points: expectedScore,
                step_points: trueSteps,
                total_time_seconds: 15,
              },
            ],
          }),
        );
      }
      return Promise.resolve(mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null }));
    }) as unknown as typeof global.fetch;

    try {
      await act(async () => {
        root.render(
          <ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupCode} />,
        );
      });
      await flushUi(10);

      const all15Btn = host.querySelector('[data-testid="share-mode-all15"]') as HTMLButtonElement | null;
      if (all15Btn) await act(async () => { all15Btn.click(); });
      const shareBtn = host.querySelector('[data-testid="share-panel"] button') as HTMLButtonElement | null;
      expect(shareBtn).not.toBeNull();
      await act(async () => {
        shareBtn!.click();
      });
      await flushUi(4);

      const input = host.querySelector('[data-testid="send-name-input"]') as HTMLInputElement;
      const saveSendBtn = host.querySelector('[data-testid="send-name-save"]') as HTMLButtonElement;
      const skipBtn = host.querySelector('[data-testid="send-name-skip"]') as HTMLButtonElement;
      await act(async () => {
        setInputValue(input, "Maya");
      });
      await flushUi(2);
      await act(async () => {
        saveSendBtn.click();
      });
      await flushUi(4);
      expect(resolvePatch).not.toBeNull();

      await act(async () => {
        skipBtn.click();
      });
      await flushUi(6);
      expect(shareMock).toHaveBeenCalledTimes(1);

      await act(async () => {
        resolvePatch!(
          mockJsonResponse(200, {
            ...makeBoard(PACK_DAY.id, groupCode),
            pack_version: "pv-a",
            entries: [
              {
                entry_id: 901,
                nickname: "Maya",
                answers,
                step_times: times,
                points: expectedScore,
                step_points: trueSteps,
                total_time_seconds: 15,
              },
            ],
          }),
        );
      });
      await flushUi(8);

      expect(shareMock).toHaveBeenCalledTimes(1);
      expect(loadLastPlayerName()).toBe("");
    } finally {
      Object.defineProperty(navigator, "share", { value: origShare, configurable: true });
    }
  });

  it("PUBLIC_SELF_DRIFT: triggers pack_changed when public board me row disagrees on points or step_points during group 503", async () => {
    const entry = makeCompletedEntry(PACK_DAY, "Maya");
    const answers = entry.guesses.map((g) => (typeof g === "number" ? g : 0));
    const expectedScore = totalPoints(PACK_DAY, entry);
    const trueSteps = PACK_DAY.steps.map((_, s) => stepScore(PACK_DAY, entry, s).points);
    const swappedSteps = [...trueSteps];
    if (swappedSteps[0] !== swappedSteps[1]) {
      [swappedSteps[0], swappedSteps[1]] = [swappedSteps[1], swappedSteps[0]];
    } else {
      swappedSteps[0] += 5;
      swappedSteps[1] -= 5;
    }

    const cases = [
      { label: "different total points", points: expectedScore + 11, step_points: trueSteps },
      { label: "equal total swapped steps", points: expectedScore, step_points: swappedSteps },
    ];

    for (let i = 0; i < cases.length; i += 1) {
      const tc = cases[i];
      localStorage.clear();
      saveBetCheckAnswer("no");
      const groupCode = `grppub${i}544`;
      saveGame({
        packId: PACK_DAY.id,
        packVersion: "pv-a",
        groupCode,
        joinedGroups: [groupCode],
        groupEntries: {
          [groupCode]: { entryId: 950 + i, entryKey: "k-950", nickname: "Maya", answers },
        },
        boardEntryId: 950 + i,
        boardEntryKey: "k-950",
        boardNickname: "Maya",
        phase: "results",
        index: PACK_DAY.cards.length - 1,
        turn: 0,
        here: [{ ...entry, entryId: 950 + i }],
        link: [],
      });
      window.history.replaceState({}, "", `/guess?group=${groupCode}&day=${PACK_DAY.id}`);

      global.fetch = jest.fn(async (url: string) => {
        if (url.includes(`/api/guess/groups/${groupCode}`)) {
          return mockJsonResponse(503, { detail: "Unavailable" });
        }
        if (url.includes("/api/guess/board")) {
          const meRow = {
            entry_id: 950 + i,
            rank: 1,
            nickname: "Maya",
            points: tc.points,
            step_points: tc.step_points,
            step_labels: PACK_DAY.steps.map((s) => s.name),
            total_time_seconds: 15,
          };
          return mockJsonResponse(200, {
            day: PACK_DAY.id,
            edition_code: PACK_DAY.code,
            steps: PACK_DAY.steps.map((s) => ({ name: s.name })),
            total_count: 1,
            page: 1,
            page_size: 20,
            total_pages: 1,
            entries: [meRow],
            me: meRow,
          });
        }
        return mockJsonResponse(200, { entries: [] });
      }) as unknown as typeof global.fetch;

      await act(async () => {
        root.render(
          <ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupCode} />,
        );
      });
      await flushUi(10);

      expect(host.querySelector('[data-testid="save-error"]')?.textContent).toContain(DAILY_PACK_CHANGED_COPY);
      expect(host.querySelector('[data-testid="results-hero-summary"]')).toBeNull();
      expect(host.querySelector('[data-testid="share"]')).toBeNull();

      await act(async () => { root.unmount(); });
      root = createRoot(host);
    }
  });

  it("NICKNAME_COLLISION & AUTO_JOIN_WITHOUT_ADD: never borrows another player's entry_id or auto-joins on nickname match", async () => {
    const groupCode = "grpcolnm544";
    const entry = makeCompletedEntry(PACK_DAY, "Maya");
    const answers = entry.guesses.map((g) => (typeof g === "number" ? g : 0));
    const expectedScore = totalPoints(PACK_DAY, entry);
    const trueSteps = PACK_DAY.steps.map((_, s) => stepScore(PACK_DAY, entry, s).points);
    const otherTimes = PACK_DAY.steps.map(() => 9);
    const publicBoardUrls: string[] = [];

    // Case 1: different answers/points under same nickname -> no borrowed entry_id, no false warning, Add stays visible.
    saveGame({
      packId: PACK_DAY.id,
      packVersion: "pv-a",
      phase: "results",
      index: PACK_DAY.cards.length - 1,
      turn: 0,
      here: [entry],
      link: [],
    });
    window.history.replaceState({}, "", `/guess?group=${groupCode}&day=${PACK_DAY.id}`);

    global.fetch = jest.fn(async (url: string) => {
      if (url.includes(`/api/guess/groups/${groupCode}`)) {
        return mockJsonResponse(200, {
          ...makeBoard(PACK_DAY.id, groupCode),
          pack_version: "pv-a",
          entries: [
            {
              entry_id: 999,
              nickname: "Maya",
              answers: answers.map((v, idx) => (idx === 0 ? v + 1 : v)),
              step_times: otherTimes,
              points: expectedScore + 5,
              step_points: trueSteps,
              total_time_seconds: 27,
            },
          ],
        });
      }
      if (url.includes("/api/guess/board")) {
        publicBoardUrls.push(url);
        return mockJsonResponse(200, {
          day: PACK_DAY.id,
          edition_code: PACK_DAY.code,
          steps: PACK_DAY.steps.map((s) => ({ name: s.name })),
          total_count: 1,
          page: 1,
          page_size: 20,
          total_pages: 1,
          entries: [
            {
              entry_id: 999,
              rank: 1,
              nickname: "Maya",
              points: expectedScore + 5,
              step_points: trueSteps,
              step_labels: PACK_DAY.steps.map((s) => s.name),
              total_time_seconds: 27,
            },
          ],
          me: null,
        });
      }
      return mockJsonResponse(200, { entries: [] });
    }) as unknown as typeof global.fetch;

    await act(async () => {
      root.render(
        <ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupCode} />,
      );
    });
    await flushUi(10);

    expect(publicBoardUrls.some((u) => u.includes("entry_id=999"))).toBe(false);
    expect(host.querySelector('[data-testid="save-error"]')).toBeNull();
    expect(host.querySelector('[data-testid="add-my-game-btn"]')).not.toBeNull();
    const all15Btn = host.querySelector('[data-testid="share-mode-all15"]') as HTMLButtonElement | null;
    if (all15Btn) await act(async () => { all15Btn.click(); });
    const copyInput = host.querySelector('[data-testid="share-panel"] input') as HTMLInputElement | null;
    if (copyInput) {
      expect(copyInput.value).not.toContain("e=999");
    }

    // Case 2: identical guesses but different step_times under same nickname -> Add stays visible (not auto-joined).
    await act(async () => { root.unmount(); });
    root = createRoot(host);
    localStorage.clear();
    saveBetCheckAnswer("no");
    const groupCode2 = "grpautotm544";
    saveGame({
      packId: PACK_DAY.id,
      packVersion: "pv-a",
      phase: "results",
      index: PACK_DAY.cards.length - 1,
      turn: 0,
      here: [entry],
      link: [],
    });
    window.history.replaceState({}, "", `/guess?group=${groupCode2}&day=${PACK_DAY.id}`);
    global.fetch = jest.fn(async (url: string) => {
      if (url.includes(`/api/guess/groups/${groupCode2}`)) {
        return mockJsonResponse(200, {
          ...makeBoard(PACK_DAY.id, groupCode2),
          pack_version: "pv-a",
          entries: [
            {
              entry_id: 998,
              nickname: "Maya",
              answers,
              step_times: otherTimes,
              points: expectedScore,
              step_points: trueSteps,
              total_time_seconds: 27,
            },
          ],
        });
      }
      return mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null });
    }) as unknown as typeof global.fetch;

    await act(async () => {
      root.render(
        <ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupCode2} />,
      );
    });
    await flushUi(10);

    expect(host.querySelector('[data-testid="add-my-game-btn"]')).not.toBeNull();
  });

  it("UNVERSIONED_RESTORE_PUBLIC_SELF: catches public board me mismatch during group 503 even when saved game omitted packVersion", async () => {
    const groupCode = "grpunvpub544";
    const entry = makeCompletedEntry(PACK_DAY, "Maya");
    const answers = entry.guesses.map((g) => (typeof g === "number" ? g : 0));
    const expectedScore = totalPoints(PACK_DAY, entry);
    const trueSteps = PACK_DAY.steps.map((_, s) => stepScore(PACK_DAY, entry, s).points);

    saveGame({
      packId: PACK_DAY.id,
      groupCode,
      joinedGroups: [groupCode],
      groupEntries: {
        [groupCode]: { entryId: 960, entryKey: "k-960", nickname: "Maya", answers },
      },
      boardEntryId: 960,
      boardEntryKey: "k-960",
      boardNickname: "Maya",
      phase: "results",
      index: PACK_DAY.cards.length - 1,
      turn: 0,
      here: [{ ...entry, entryId: 960 }],
      link: [],
    });
    window.history.replaceState({}, "", `/guess?group=${groupCode}&day=${PACK_DAY.id}`);

    global.fetch = jest.fn(async (url: string) => {
      if (url.includes(`/api/guess/groups/${groupCode}`)) {
        return mockJsonResponse(503, { detail: "Unavailable" });
      }
      if (url.includes("/api/guess/board")) {
        const meRow = {
          entry_id: 960,
          rank: 1,
          nickname: "Maya",
          points: expectedScore + 8,
          step_points: trueSteps,
          step_labels: PACK_DAY.steps.map((s) => s.name),
          total_time_seconds: 15,
        };
        return mockJsonResponse(200, {
          day: PACK_DAY.id,
          edition_code: PACK_DAY.code,
          steps: PACK_DAY.steps.map((s) => ({ name: s.name })),
          total_count: 1,
          page: 1,
          page_size: 20,
          total_pages: 1,
          entries: [meRow],
          me: meRow,
        });
      }
      return mockJsonResponse(200, { entries: [] });
    }) as unknown as typeof global.fetch;

    await act(async () => {
      root.render(
        <ChanceGame pack={PACK_DAY} packVersion="pv-b" initialGroupCode={groupCode} />,
      );
    });
    await flushUi(10);

    expect(host.querySelector('[data-testid="save-error"]')?.textContent).toContain(DAILY_PACK_CHANGED_COPY);
    expect(host.querySelector('[data-testid="results-hero-summary"]')).toBeNull();
    expect(host.querySelector('[data-testid="share"]')).toBeNull();
  });

  it("INCOMPLETE_ACCOUNT_RESTORE: refuses signed-in account restore when answers are missing, empty, or truncated", async () => {
    const entry = makeCompletedEntry(PACK_DAY, "Maya");
    const syncPayload = buildDailySyncPayload(PACK_DAY, entry, {
      editionCode: PACK_DAY.code,
      packVersion: "pv-a",
      source: "live",
    });

    const badAnswersCases: Array<{ label: string; answers: unknown }> = [
      { label: "missing", answers: undefined },
      { label: "empty", answers: [] },
      { label: "truncated", answers: syncPayload.answers.slice(0, 2) },
    ];

    for (const tc of badAnswersCases) {
      localStorage.clear();
      saveBetCheckAnswer("no");
      mockAuthState = {
        user: { uid: "u-544-inc", email: null, displayName: null },
        isLoading: false,
        isAuthenticated: true,
        isAuthAvailable: true,
        authError: null,
        signInWithGoogle: jest.fn(),
        signInWithApple: jest.fn(),
        signOut: jest.fn(),
        getToken: jest.fn(async () => "tok-544-inc"),
      };
      const posts: string[] = [];
      global.fetch = jest.fn(async (url: string, init?: RequestInit) => {
        if (init?.method === "POST") posts.push(url);
        if (url.includes("/api/guess/me/games")) {
          const dailyGame: Record<string, unknown> = {
            id: 19,
            game_kind: "daily",
            day_pt: PACK_DAY.id,
            client_game_id: `web-daily-${PACK_DAY.id}`,
            edition_code: PACK_DAY.code,
            board_entry_id: null,
            score: syncPayload.score,
            correct_count: syncPayload.correct_count,
            cards_count: syncPayload.cards_count,
            avg_miss: syncPayload.avg_miss,
            step_times: syncPayload.step_times,
            meta_json: { source: "live", pack_version: "pv-a" },
            completed_at: "2020-05-12T12:00:00Z",
          };
          if (tc.answers !== undefined) {
            dailyGame.answers = tc.answers;
          }
          return mockJsonResponse(200, {
            day_pt: PACK_DAY.id,
            daily_played: true,
            daily_game: dailyGame,
            games: [],
            daily_days_played: 1,
            daily_streak: 1,
          });
        }
        return mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null });
      }) as unknown as typeof global.fetch;

      await act(async () => {
        root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" />);
      });
      await flushUi(10);

      expect(host.querySelector('[data-testid="results"]')).toBeNull();
      expect(host.querySelector('[data-testid="start-button"]')).not.toBeNull();
      expect(posts).toHaveLength(0);

      await act(async () => { root.unmount(); });
      root = createRoot(host);
    }
  });

  it("ADD_WITHOUT_POST & PRIOR_GROUP_ID_AUTO_JOIN: posts on identical guesses with different times and never matches a different entry_id by nickname", async () => {
    const entry = makeCompletedEntry(PACK_DAY, "Maya");
    const answers = entry.guesses.map((g) => (typeof g === "number" ? g : 0));
    const expectedScore = totalPoints(PACK_DAY, entry);
    const trueSteps = PACK_DAY.steps.map((_, s) => stepScore(PACK_DAY, entry, s).points);
    const otherTimes = PACK_DAY.steps.map(() => 9);

    // Case 1: tapping Add for named local player with identical guesses and different times MUST POST.
    const groupCode1 = "grpaddtm544";
    const posts1: Record<string, unknown>[] = [];
    saveGame({
      packId: PACK_DAY.id,
      packVersion: "pv-a",
      phase: "results",
      index: PACK_DAY.cards.length - 1,
      turn: 0,
      here: [entry],
      link: [],
    });
    window.history.replaceState({}, "", `/guess?group=${groupCode1}&day=${PACK_DAY.id}`);
    global.fetch = jest.fn(async (url: string, init?: RequestInit) => {
      if (init?.method === "POST" && url.includes(`/groups/${groupCode1}/entries`)) {
        const body = JSON.parse(String(init.body ?? "{}")) as Record<string, unknown>;
        posts1.push(body);
        return mockJsonResponse(409, {
          detail: "That name is already on this board. Pick another name.",
        });
      }
      if (url.includes(`/api/guess/groups/${groupCode1}`)) {
        return mockJsonResponse(200, {
          ...makeBoard(PACK_DAY.id, groupCode1),
          pack_version: "pv-a",
          entries: [
            {
              entry_id: 881,
              nickname: "Maya",
              answers,
              step_times: otherTimes,
              points: expectedScore,
              step_points: trueSteps,
              total_time_seconds: 27,
            },
          ],
        });
      }
      return mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null });
    }) as unknown as typeof global.fetch;

    await act(async () => {
      root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupCode1} />);
    });
    await flushUi(10);
    const addBtn = host.querySelector('[data-testid="add-my-game-btn"]') as HTMLButtonElement | null;
    expect(addBtn).not.toBeNull();
    await act(async () => {
      addBtn!.click();
    });
    await flushUi(10);
    expect(posts1).toHaveLength(1);

    // Case 2: prior entry_id from earlier group must NOT auto-join a different row ID on a new group invite.
    await act(async () => { root.unmount(); });
    root = createRoot(host);
    localStorage.clear();
    saveBetCheckAnswer("no");
    const groupCode2 = "grppriorid544";
    saveGame({
      packId: PACK_DAY.id,
      packVersion: "pv-a",
      groupCode: "grpold544",
      joinedGroups: ["grpold544"],
      groupEntries: {
        grpold544: { entryId: 777, entryKey: "k-777", nickname: "Maya", answers },
      },
      boardEntryId: 777,
      boardNickname: "Maya",
      phase: "results",
      index: PACK_DAY.cards.length - 1,
      turn: 0,
      here: [{ ...entry, entryId: 777 }],
      link: [],
    });
    window.history.replaceState({}, "", `/guess?group=${groupCode2}&day=${PACK_DAY.id}`);
    global.fetch = jest.fn(async (url: string) => {
      if (url.includes(`/api/guess/groups/${groupCode2}`)) {
        return mockJsonResponse(200, {
          ...makeBoard(PACK_DAY.id, groupCode2),
          pack_version: "pv-a",
          entries: [
            {
              entry_id: 888,
              nickname: "Maya",
              answers,
              step_times: otherTimes,
              points: expectedScore,
              step_points: trueSteps,
              total_time_seconds: 27,
            },
          ],
        });
      }
      return mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null });
    }) as unknown as typeof global.fetch;

    await act(async () => {
      root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupCode2} />);
    });
    await flushUi(10);
    expect(host.querySelector('[data-testid="add-my-game-btn"]')).not.toBeNull();
  });

  it("ACCOUNT_ID_DRIFT & NULL_RESTORE: refuses swapped card_id order or invalid option hydrated to null", async () => {
    const entry = makeCompletedEntry(PACK_DAY, "Maya");
    const syncPayload = buildDailySyncPayload(PACK_DAY, entry, {
      editionCode: PACK_DAY.code,
      packVersion: "pv-a",
      source: "live",
    });

    // Swapped card_id at positions 0 and 1.
    const swappedIds = syncPayload.answers.map((ans) => ({ ...ans }));
    [swappedIds[0].card_id, swappedIds[1].card_id] = [swappedIds[1].card_id, swappedIds[0].card_id];

    // Invalid option on a non-slider card (value 99 out of bounds -> hydrates to null).
    const invalidChoiceIdx = PACK_DAY.cards.findIndex((c) => c.kind === "side" || c.kind === "four" || c.kind === "versus" || c.kind === "leader");
    const nullAnswers = syncPayload.answers.map((ans, idx) =>
      idx === invalidChoiceIdx ? { ...ans, guess_value: 99, points: 0 } : { ...ans },
    );

    const cases = [
      { label: "swapped card_id", answers: swappedIds },
      ...(invalidChoiceIdx >= 0 ? [{ label: "invalid option -> null", answers: nullAnswers }] : []),
    ];

    for (const tc of cases) {
      localStorage.clear();
      saveBetCheckAnswer("no");
      mockAuthState = {
        user: { uid: "u-544-id", email: null, displayName: null },
        isLoading: false,
        isAuthenticated: true,
        isAuthAvailable: true,
        authError: null,
        signInWithGoogle: jest.fn(),
        signInWithApple: jest.fn(),
        signOut: jest.fn(),
        getToken: jest.fn(async () => "tok-544-id"),
      };
      global.fetch = jest.fn(async (url: string) => {
        if (url.includes("/api/guess/me/games")) {
          return mockJsonResponse(200, {
            day_pt: PACK_DAY.id,
            daily_played: true,
            daily_game: {
              id: 21,
              game_kind: "daily",
              day_pt: PACK_DAY.id,
              client_game_id: `web-daily-${PACK_DAY.id}`,
              edition_code: PACK_DAY.code,
              board_entry_id: null,
              score: syncPayload.score,
              correct_count: syncPayload.correct_count,
              cards_count: syncPayload.cards_count,
              avg_miss: syncPayload.avg_miss,
              step_times: syncPayload.step_times,
              meta_json: { source: "live", pack_version: "pv-a" },
              completed_at: "2020-05-12T12:00:00Z",
              answers: tc.answers,
            },
            games: [],
            daily_days_played: 1,
            daily_streak: 1,
          });
        }
        return mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null });
      }) as unknown as typeof global.fetch;

      await act(async () => {
        root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" />);
      });
      await flushUi(10);

      expect(host.querySelector('[data-testid="results"]')).toBeNull();
      expect(host.querySelector('[data-testid="start-button"]')).not.toBeNull();

      await act(async () => { root.unmount(); });
      root = createRoot(host);
    }
  });

  it("UNOWNED_YOU_BADGE & FALSE_RESTART_AFTER_NAME_REFUSAL: never absorbs another player's row by guesses before Add or after 422", async () => {
    const entry = makeCompletedEntry(PACK_DAY, "You");
    const answers = entry.guesses.map((g) => (typeof g === "number" ? g : 0));
    const expectedScore = totalPoints(PACK_DAY, entry);
    const trueSteps = PACK_DAY.steps.map((_, s) => stepScore(PACK_DAY, entry, s).points);
    const otherTimes = PACK_DAY.steps.map(() => 9);

    // Case 1: unnamed before Add -> other player's row with same guesses & different times must NOT be queried or marked You.
    const groupCode1 = "grpbadge544";
    const publicUrls1: string[] = [];
    saveGame({
      packId: PACK_DAY.id,
      packVersion: "pv-a",
      phase: "results",
      index: PACK_DAY.cards.length - 1,
      turn: 0,
      here: [entry],
      link: [],
    });
    window.history.replaceState({}, "", `/guess?group=${groupCode1}&day=${PACK_DAY.id}`);
    global.fetch = jest.fn(async (url: string) => {
      if (url.includes(`/api/guess/groups/${groupCode1}`)) {
        return mockJsonResponse(200, {
          ...makeBoard(PACK_DAY.id, groupCode1),
          pack_version: "pv-a",
          entries: [
            {
              entry_id: 991,
              nickname: "Devon",
              answers,
              step_times: otherTimes,
              points: expectedScore,
              step_points: trueSteps,
              total_time_seconds: 27,
            },
          ],
        });
      }
      if (url.includes("/api/guess/board")) {
        publicUrls1.push(url);
        return mockJsonResponse(200, {
          day: PACK_DAY.id,
          edition_code: PACK_DAY.code,
          steps: PACK_DAY.steps.map((s) => ({ name: s.name })),
          total_count: 1,
          page: 1,
          page_size: 20,
          total_pages: 1,
          entries: [
            {
              entry_id: 991,
              rank: 1,
              nickname: "Devon",
              points: expectedScore + 5,
              step_points: trueSteps,
              step_labels: PACK_DAY.steps.map((s) => s.name),
              total_time_seconds: 27,
            },
          ],
          me: null,
        });
      }
      return mockJsonResponse(200, { entries: [] });
    }) as unknown as typeof global.fetch;

    await act(async () => {
      root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupCode1} />);
    });
    await flushUi(10);

    expect(publicUrls1.some((u) => u.includes("entry_id=991"))).toBe(false);
    expect(host.querySelector('[data-testid="save-error"]')).toBeNull();
    expect(host.querySelector('[data-testid="add-my-game-btn"]')).not.toBeNull();

    // Case 2: named player gets 422 nickname_refused (falling back to "You") -> keeps correction UI and does NOT falsely restart.
    await act(async () => { root.unmount(); });
    root = createRoot(host);
    localStorage.clear();
    saveBetCheckAnswer("no");
    const groupCode2 = "grpref544";
    const namedEntry = makeCompletedEntry(PACK_DAY, "Badname");
    saveGame({
      packId: PACK_DAY.id,
      packVersion: "pv-a",
      phase: "results",
      index: PACK_DAY.cards.length - 1,
      turn: 0,
      here: [namedEntry],
      link: [],
    });
    window.history.replaceState({}, "", `/guess?group=${groupCode2}&day=${PACK_DAY.id}`);
    global.fetch = jest.fn(async (url: string, init?: RequestInit) => {
      if (init?.method === "POST" && url.includes(`/groups/${groupCode2}/entries`)) {
        return mockJsonResponse(422, { detail: "Pick another name.", reason: "nickname_refused" });
      }
      if (url.includes(`/api/guess/groups/${groupCode2}`)) {
        return mockJsonResponse(200, {
          ...makeBoard(PACK_DAY.id, groupCode2),
          pack_version: "pv-a",
          entries: [
            {
              entry_id: 992,
              nickname: "Devon",
              answers,
              step_times: otherTimes,
              points: expectedScore,
              step_points: trueSteps,
              total_time_seconds: 27,
            },
          ],
        });
      }
      if (url.includes("/api/guess/board")) {
        const meRow = {
          entry_id: 992,
          rank: 1,
          nickname: "Devon",
          points: expectedScore + 5,
          step_points: trueSteps,
          step_labels: PACK_DAY.steps.map((s) => s.name),
          total_time_seconds: 27,
        };
        return mockJsonResponse(200, {
          day: PACK_DAY.id,
          edition_code: PACK_DAY.code,
          steps: PACK_DAY.steps.map((s) => ({ name: s.name })),
          total_count: 1,
          page: 1,
          page_size: 20,
          total_pages: 1,
          entries: [meRow],
          me: meRow,
        });
      }
      return mockJsonResponse(200, { entries: [] });
    }) as unknown as typeof global.fetch;

    await act(async () => {
      root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupCode2} />);
    });
    await flushUi(10);
    await act(async () => {
      (host.querySelector('[data-testid="add-my-game-btn"]') as HTMLButtonElement).click();
    });
    await flushUi(10);

    expect(host.querySelector('[data-testid="conflict-name-input"]')).not.toBeNull();
    expect(host.querySelector('[data-testid="save-pack-changed-restart"]')).toBeNull();
  });

  it("ACCOUNT_WRONG_YOU: does not claim another player's row on account restore when step_times differ", async () => {
    const groupCode = "grpacct544";
    const entry = makeCompletedEntry(PACK_DAY, "You");
    const answers = entry.guesses.map((g) => (typeof g === "number" ? g : 0));
    const expectedScore = totalPoints(PACK_DAY, entry);
    const trueSteps = PACK_DAY.steps.map((_, s) => stepScore(PACK_DAY, entry, s).points);
    const syncPayload = buildDailySyncPayload(PACK_DAY, entry, {
      editionCode: PACK_DAY.code,
      packVersion: "pv-a",
      source: "live",
    });
    const otherTimes = PACK_DAY.steps.map(() => 9);
    const publicUrls: string[] = [];

    mockAuthState = {
      user: { uid: "u-544-acct", email: null, displayName: null },
      isLoading: false,
      isAuthenticated: true,
      isAuthAvailable: true,
      authError: null,
      signInWithGoogle: jest.fn(),
      signInWithApple: jest.fn(),
      signOut: jest.fn(),
      getToken: jest.fn(async () => "tok-544-acct"),
    };
    window.history.replaceState({}, "", `/guess?group=${groupCode}&day=${PACK_DAY.id}`);

    global.fetch = jest.fn(async (url: string) => {
      if (url.includes("/api/guess/me/games")) {
        return mockJsonResponse(200, {
          day_pt: PACK_DAY.id,
          daily_played: true,
          daily_game: {
            id: 42,
            game_kind: "daily",
            day_pt: PACK_DAY.id,
            client_game_id: `web-daily-${PACK_DAY.id}`,
            edition_code: PACK_DAY.code,
            board_entry_id: null,
            score: syncPayload.score,
            correct_count: syncPayload.correct_count,
            cards_count: syncPayload.cards_count,
            avg_miss: syncPayload.avg_miss,
            step_times: PACK_DAY.steps.map(() => 5),
            meta_json: { source: "live", pack_version: "pv-a" },
            completed_at: "2020-05-12T12:00:00Z",
            answers: syncPayload.answers,
          },
          games: [],
          daily_days_played: 1,
          daily_streak: 1,
        });
      }
      if (url.includes(`/api/guess/groups/${groupCode}`)) {
        return mockJsonResponse(200, {
          ...makeBoard(PACK_DAY.id, groupCode),
          pack_version: "pv-a",
          entries: [
            {
              entry_id: 981,
              nickname: "Devon",
              answers,
              step_times: otherTimes,
              points: expectedScore,
              step_points: trueSteps,
              total_time_seconds: 27,
            },
          ],
        });
      }
      if (url.includes("/api/guess/board")) {
        publicUrls.push(url);
        return mockJsonResponse(200, {
          day: PACK_DAY.id,
          edition_code: PACK_DAY.code,
          steps: PACK_DAY.steps.map((s) => ({ name: s.name })),
          total_count: 1,
          page: 1,
          page_size: 20,
          total_pages: 1,
          entries: [
            {
              entry_id: 981,
              rank: 1,
              nickname: "Devon",
              points: expectedScore + 5,
              step_points: trueSteps,
              step_labels: PACK_DAY.steps.map((s) => s.name),
              total_time_seconds: 27,
            },
          ],
          me: null,
        });
      }
      return mockJsonResponse(200, { entries: [] });
    }) as unknown as typeof global.fetch;

    await act(async () => {
      root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupCode} />);
    });
    await flushUi(10);

    expect(publicUrls.some((u) => u.includes("entry_id=981"))).toBe(false);
    expect(host.querySelector('[data-testid="save-pack-changed-restart"]')).toBeNull();
    expect(host.querySelector('[data-testid="save-error"]')).toBeNull();
    expect(host.querySelector('[data-testid="results-hero-summary"]')).not.toBeNull();
  });

  it("ALIAS_READBACK_REGRESSION: checks canonical alias res.me returned for requested entry_id", async () => {
    const groupCode = "grpalias544";
    const entry = makeCompletedEntry(PACK_DAY, "You");
    const answers = entry.guesses.map((g) => (typeof g === "number" ? g : 0));
    const expectedScore = totalPoints(PACK_DAY, entry);
    const trueSteps = PACK_DAY.steps.map((_, s) => stepScore(PACK_DAY, entry, s).points);
    const driftedSteps = [...trueSteps];
    if (driftedSteps.length >= 2 && driftedSteps[0] !== driftedSteps[1]) {
      [driftedSteps[0], driftedSteps[1]] = [driftedSteps[1], driftedSteps[0]];
    } else if (driftedSteps.length >= 2) {
      driftedSteps[0] += 5;
      driftedSteps[1] -= 5;
    }
    const times = PACK_DAY.steps.map(() => 5);

    saveGame({
      packId: PACK_DAY.id,
      packVersion: "pv-a",
      groupCode,
      groupEntries: {
        [groupCode]: { entryId: 970, entryKey: "k-970", nickname: "Maya", answers },
      },
      boardEntryId: 970,
      boardEntryKey: "k-970",
      boardNickname: "Maya",
      phase: "results",
      index: PACK_DAY.cards.length - 1,
      turn: 0,
      here: [entry],
      link: [],
    });
    saveSavedDailySubmission(PACK_DAY.id, {
      fingerprint: buildDailySubmissionFingerprint(answers, times, "pv-a"),
      groupCode,
      entryId: 970,
      nickname: "Maya",
      packVersion: "pv-a",
    });
    window.history.replaceState({}, "", `/guess?group=${groupCode}&day=${PACK_DAY.id}`);

    global.fetch = jest.fn(async (url: string) => {
      if (url.includes(`/api/guess/groups/${groupCode}`)) {
        return mockJsonResponse(503, { detail: "Unavailable" });
      }
      if (url.includes("/api/guess/board")) {
        const aliasRow = {
          entry_id: 969,
          rank: 1,
          nickname: "Maya",
          points: expectedScore,
          step_points: driftedSteps,
          step_labels: PACK_DAY.steps.map((s) => s.name),
          total_time_seconds: 15,
        };
        return mockJsonResponse(200, {
          day: PACK_DAY.id,
          edition_code: PACK_DAY.code,
          steps: PACK_DAY.steps.map((s) => ({ name: s.name })),
          total_count: 1,
          page: 1,
          page_size: 20,
          total_pages: 1,
          entries: [aliasRow],
          me: aliasRow,
        });
      }
      return mockJsonResponse(200, { entries: [] });
    }) as unknown as typeof global.fetch;

    await act(async () => {
      root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupCode} />);
    });
    await flushUi(10);

    expect(host.querySelector('[data-testid="save-error"]')?.textContent).toContain(DAILY_PACK_CHANGED_COPY);
    expect(host.querySelector('[data-testid="save-pack-changed-restart"]')).not.toBeNull();
    expect(host.querySelector('[data-testid="results-hero-summary"]')).toBeNull();
    expect(host.querySelector('[data-testid="share"]')).toBeNull();
  });

  it("CROSS_GROUP_ACCOUNT_RESTORE: keeps Add and prior group A receipt separate when opening empty invite group B", async () => {
    const groupA = "grpa544cr";
    const groupB = "grpb544cr";
    const entry = makeCompletedEntry(PACK_DAY, "You");
    const answers = entry.guesses.map((g) => (typeof g === "number" ? g : 0));
    const expectedScore = totalPoints(PACK_DAY, entry);
    const trueSteps = PACK_DAY.steps.map((_, s) => stepScore(PACK_DAY, entry, s).points);
    const times = PACK_DAY.steps.map(() => 5);
    const syncPayload = buildDailySyncPayload(PACK_DAY, entry, {
      editionCode: PACK_DAY.code,
      packVersion: "pv-a",
      source: "live",
    });

    const runScenario = async (mode: "home" | "pending_local", order: "group_first" | "account_first") => {
      await act(async () => { root.unmount(); });
      root = createRoot(host);
      localStorage.clear();
      saveBetCheckAnswer("no");

      if (mode === "pending_local") {
        saveGame({
          packId: PACK_DAY.id,
          packVersion: "pv-a",
          phase: "results",
          index: PACK_DAY.cards.length - 1,
          turn: 0,
          here: [entry],
          link: [],
        });
      }

      mockAuthState = {
        user: { uid: `u-544-cr-${mode}-${order}`, email: null, displayName: null },
        isLoading: false,
        isAuthenticated: true,
        isAuthAvailable: true,
        authError: null,
        signInWithGoogle: jest.fn(),
        signInWithApple: jest.fn(),
        signOut: jest.fn(),
        getToken: jest.fn(async () => "tok-544-cr"),
      };
      window.history.replaceState({}, "", `/guess?group=${groupB}&day=${PACK_DAY.id}`);

      const origShare = navigator.share;
      const shareUrls: string[] = [];
      const shareMock = jest.fn(async (data?: ShareData) => {
        if (data?.url) shareUrls.push(data.url);
      });
      Object.defineProperty(navigator, "share", { value: shareMock, configurable: true });

      const posts: Array<{ url: string; body: Record<string, unknown> }> = [];
      let resolveGroup!: (res: Response) => void;
      let resolveAccount!: (res: Response) => void;
      let groupJoined = false;

      global.fetch = jest.fn((url: string, init?: RequestInit) => {
        if (init?.method === "POST" && url.includes(`/groups/${groupB}/entries`)) {
          const body = JSON.parse(String(init.body ?? "{}")) as Record<string, unknown>;
          posts.push({ url, body });
          groupJoined = true;
          return Promise.resolve(
            mockJsonResponse(201, {
              ...makeBoard(PACK_DAY.id, groupB),
              pack_version: "pv-a",
              entry_id: 600,
              entries: [
                {
                  entry_id: 600,
                  nickname: body.nickname,
                  answers,
                  step_times: times,
                  points: expectedScore,
                  step_points: trueSteps,
                  total_time_seconds: 15,
                },
              ],
            }),
          );
        }
        if (url.includes("/api/guess/me/games") && (!init?.method || init.method === "GET")) {
          return new Promise<Response>((r) => { resolveAccount = r; });
        }
        if (url.includes("/api/guess/me/games") && init?.method === "POST") {
          return Promise.resolve(mockJsonResponse(200, { status: "kept_existing_daily" }));
        }
        if (url.includes(`/api/guess/groups/${groupB}`)) {
          if (groupJoined) {
            return Promise.resolve(
              mockJsonResponse(200, {
                ...makeBoard(PACK_DAY.id, groupB),
                pack_version: "pv-a",
                entries: [
                  {
                    entry_id: 600,
                    nickname: "Player 6000",
                    answers,
                    step_times: times,
                    points: expectedScore,
                    step_points: trueSteps,
                    total_time_seconds: 15,
                  },
                ],
              }),
            );
          }
          return new Promise<Response>((r) => { resolveGroup = r; });
        }
        return Promise.resolve(
          mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null }),
        );
      }) as unknown as typeof global.fetch;

      try {
        await act(async () => {
          root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupB} />);
        });
        await flushUi(4);

        const groupResp = mockJsonResponse(200, {
          ...makeBoard(PACK_DAY.id, groupB),
          pack_version: "pv-a",
          entries: [],
        });
        const accountResp = mockJsonResponse(200, {
          day_pt: PACK_DAY.id,
          daily_played: true,
          daily_game: {
            id: 50,
            game_kind: "daily",
            day_pt: PACK_DAY.id,
            client_game_id: `web-daily-${PACK_DAY.id}`,
            edition_code: PACK_DAY.code,
            board_entry_id: 500,
            score: syncPayload.score,
            correct_count: syncPayload.correct_count,
            cards_count: syncPayload.cards_count,
            avg_miss: syncPayload.avg_miss,
            step_times: times,
            meta_json: { source: "live", group_code: groupA, pack_version: "pv-a" },
            completed_at: "2020-05-12T12:00:00Z",
            answers: syncPayload.answers,
          },
          games: [],
          daily_days_played: 1,
          daily_streak: 1,
        });

        await act(async () => {
          if (order === "group_first") {
            resolveGroup(groupResp);
            await Promise.resolve();
            resolveAccount(accountResp);
          } else {
            resolveAccount(accountResp);
            await Promise.resolve();
            resolveGroup(groupResp);
          }
        });
        await flushUi(10);

        // Mount 1: Add button stays present, no POST to B, A's history preserved, B NOT mapped to 500.
        expect(host.querySelector('[data-testid="add-my-game-btn"]')).not.toBeNull();
        expect(posts).toHaveLength(0);
        const savedAfter1 = loadGame(PACK_DAY);
        expect(savedAfter1?.groupEntries?.[groupA]?.entryId).toBe(500);
        expect(savedAfter1?.groupEntries?.[groupB]).toBeUndefined();
        expect(savedAfter1?.groupCode).not.toBe(groupB);

        const all15Btn1 = host.querySelector('[data-testid="share-mode-all15"]') as HTMLButtonElement | null;
        if (all15Btn1) await act(async () => { all15Btn1.click(); });
        const shareBtn1 = host.querySelector('[data-testid="share-panel"] button') as HTMLButtonElement | null;
        if (shareBtn1) {
          await act(async () => { shareBtn1.click(); });
          await flushUi(4);
          expect(shareUrls.some((u) => u.includes("e=500"))).toBe(false);
        }

        // Mount 2: same storage, signed out / account unavailable, B GET 200 -> still shows Add, zero POSTs.
        await act(async () => { root.unmount(); });
        root = createRoot(host);
        mockAuthState = {
          ...mockAuthState,
          user: null,
          isAuthenticated: false,
          getToken: jest.fn(async () => null),
        };
        global.fetch = jest.fn(async (url: string, init?: RequestInit) => {
          if (init?.method === "POST" && url.includes(`/groups/${groupB}/entries`)) {
            const body = JSON.parse(String(init.body ?? "{}")) as Record<string, unknown>;
            posts.push({ url, body });
            groupJoined = true;
            return mockJsonResponse(201, {
              ...makeBoard(PACK_DAY.id, groupB),
              pack_version: "pv-a",
              entry_id: 600,
              entries: [
                {
                  entry_id: 600,
                  nickname: body.nickname,
                  answers,
                  step_times: times,
                  points: expectedScore,
                  step_points: trueSteps,
                  total_time_seconds: 15,
                },
              ],
            });
          }
          if (url.includes(`/api/guess/groups/${groupB}`)) {
            return mockJsonResponse(200, {
              ...makeBoard(PACK_DAY.id, groupB),
              pack_version: "pv-a",
              entries: groupJoined
                ? [
                    {
                      entry_id: 600,
                      nickname: "Player 6000",
                      answers,
                      step_times: times,
                      points: expectedScore,
                      step_points: trueSteps,
                      total_time_seconds: 15,
                    },
                  ]
                : [],
            });
          }
          return mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null });
        }) as unknown as typeof global.fetch;

        await act(async () => {
          root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupB} />);
        });
        await flushUi(10);

        expect(host.querySelector('[data-testid="add-my-game-btn"]')).not.toBeNull();
        expect(posts).toHaveLength(0);

        // Tap Add once -> exactly one POST to B returning 600; A keeps 500, B gets 600.
        await act(async () => {
          (host.querySelector('[data-testid="add-my-game-btn"]') as HTMLButtonElement).click();
        });
        await flushUi(10);

        expect(posts).toHaveLength(1);
        const savedAfterAdd = loadGame(PACK_DAY);
        expect(savedAfterAdd?.groupEntries?.[groupA]?.entryId).toBe(500);
        expect(savedAfterAdd?.groupEntries?.[groupB]?.entryId).toBe(600);
      } finally {
        Object.defineProperty(navigator, "share", { value: origShare, configurable: true });
      }
    };

    await runScenario("home", "group_first");
    await runScenario("home", "account_first");
    await runScenario("pending_local", "group_first");
    await runScenario("pending_local", "account_first");
  });

  it("NO_ID_RELOAD_AUTO_POST: keeps Add pending on signed-out reload after no-group no-ID account restore", async () => {
    const groupB = "grpnoid544";
    const entry = makeCompletedEntry(PACK_DAY, "You");
    const times = PACK_DAY.steps.map(() => 5);
    const syncPayload = buildDailySyncPayload(PACK_DAY, entry, {
      editionCode: PACK_DAY.code,
      packVersion: "pv-a",
      source: "live",
    });
    const posts: string[] = [];

    mockAuthState = {
      user: { uid: "u-544-noid", email: null, displayName: null },
      isLoading: false,
      isAuthenticated: true,
      isAuthAvailable: true,
      authError: null,
      signInWithGoogle: jest.fn(),
      signInWithApple: jest.fn(),
      signOut: jest.fn(),
      getToken: jest.fn(async () => "tok-544-noid"),
    };
    window.history.replaceState({}, "", `/guess?group=${groupB}&day=${PACK_DAY.id}`);

    global.fetch = jest.fn(async (url: string, init?: RequestInit) => {
      if (init?.method === "POST") posts.push(url);
      if (url.includes("/api/guess/me/games")) {
        return mockJsonResponse(200, {
          day_pt: PACK_DAY.id,
          daily_played: true,
          daily_game: {
            id: 60,
            game_kind: "daily",
            day_pt: PACK_DAY.id,
            client_game_id: `web-daily-${PACK_DAY.id}`,
            edition_code: PACK_DAY.code,
            board_entry_id: null,
            score: syncPayload.score,
            correct_count: syncPayload.correct_count,
            cards_count: syncPayload.cards_count,
            avg_miss: syncPayload.avg_miss,
            step_times: times,
            meta_json: { source: "live", pack_version: "pv-a" },
            completed_at: "2020-05-12T12:00:00Z",
            answers: syncPayload.answers,
          },
          games: [],
          daily_days_played: 1,
          daily_streak: 1,
        });
      }
      if (url.includes(`/api/guess/groups/${groupB}`)) {
        return mockJsonResponse(200, { ...makeBoard(PACK_DAY.id, groupB), pack_version: "pv-a", entries: [] });
      }
      return mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null });
    }) as unknown as typeof global.fetch;

    await act(async () => {
      root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupB} />);
    });
    await flushUi(10);

    expect(host.querySelector('[data-testid="add-my-game-btn"]')).not.toBeNull();
    expect(posts).toHaveLength(0);
    expect(loadGame(PACK_DAY)?.groupCode).toBeNull();

    // Remount signed out with same storage and group B GET 200 -> still NO auto-POST before click.
    await act(async () => { root.unmount(); });
    root = createRoot(host);
    mockAuthState = {
      ...mockAuthState,
      user: null,
      isAuthenticated: false,
      getToken: jest.fn(async () => null),
    };

    await act(async () => {
      root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupB} />);
    });
    await flushUi(10);

    expect(host.querySelector('[data-testid="add-my-game-btn"]')).not.toBeNull();
    expect(posts).toHaveLength(0);
  });

  it("GROUP_FIRST_MISSED_CONFLICT: detects drifted group row when GROUP_GET resolves before ACCOUNT_GET", async () => {
    const groupSame = "grpsame544";
    const entry = makeCompletedEntry(PACK_DAY, "You");
    const answers = entry.guesses.map((g) => (typeof g === "number" ? g : 0));
    const expectedScore = totalPoints(PACK_DAY, entry);
    const trueSteps = PACK_DAY.steps.map((_, s) => stepScore(PACK_DAY, entry, s).points);
    const driftedSteps = [...trueSteps];
    if (driftedSteps.length >= 2 && driftedSteps[0] !== driftedSteps[1]) {
      [driftedSteps[0], driftedSteps[1]] = [driftedSteps[1], driftedSteps[0]];
    } else if (driftedSteps.length >= 2) {
      driftedSteps[0] += 5;
      driftedSteps[1] -= 5;
    }
    const times = PACK_DAY.steps.map(() => 5);
    const syncPayload = buildDailySyncPayload(PACK_DAY, entry, {
      editionCode: PACK_DAY.code,
      packVersion: "pv-a",
      source: "live",
    });

    mockAuthState = {
      user: { uid: "u-544-gfirst", email: null, displayName: null },
      isLoading: false,
      isAuthenticated: true,
      isAuthAvailable: true,
      authError: null,
      signInWithGoogle: jest.fn(),
      signInWithApple: jest.fn(),
      signOut: jest.fn(),
      getToken: jest.fn(async () => "tok-544-gfirst"),
    };
    window.history.replaceState({}, "", `/guess?group=${groupSame}&day=${PACK_DAY.id}`);

    let resolveGroup!: (res: Response) => void;
    let resolveAccount!: (res: Response) => void;
    global.fetch = jest.fn((url: string) => {
      if (url.includes("/api/guess/me/games")) {
        return new Promise<Response>((r) => { resolveAccount = r; });
      }
      if (url.includes(`/api/guess/groups/${groupSame}`)) {
        return new Promise<Response>((r) => { resolveGroup = r; });
      }
      return Promise.resolve(
        mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null }),
      );
    }) as unknown as typeof global.fetch;

    await act(async () => {
      root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupSame} />);
    });
    await flushUi(4);

    // Resolve GROUP_GET first while game is still on home.
    await act(async () => {
      resolveGroup(
        mockJsonResponse(200, {
          ...makeBoard(PACK_DAY.id, groupSame),
          pack_version: "pv-a",
          entries: [
            {
              entry_id: 700,
              nickname: "Maya",
              answers,
              step_times: times,
              points: expectedScore,
              step_points: driftedSteps,
              total_time_seconds: 15,
            },
          ],
        }),
      );
    });
    await flushUi(4);

    // Resolve ACCOUNT_GET second with the same group and entry_id 700.
    await act(async () => {
      resolveAccount(
        mockJsonResponse(200, {
          day_pt: PACK_DAY.id,
          daily_played: true,
          daily_game: {
            id: 70,
            game_kind: "daily",
            day_pt: PACK_DAY.id,
            client_game_id: `web-daily-${PACK_DAY.id}`,
            edition_code: PACK_DAY.code,
            board_entry_id: 700,
            score: syncPayload.score,
            correct_count: syncPayload.correct_count,
            cards_count: syncPayload.cards_count,
            avg_miss: syncPayload.avg_miss,
            step_times: times,
            meta_json: { source: "live", group_code: groupSame, pack_version: "pv-a" },
            completed_at: "2020-05-12T12:00:00Z",
            answers: syncPayload.answers,
          },
          games: [],
          daily_days_played: 1,
          daily_streak: 1,
        }),
      );
    });
    await flushUi(10);

    expect(host.querySelector('[data-testid="save-error"]')?.textContent).toContain(DAILY_PACK_CHANGED_COPY);
    expect(host.querySelector('[data-testid="save-pack-changed-restart"]')).not.toBeNull();
    expect(host.querySelector('[data-testid="results-hero-summary"]')).toBeNull();
    expect(host.querySelector('[data-testid="share"]')).toBeNull();

    // Remount with group GET 503 -> conflict state stays persisted and share stays hidden.
    await act(async () => { root.unmount(); });
    root = createRoot(host);
    global.fetch = jest.fn(async (url: string) => {
      if (url.includes(`/api/guess/groups/${groupSame}`)) {
        return mockJsonResponse(503, { detail: "Unavailable" });
      }
      return mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null });
    }) as unknown as typeof global.fetch;

    await act(async () => {
      root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupSame} />);
    });
    await flushUi(10);

    expect(host.querySelector('[data-testid="save-error"]')?.textContent).toContain(DAILY_PACK_CHANGED_COPY);
    expect(host.querySelector('[data-testid="save-pack-changed-restart"]')).not.toBeNull();
    expect(host.querySelector('[data-testid="results-hero-summary"]')).toBeNull();
    expect(host.querySelector('[data-testid="share"]')).toBeNull();
  });

  it("GROUP_CODE_WITHOUT_RECEIPT: omits unconfirmed group_code from account sync and keeps Add when account has group_code without board_entry_id", async () => {
    const groupB = "grpnorecpt";
    const entry = makeCompletedEntry(PACK_DAY, "You");
    const answers = entry.guesses.map((g) => (typeof g === "number" ? g : 0));
    const expectedScore = totalPoints(PACK_DAY, entry);
    const trueSteps = PACK_DAY.steps.map((_, s) => stepScore(PACK_DAY, entry, s).points);
    const times = PACK_DAY.steps.map(() => 5);
    const syncPayload = buildDailySyncPayload(PACK_DAY, entry, {
      editionCode: PACK_DAY.code,
      packVersion: "pv-a",
      source: "live",
    });

    // Case 1: account returns group_code=groupB with board_entry_id=null on an empty invite groupB.
    // Must keep Add visible, not mark groupB joined, and allow one retry POST that saves entry_id 808.
    mockAuthState = {
      user: { uid: "u-544-norcpt-1", email: null, displayName: null },
      isLoading: false,
      isAuthenticated: true,
      isAuthAvailable: true,
      authError: null,
      signInWithGoogle: jest.fn(),
      signInWithApple: jest.fn(),
      signOut: jest.fn(),
      getToken: jest.fn(async () => "tok-544-norcpt"),
    };
    window.history.replaceState({}, "", `/guess?group=${groupB}&day=${PACK_DAY.id}`);

    const groupPosts: Record<string, unknown>[] = [];
    const syncBodies: Record<string, unknown>[] = [];
    global.fetch = jest.fn(async (url: string, init?: RequestInit) => {
      if (init?.method === "POST" && url.includes(`/groups/${groupB}/entries`)) {
        const body = JSON.parse(String(init.body ?? "{}")) as Record<string, unknown>;
        groupPosts.push(body);
        return mockJsonResponse(201, {
          ...makeBoard(PACK_DAY.id, groupB),
          pack_version: "pv-a",
          entry_id: 808,
          entries: [
            {
              entry_id: 808,
              nickname: body.nickname,
              answers,
              step_times: times,
              points: expectedScore,
              step_points: trueSteps,
              total_time_seconds: 15,
            },
          ],
        });
      }
      if (url.includes("/api/guess/me/games") && init?.method === "POST") {
        syncBodies.push(JSON.parse(String(init.body ?? "{}")) as Record<string, unknown>);
        return mockJsonResponse(200, { status: "saved" });
      }
      if (url.includes("/api/guess/me/games")) {
        return mockJsonResponse(200, {
          day_pt: PACK_DAY.id,
          daily_played: true,
          daily_game: {
            id: 88,
            game_kind: "daily",
            day_pt: PACK_DAY.id,
            client_game_id: `web-daily-${PACK_DAY.id}`,
            edition_code: PACK_DAY.code,
            board_entry_id: null,
            score: syncPayload.score,
            correct_count: syncPayload.correct_count,
            cards_count: syncPayload.cards_count,
            avg_miss: syncPayload.avg_miss,
            step_times: times,
            meta_json: { source: "live", group_code: groupB, pack_version: "pv-a" },
            completed_at: "2020-05-12T12:00:00Z",
            answers: syncPayload.answers,
          },
          games: [],
          daily_days_played: 1,
          daily_streak: 1,
        });
      }
      if (url.includes(`/api/guess/groups/${groupB}`)) {
        return mockJsonResponse(200, { ...makeBoard(PACK_DAY.id, groupB), pack_version: "pv-a", entries: [] });
      }
      return mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null });
    }) as unknown as typeof global.fetch;

    await act(async () => {
      root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupB} />);
    });
    await flushUi(10);

    expect(host.querySelector('[data-testid="add-my-game-btn"]')).not.toBeNull();
    expect(groupPosts).toHaveLength(0);
    expect(loadGame(PACK_DAY)?.groupEntries?.[groupB]).toBeUndefined();
    expect(loadGame(PACK_DAY)?.joinedGroups ?? []).not.toContain(groupB);

    await act(async () => {
      (host.querySelector('[data-testid="add-my-game-btn"]') as HTMLButtonElement).click();
    });
    await flushUi(10);
    expect(groupPosts).toHaveLength(1);
    expect(loadGame(PACK_DAY)?.groupEntries?.[groupB]?.entryId).toBe(808);

    // Case 2: local finished result + group POST 503 -> account carry-in/sync must NOT send unconfirmed group_code.
    await act(async () => { root.unmount(); });
    root = createRoot(host);
    localStorage.clear();
    saveBetCheckAnswer("no");
    const groupFail = "grpfail544";
    const carryBodies: Record<string, unknown>[] = [];
    saveGame({
      packId: PACK_DAY.id,
      packVersion: "pv-a",
      groupCode: groupFail,
      phase: "results",
      index: PACK_DAY.cards.length - 1,
      turn: 0,
      here: [entry],
      link: [],
    });
    mockAuthState = {
      user: { uid: "u-544-norcpt-2", email: null, displayName: null },
      isLoading: false,
      isAuthenticated: true,
      isAuthAvailable: true,
      authError: null,
      signInWithGoogle: jest.fn(),
      signInWithApple: jest.fn(),
      signOut: jest.fn(),
      getToken: jest.fn(async () => "tok-544-norcpt-2"),
    };
    window.history.replaceState({}, "", `/guess?group=${groupFail}&day=${PACK_DAY.id}`);

    global.fetch = jest.fn(async (url: string, init?: RequestInit) => {
      if (init?.method === "POST" && url.includes(`/groups/${groupFail}/entries`)) {
        return mockJsonResponse(503, { detail: "Unavailable" });
      }
      if (url.includes("/api/guess/me/games/carry-in") && init?.method === "POST") {
        carryBodies.push(JSON.parse(String(init.body ?? "{}")) as Record<string, unknown>);
        return mockJsonResponse(200, { results: [{ status: "saved" }] });
      }
      if (url.includes("/api/guess/me/games") && init?.method === "POST") {
        syncBodies.push(JSON.parse(String(init.body ?? "{}")) as Record<string, unknown>);
        return mockJsonResponse(200, { status: "saved" });
      }
      if (url.includes("/api/guess/me/games")) {
        return mockJsonResponse(200, {
          day_pt: PACK_DAY.id,
          daily_played: false,
          daily_game: null,
          games: [],
          daily_days_played: 0,
          daily_streak: 0,
        });
      }
      if (url.includes(`/api/guess/groups/${groupFail}`)) {
        return mockJsonResponse(200, { ...makeBoard(PACK_DAY.id, groupFail), pack_version: "pv-a", entries: [] });
      }
      return mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null });
    }) as unknown as typeof global.fetch;

    await act(async () => {
      root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupFail} />);
    });
    await flushUi(10);

    for (const c of carryBodies) {
      const games = (c.games as Array<{ meta_json?: { group_code?: string } }>) ?? [];
      for (const g of games) {
        expect(g.meta_json?.group_code).toBeUndefined();
      }
    }
    for (const s of syncBodies) {
      expect((s.meta_json as { group_code?: string } | undefined)?.group_code).toBeUndefined();
    }
  });

  it("LEGACY_NO_ID_HOME_THEN_INVITE: does not mark legacy no-ID account group_code as joined across reopen into invite", async () => {
    const groupB = "grpleg544";
    const entry = makeCompletedEntry(PACK_DAY, "You");
    const answers = entry.guesses.map((g) => (typeof g === "number" ? g : 0));
    const expectedScore = totalPoints(PACK_DAY, entry);
    const trueSteps = PACK_DAY.steps.map((_, s) => stepScore(PACK_DAY, entry, s).points);
    const times = PACK_DAY.steps.map(() => 5);
    const syncPayload = buildDailySyncPayload(PACK_DAY, entry, {
      editionCode: PACK_DAY.code,
      packVersion: "pv-a",
      source: "live",
    });

    for (const signedInOnReopen of [true, false]) {
      await act(async () => { root.unmount(); });
      root = createRoot(host);
      localStorage.clear();
      saveBetCheckAnswer("no");

      // Mount 1: empty storage, plain /guess (no initialGroupCode), legacy account row with group_code B & board_entry_id null.
      mockAuthState = {
        user: { uid: `u-544-leg-${String(signedInOnReopen)}`, email: null, displayName: null },
        isLoading: false,
        isAuthenticated: true,
        isAuthAvailable: true,
        authError: null,
        signInWithGoogle: jest.fn(),
        signInWithApple: jest.fn(),
        signOut: jest.fn(),
        getToken: jest.fn(async () => "tok-544-leg"),
      };
      window.history.replaceState({}, "", `/guess?day=${PACK_DAY.id}`);

      const posts: Record<string, unknown>[] = [];
      let groupJoined = false;
      global.fetch = jest.fn(async (url: string, init?: RequestInit) => {
        if (init?.method === "POST" && url.includes(`/groups/${groupB}/entries`)) {
          const body = JSON.parse(String(init.body ?? "{}")) as Record<string, unknown>;
          posts.push(body);
          groupJoined = true;
          return mockJsonResponse(201, {
            ...makeBoard(PACK_DAY.id, groupB),
            pack_version: "pv-a",
            entry_id: 809,
            entries: [
              {
                entry_id: 809,
                nickname: body.nickname,
                answers,
                step_times: times,
                points: expectedScore,
                step_points: trueSteps,
                total_time_seconds: 15,
              },
            ],
          });
        }
        if (url.includes("/api/guess/me/games")) {
          return mockJsonResponse(200, {
            day_pt: PACK_DAY.id,
            daily_played: true,
            daily_game: {
              id: 89,
              game_kind: "daily",
              day_pt: PACK_DAY.id,
              client_game_id: `web-daily-${PACK_DAY.id}`,
              edition_code: PACK_DAY.code,
              board_entry_id: null,
              score: syncPayload.score,
              correct_count: syncPayload.correct_count,
              cards_count: syncPayload.cards_count,
              avg_miss: syncPayload.avg_miss,
              step_times: times,
              meta_json: { source: "live", group_code: groupB, pack_version: "pv-a" },
              completed_at: "2020-05-12T12:00:00Z",
              answers: syncPayload.answers,
            },
            games: [],
            daily_days_played: 1,
            daily_streak: 1,
          });
        }
        if (url.includes(`/api/guess/groups/${groupB}`)) {
          return mockJsonResponse(200, {
            ...makeBoard(PACK_DAY.id, groupB),
            pack_version: "pv-a",
            entries: groupJoined
              ? [
                  {
                    entry_id: 809,
                    nickname: "Player 8090",
                    answers,
                    step_times: times,
                    points: expectedScore,
                    step_points: trueSteps,
                    total_time_seconds: 15,
                  },
                ]
              : [],
          });
        }
        return mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null });
      }) as unknown as typeof global.fetch;

      await act(async () => {
        root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={null} />);
      });
      await flushUi(10);

      expect(posts).toHaveLength(0);
      const savedAfterHome = loadGame(PACK_DAY);
      expect(savedAfterHome?.groupCode).toBeNull();
      expect(savedAfterHome?.joinedGroups ?? []).not.toContain(groupB);
      expect(savedAfterHome?.groupEntries?.[groupB]).toBeUndefined();

      // Mount 2: reopen explicit ?group=B invite (signed in or signed out) -> Add visible, 0 auto-POSTs; Add tap posts once -> 809.
      await act(async () => { root.unmount(); });
      root = createRoot(host);
      if (!signedInOnReopen) {
        mockAuthState = {
          ...mockAuthState,
          user: null,
          isAuthenticated: false,
          getToken: jest.fn(async () => null),
        };
      }
      window.history.replaceState({}, "", `/guess?group=${groupB}&day=${PACK_DAY.id}`);

      await act(async () => {
        root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupB} />);
      });
      await flushUi(10);

      expect(host.querySelector('[data-testid="add-my-game-btn"]')).not.toBeNull();
      expect(posts).toHaveLength(0);

      await act(async () => {
        (host.querySelector('[data-testid="add-my-game-btn"]') as HTMLButtonElement).click();
      });
      await flushUi(10);

      expect(posts).toHaveLength(1);
      expect(loadGame(PACK_DAY)?.groupEntries?.[groupB]?.entryId).toBe(809);
    }
  });

  it("ACCOUNT_DURING_OR_AFTER_ADD: ignores stale held ACCOUNT_GET after Add tap and keeps 201 board row cached", async () => {
    const groupB = "grpadd544";
    const localEntry = makeCompletedEntry(PACK_DAY, "You");
    const localAnswers = localEntry.guesses.map((g) => (typeof g === "number" ? g : 0));
    const localScore = totalPoints(PACK_DAY, localEntry);
    const localSteps = PACK_DAY.steps.map((_, s) => stepScore(PACK_DAY, localEntry, s).points);
    const times = PACK_DAY.steps.map(() => 5);

    // Build a different complete account game on the same pack_version with a different total score.
    const otherEntry = {
      ...emptyEntry(PACK_DAY, "You", "here"),
      guesses: PACK_DAY.cards.map((card, idx) => {
        const g = fullGuess(card);
        if (idx === 0 && card.kind === "side") return g === 0 ? 1 : 0;
        return g;
      }),
      times,
    };
    const otherSync = buildDailySyncPayload(PACK_DAY, otherEntry, {
      editionCode: PACK_DAY.code,
      packVersion: "pv-a",
      source: "live",
    });

    for (const timing of ["during_post", "after_post"] as const) {
      await act(async () => { root.unmount(); });
      root = createRoot(host);
      localStorage.clear();
      saveBetCheckAnswer("no");
      saveGame({
        packId: PACK_DAY.id,
        packVersion: "pv-a",
        phase: "results",
        index: PACK_DAY.cards.length - 1,
        turn: 0,
        here: [localEntry],
        link: [],
      });
      mockAuthState = {
        user: { uid: `u-544-add-${timing}`, email: null, displayName: null },
        isLoading: false,
        isAuthenticated: true,
        isAuthAvailable: true,
        authError: null,
        signInWithGoogle: jest.fn(),
        signInWithApple: jest.fn(),
        signOut: jest.fn(),
        getToken: jest.fn(async () => "tok-544-add"),
      };
      window.history.replaceState({}, "", `/guess?group=${groupB}&day=${PACK_DAY.id}`);

      const posts: Record<string, unknown>[] = [];
      let resolveAccount!: (res: Response) => void;
      let resolvePost!: (res: Response) => void;
      let postDone = false;

      global.fetch = jest.fn((url: string, init?: RequestInit) => {
        if (init?.method === "POST" && url.includes(`/groups/${groupB}/entries`)) {
          const body = JSON.parse(String(init.body ?? "{}")) as Record<string, unknown>;
          posts.push(body);
          if (timing === "during_post") {
            return new Promise<Response>((r) => { resolvePost = r; });
          }
          postDone = true;
          return Promise.resolve(
            mockJsonResponse(201, {
              ...makeBoard(PACK_DAY.id, groupB),
              pack_version: "pv-a",
              entry_id: 912,
              entries: [
                {
                  entry_id: 912,
                  nickname: body.nickname,
                  answers: localAnswers,
                  step_times: times,
                  points: localScore,
                  step_points: localSteps,
                  total_time_seconds: 15,
                },
              ],
            }),
          );
        }
        if (url.includes("/api/guess/me/games") && (!init?.method || init.method === "GET")) {
          return new Promise<Response>((r) => { resolveAccount = r; });
        }
        if (url.includes(`/api/guess/groups/${groupB}`)) {
          return Promise.resolve(
            mockJsonResponse(200, {
              ...makeBoard(PACK_DAY.id, groupB),
              pack_version: "pv-a",
              entries: postDone
                ? [
                    {
                      entry_id: 912,
                      nickname: "Player 9120",
                      answers: localAnswers,
                      step_times: times,
                      points: localScore,
                      step_points: localSteps,
                      total_time_seconds: 15,
                    },
                  ]
                : [],
            }),
          );
        }
        return Promise.resolve(
          mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null }),
        );
      }) as unknown as typeof global.fetch;

      await act(async () => {
        root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupB} />);
      });
      await flushUi(6);

      // Tap Add while ACCOUNT_GET is held.
      await act(async () => {
        (host.querySelector('[data-testid="add-my-game-btn"]') as HTMLButtonElement).click();
      });
      await flushUi(4);

      const accountResp = mockJsonResponse(200, {
        day_pt: PACK_DAY.id,
        daily_played: true,
        daily_game: {
          id: 91,
          game_kind: "daily",
          day_pt: PACK_DAY.id,
          client_game_id: `web-daily-${PACK_DAY.id}`,
          edition_code: PACK_DAY.code,
          board_entry_id: null,
          score: otherSync.score,
          correct_count: otherSync.correct_count,
          cards_count: otherSync.cards_count,
          avg_miss: otherSync.avg_miss,
          step_times: times,
          meta_json: { source: "live", group_code: groupB, pack_version: "pv-a" },
          completed_at: "2020-05-12T12:00:00Z",
          answers: otherSync.answers,
        },
        games: [],
        daily_days_played: 1,
        daily_streak: 1,
      });

      if (timing === "during_post") {
        // Resolve held ACCOUNT_GET first while POST is still in flight, then resolve 201 echoing local answers.
        await act(async () => {
          resolveAccount(accountResp);
        });
        await flushUi(4);
        postDone = true;
        await act(async () => {
          resolvePost(
            mockJsonResponse(201, {
              ...makeBoard(PACK_DAY.id, groupB),
              pack_version: "pv-a",
              entry_id: 912,
              entries: [
                {
                  entry_id: 912,
                  nickname: String(posts[0].nickname),
                  answers: localAnswers,
                  step_times: times,
                  points: localScore,
                  step_points: localSteps,
                  total_time_seconds: 15,
                },
              ],
            }),
          );
        });
      } else {
        // POST already completed with 201; now resolve held ACCOUNT_GET.
        await act(async () => {
          resolveAccount(accountResp);
        });
      }
      await flushUi(10);

      expect(posts).toHaveLength(1);
      expect(host.querySelector('[data-testid="save-pack-changed-restart"]')).toBeNull();
      expect(host.querySelector('[data-testid="results-hero-summary"]')?.textContent).toContain(String(localScore));
      const savedAfter = loadGame(PACK_DAY);
      expect(savedAfter?.groupEntries?.[groupB]?.entryId).toBe(912);
      expect(savedAfter?.here[0]?.guesses).toEqual(localEntry.guesses);

      // Reopen B signed out with matching 201 row -> no warning, no extra POST, local score stays aligned.
      await act(async () => { root.unmount(); });
      root = createRoot(host);
      mockAuthState = {
        ...mockAuthState,
        user: null,
        isAuthenticated: false,
        getToken: jest.fn(async () => null),
      };
      await act(async () => {
        root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupB} />);
      });
      await flushUi(10);

      expect(posts).toHaveLength(1);
      expect(host.querySelector('[data-testid="save-pack-changed-restart"]')).toBeNull();
      expect(host.querySelector('[data-testid="results-hero-summary"]')?.textContent).toContain(String(localScore));
    }
  });

  it("LATER_SIGN_IN & RETRY: keeps Add and retry POST results consistent when sign-in happens mid-flight", async () => {
    const groupB = "grplater544";
    const localEntry = makeCompletedEntry(PACK_DAY, "You");
    const localAnswers = localEntry.guesses.map((g) => (typeof g === "number" ? g : 0));
    const localScore = totalPoints(PACK_DAY, localEntry);
    const localSteps = PACK_DAY.steps.map((_, s) => stepScore(PACK_DAY, localEntry, s).points);
    const times = PACK_DAY.steps.map(() => 5);
    const otherEntry = {
      ...emptyEntry(PACK_DAY, "You", "here"),
      guesses: PACK_DAY.cards.map((card, idx) => {
        const g = fullGuess(card);
        if (idx === 0 && card.kind === "side") return g === 0 ? 1 : 0;
        return g;
      }),
      times,
    };
    const otherSync = buildDailySyncPayload(PACK_DAY, otherEntry, {
      editionCode: PACK_DAY.code,
      packVersion: "pv-a",
      source: "live",
    });

    // (a) Guest taps Add (POST held) -> signs in while POST in flight -> held ACCOUNT_GET resolves -> POST 201 resolves.
    await act(async () => { root.unmount(); });
    root = createRoot(host);
    localStorage.clear();
    saveBetCheckAnswer("no");
    saveGame({
      packId: PACK_DAY.id,
      packVersion: "pv-a",
      phase: "results",
      index: PACK_DAY.cards.length - 1,
      turn: 0,
      here: [localEntry],
      link: [],
    });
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
    window.history.replaceState({}, "", `/guess?group=${groupB}&day=${PACK_DAY.id}`);

    let postCount = 0;
    let resolvePost!: (res: Response) => void;
    let resolveAccount!: (res: Response) => void;
    let postBodyNick = "Player 9200";
    let postDone = false;

    global.fetch = jest.fn((url: string, init?: RequestInit) => {
      if (init?.method === "POST" && url.includes(`/groups/${groupB}/entries`)) {
        postCount += 1;
        const body = JSON.parse(String(init.body ?? "{}")) as Record<string, unknown>;
        postBodyNick = String(body.nickname ?? postBodyNick);
        return new Promise<Response>((r) => { resolvePost = r; });
      }
      if (url.includes("/api/guess/me/games") && (!init?.method || init.method === "GET")) {
        return new Promise<Response>((r) => { resolveAccount = r; });
      }
      if (url.includes(`/api/guess/groups/${groupB}`)) {
        return Promise.resolve(
          mockJsonResponse(200, {
            ...makeBoard(PACK_DAY.id, groupB),
            pack_version: "pv-a",
            entries: postDone
              ? [
                  {
                    entry_id: 920,
                    nickname: postBodyNick,
                    answers: localAnswers,
                    step_times: times,
                    points: localScore,
                    step_points: localSteps,
                    total_time_seconds: 15,
                  },
                ]
              : [],
          }),
        );
      }
      return Promise.resolve(
        mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null }),
      );
    }) as unknown as typeof global.fetch;

    await act(async () => {
      root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupB} />);
    });
    await flushUi(6);

    await act(async () => {
      (host.querySelector('[data-testid="add-my-game-btn"]') as HTMLButtonElement).click();
    });
    await flushUi(4);

    // Sign in while POST is still in flight.
    mockAuthState = {
      ...mockAuthState,
      user: { uid: "u-544-later-a", email: null, displayName: null },
      isAuthenticated: true,
      getToken: jest.fn(async () => "tok-544-later-a"),
    };
    await act(async () => {
      root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupB} />);
    });
    await flushUi(4);

    await act(async () => {
      resolveAccount(
        mockJsonResponse(200, {
          day_pt: PACK_DAY.id,
          daily_played: true,
          daily_game: {
            id: 92,
            game_kind: "daily",
            day_pt: PACK_DAY.id,
            client_game_id: `web-daily-${PACK_DAY.id}`,
            edition_code: PACK_DAY.code,
            board_entry_id: null,
            score: otherSync.score,
            correct_count: otherSync.correct_count,
            cards_count: otherSync.cards_count,
            avg_miss: otherSync.avg_miss,
            step_times: times,
            meta_json: { source: "live", group_code: groupB, pack_version: "pv-a" },
            completed_at: "2020-05-12T12:00:00Z",
            answers: otherSync.answers,
          },
          games: [],
          daily_days_played: 1,
          daily_streak: 1,
        }),
      );
    });
    await flushUi(4);

    postDone = true;
    await act(async () => {
      resolvePost(
        mockJsonResponse(201, {
          ...makeBoard(PACK_DAY.id, groupB),
          pack_version: "pv-a",
          entry_id: 920,
          entries: [
            {
              entry_id: 920,
              nickname: postBodyNick,
              answers: localAnswers,
              step_times: times,
              points: localScore,
              step_points: localSteps,
              total_time_seconds: 15,
            },
          ],
        }),
      );
    });
    await flushUi(10);

    expect(postCount).toBe(1);
    expect(host.querySelector('[data-testid="save-pack-changed-restart"]')).toBeNull();
    // Signed-in account already has its own distinct completed daily_game: late guest 201 (920) is discarded.
    expect(host.querySelector('[data-testid="results-hero-summary"]')?.textContent).toContain(String(otherSync.score));
    expect(loadGame(PACK_DAY)?.groupEntries?.[groupB]?.entryId).toBeUndefined();
    expect(loadGame(PACK_DAY)?.here[0]?.guesses).not.toEqual(localEntry.guesses);

    // (b) First Add returns 503 -> sign in (hold ACCOUNT_GET) -> tap save-retry-button (hold retry POST) -> ACCOUNT_GET -> retry 201.
    await act(async () => { root.unmount(); });
    root = createRoot(host);
    localStorage.clear();
    saveBetCheckAnswer("no");
    const groupR = "grpretry544";
    saveGame({
      packId: PACK_DAY.id,
      packVersion: "pv-a",
      phase: "results",
      index: PACK_DAY.cards.length - 1,
      turn: 0,
      here: [localEntry],
      link: [],
    });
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
    window.history.replaceState({}, "", `/guess?group=${groupR}&day=${PACK_DAY.id}`);

    let retryPostCount = 0;
    let resolveRetryPost!: (res: Response) => void;
    let resolveRetryAccount!: (res: Response) => void;
    let retryNick = "Player 9210";

    global.fetch = jest.fn((url: string, init?: RequestInit) => {
      if (init?.method === "POST" && url.includes(`/groups/${groupR}/entries`)) {
        retryPostCount += 1;
        if (retryPostCount === 1) {
          return Promise.resolve(mockJsonResponse(503, { detail: "Unavailable" }));
        }
        const body = JSON.parse(String(init.body ?? "{}")) as Record<string, unknown>;
        retryNick = String(body.nickname ?? retryNick);
        return new Promise<Response>((r) => { resolveRetryPost = r; });
      }
      if (url.includes("/api/guess/me/games") && (!init?.method || init.method === "GET")) {
        return new Promise<Response>((r) => { resolveRetryAccount = r; });
      }
      if (url.includes(`/api/guess/groups/${groupR}`)) {
        return Promise.resolve(mockJsonResponse(200, { ...makeBoard(PACK_DAY.id, groupR), pack_version: "pv-a", entries: [] }));
      }
      return Promise.resolve(mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null }));
    }) as unknown as typeof global.fetch;

    await act(async () => {
      root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupR} />);
    });
    await flushUi(6);

    await act(async () => {
      (host.querySelector('[data-testid="add-my-game-btn"]') as HTMLButtonElement).click();
    });
    await flushUi(8);
    expect(host.querySelector('[data-testid="save-retry-button"]')).not.toBeNull();

    // Sign in and hold ACCOUNT_GET.
    mockAuthState = {
      ...mockAuthState,
      user: { uid: "u-544-later-b", email: null, displayName: null },
      isAuthenticated: true,
      getToken: jest.fn(async () => "tok-544-later-b"),
    };
    await act(async () => {
      root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupR} />);
    });
    await flushUi(4);

    // Tap Retry while ACCOUNT_GET is held.
    await act(async () => {
      (host.querySelector('[data-testid="save-retry-button"]') as HTMLButtonElement).click();
    });
    await flushUi(4);

    await act(async () => {
      resolveRetryAccount(
        mockJsonResponse(200, {
          day_pt: PACK_DAY.id,
          daily_played: true,
          daily_game: {
            id: 93,
            game_kind: "daily",
            day_pt: PACK_DAY.id,
            client_game_id: `web-daily-${PACK_DAY.id}`,
            edition_code: PACK_DAY.code,
            board_entry_id: null,
            score: otherSync.score,
            correct_count: otherSync.correct_count,
            cards_count: otherSync.cards_count,
            avg_miss: otherSync.avg_miss,
            step_times: times,
            meta_json: { source: "live", group_code: groupR, pack_version: "pv-a" },
            completed_at: "2020-05-12T12:00:00Z",
            answers: otherSync.answers,
          },
          games: [],
          daily_days_played: 1,
          daily_streak: 1,
        }),
      );
    });
    await flushUi(4);

    await act(async () => {
      resolveRetryPost(
        mockJsonResponse(201, {
          ...makeBoard(PACK_DAY.id, groupR),
          pack_version: "pv-a",
          entry_id: 921,
          entries: [
            {
              entry_id: 921,
              nickname: retryNick,
              answers: localAnswers,
              step_times: times,
              points: localScore,
              step_points: localSteps,
              total_time_seconds: 15,
            },
          ],
        }),
      );
    });
    await flushUi(10);

    expect(retryPostCount).toBe(2);
    expect(host.querySelector('[data-testid="save-pack-changed-restart"]')).toBeNull();
    expect(host.querySelector('[data-testid="results-hero-summary"]')?.textContent).toContain(String(localScore));
    expect(loadGame(PACK_DAY)?.groupEntries?.[groupR]?.entryId).toBe(921);
    expect(loadGame(PACK_DAY)?.here[0]?.guesses).toEqual(localEntry.guesses);
  });

  it("PRIOR_BOARD_ID: checks active group receipt ID instead of prior group ID on player", async () => {
    const groupA = "grppriorA";
    const groupB = "grppriorB";
    const entry = makeCompletedEntry(PACK_DAY, "You");
    const answers = entry.guesses.map((g) => (typeof g === "number" ? g : 0));
    const expectedScore = totalPoints(PACK_DAY, entry);
    const trueSteps = PACK_DAY.steps.map((_, s) => stepScore(PACK_DAY, entry, s).points);
    const driftedSteps = [...trueSteps];
    if (driftedSteps.length >= 2 && driftedSteps[0] !== driftedSteps[1]) {
      [driftedSteps[0], driftedSteps[1]] = [driftedSteps[1], driftedSteps[0]];
    } else if (driftedSteps.length >= 2) {
      driftedSteps[0] += 5;
      driftedSteps[1] -= 5;
    }
    const times = PACK_DAY.steps.map(() => 5);

    saveGame({
      packId: PACK_DAY.id,
      packVersion: "pv-a",
      groupCode: groupA,
      joinedGroups: [groupA],
      groupEntries: {
        [groupA]: { entryId: 701, entryKey: "k-701", nickname: "Maya", answers },
      },
      boardEntryId: 701,
      boardEntryKey: "k-701",
      boardNickname: "Maya",
      phase: "results",
      index: PACK_DAY.cards.length - 1,
      turn: 0,
      here: [{ ...entry, entryId: 701 }],
      link: [],
    });
    window.history.replaceState({}, "", `/guess?group=${groupB}&day=${PACK_DAY.id}`);

    let groupBDrifted = false;
    let groupBJoined = false;
    global.fetch = jest.fn(async (url: string, init?: RequestInit) => {
      if (init?.method === "POST" && url.includes(`/groups/${groupB}/entries`)) {
        const body = JSON.parse(String(init.body ?? "{}")) as Record<string, unknown>;
        groupBJoined = true;
        return mockJsonResponse(201, {
          ...makeBoard(PACK_DAY.id, groupB),
          pack_version: "pv-a",
          entry_id: 702,
          entries: [
            {
              entry_id: 702,
              nickname: body.nickname,
              answers,
              step_times: times,
              points: expectedScore,
              step_points: trueSteps,
              total_time_seconds: 15,
            },
          ],
        });
      }
      if (url.includes(`/api/guess/groups/${groupB}`)) {
        return mockJsonResponse(200, {
          ...makeBoard(PACK_DAY.id, groupB),
          pack_version: "pv-a",
          entries: groupBJoined
            ? [
                {
                  entry_id: 702,
                  nickname: "Player 7020",
                  answers,
                  step_times: times,
                  points: expectedScore,
                  step_points: groupBDrifted ? driftedSteps : trueSteps,
                  total_time_seconds: 15,
                },
              ]
            : [],
        });
      }
      return mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null });
    }) as unknown as typeof global.fetch;

    await act(async () => {
      root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupB} />);
    });
    await flushUi(10);

    await act(async () => {
      (host.querySelector('[data-testid="add-my-game-btn"]') as HTMLButtonElement).click();
    });
    await flushUi(10);

    const afterAddB = loadGame(PACK_DAY);
    expect(afterAddB?.groupEntries?.[groupB]?.entryId).toBe(702);
    expect(afterAddB?.here[0]?.entryId).toBe(702);

    // Reopen B when row 702 has drifted step_points (equal total) -> must detect drift and hide results/share.
    groupBDrifted = true;
    await act(async () => { root.unmount(); });
    root = createRoot(host);
    await act(async () => {
      root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupB} />);
    });
    await flushUi(10);

    expect(host.querySelector('[data-testid="save-error"]')?.textContent).toContain(DAILY_PACK_CHANGED_COPY);
    expect(host.querySelector('[data-testid="save-pack-changed-restart"]')).not.toBeNull();
    expect(host.querySelector('[data-testid="results-hero-summary"]')).toBeNull();
    expect(host.querySelector('[data-testid="share"]')).toBeNull();
  });

  it("MIXED_RECEIPT: does not copy prior nickname, key, or answers into a different account entry_id", async () => {
    const groupB = "grpmix544";
    const localEntry = makeCompletedEntry(PACK_DAY, "You");
    const localAnswers = localEntry.guesses.map((g) => (typeof g === "number" ? g : 0));
    const acctEntry = {
      ...emptyEntry(PACK_DAY, "You", "here"),
      guesses: PACK_DAY.cards.map((card, idx) => {
        const g = fullGuess(card);
        if (idx === 0 && card.kind === "side") return g === 0 ? 1 : 0;
        return g;
      }),
      times: PACK_DAY.steps.map(() => 5),
    };
    const acctAnswers = acctEntry.guesses.map((g) => (typeof g === "number" ? g : 0));
    const acctScore = totalPoints(PACK_DAY, acctEntry);
    const acctSteps = PACK_DAY.steps.map((_, s) => stepScore(PACK_DAY, acctEntry, s).points);
    const acctSync = buildDailySyncPayload(PACK_DAY, acctEntry, {
      editionCode: PACK_DAY.code,
      packVersion: "pv-a",
      source: "live",
    });

    saveGame({
      packId: PACK_DAY.id,
      packVersion: "pv-a",
      groupCode: groupB,
      joinedGroups: [groupB],
      groupEntries: {
        [groupB]: { entryId: 802, entryKey: "k-802", nickname: "LocalNick", answers: localAnswers },
      },
      boardEntryId: 802,
      boardEntryKey: "k-802",
      boardNickname: "LocalNick",
      phase: "results",
      index: PACK_DAY.cards.length - 1,
      turn: 0,
      here: [{ ...localEntry, entryId: 802 }],
      link: [],
    });

    mockAuthState = {
      user: { uid: "u-544-mix", email: null, displayName: null },
      isLoading: false,
      isAuthenticated: true,
      isAuthAvailable: true,
      authError: null,
      signInWithGoogle: jest.fn(),
      signInWithApple: jest.fn(),
      signOut: jest.fn(),
      getToken: jest.fn(async () => "tok-544-mix"),
    };
    window.history.replaceState({}, "", `/guess?group=${groupB}&day=${PACK_DAY.id}`);

    const origShare = navigator.share;
    const shareUrls: string[] = [];
    Object.defineProperty(navigator, "share", {
      value: jest.fn(async (data?: ShareData) => {
        if (data?.url) shareUrls.push(data.url);
      }),
      configurable: true,
    });

    global.fetch = jest.fn(async (url: string) => {
      if (url.includes("/api/guess/me/games")) {
        return mockJsonResponse(200, {
          day_pt: PACK_DAY.id,
          daily_played: true,
          daily_game: {
            id: 94,
            game_kind: "daily",
            day_pt: PACK_DAY.id,
            client_game_id: `web-daily-${PACK_DAY.id}`,
            edition_code: PACK_DAY.code,
            board_entry_id: 801,
            score: acctSync.score,
            correct_count: acctSync.correct_count,
            cards_count: acctSync.cards_count,
            avg_miss: acctSync.avg_miss,
            step_times: PACK_DAY.steps.map(() => 5),
            meta_json: { source: "live", group_code: groupB, pack_version: "pv-a" },
            completed_at: "2020-05-12T12:00:00Z",
            answers: acctSync.answers,
          },
          games: [],
          daily_days_played: 1,
          daily_streak: 1,
        });
      }
      if (url.includes(`/api/guess/groups/${groupB}`)) {
        return mockJsonResponse(200, {
          ...makeBoard(PACK_DAY.id, groupB),
          pack_version: "pv-a",
          entries: [
            {
              entry_id: 801,
              nickname: "AcctNick",
              answers: acctAnswers,
              step_times: PACK_DAY.steps.map(() => 5),
              points: acctScore,
              step_points: acctSteps,
              total_time_seconds: 15,
            },
            {
              entry_id: 802,
              nickname: "LocalNick",
              answers: localAnswers,
              step_times: PACK_DAY.steps.map(() => 5),
              points: totalPoints(PACK_DAY, localEntry),
              step_points: PACK_DAY.steps.map((_, s) => stepScore(PACK_DAY, localEntry, s).points),
              total_time_seconds: 15,
            },
          ],
        });
      }
      return mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null });
    }) as unknown as typeof global.fetch;

    try {
      await act(async () => {
        root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupB} />);
      });
      await flushUi(10);

      const saved = loadGame(PACK_DAY);
      expect(saved?.groupEntries?.[groupB]).toEqual({
        entryId: 801,
        entryKey: null,
        nickname: null,
        ownerUid: "u-544-mix",
      });

      const all15Btn = host.querySelector('[data-testid="share-mode-all15"]') as HTMLButtonElement | null;
      if (all15Btn) await act(async () => { all15Btn.click(); });
      const shareBtn = host.querySelector('[data-testid="share-panel"] button') as HTMLButtonElement | null;
      if (shareBtn) {
        await act(async () => { shareBtn.click(); });
        await flushUi(4);
        for (const u of shareUrls) {
          expect(u).not.toContain("n=LocalNick");
        }
      }
    } finally {
      Object.defineProperty(navigator, "share", { value: origShare, configurable: true });
    }
  });

  it("PRE_544_MASTER_UPGRADE: groupCode without confirmed entryId requires explicit Add on reopen, while confirmed entryId stays joined", async () => {
    const groupCode = "grp_legacy_544";
    const localEntry = makeCompletedEntry(PACK_DAY, "You");
    const answers = localEntry.guesses as number[];
    const score = totalPoints(PACK_DAY, localEntry);
    const steps = PACK_DAY.steps.map((_, s) => stepScore(PACK_DAY, localEntry, s).points);

    // Case 1: legacy storage with groupCode + joinedGroups (NO entryId receipt), signed out, both versions absent
    localStorage.setItem(
      `bainluck_guess_v1:${PACK_DAY.id}`,
      JSON.stringify({
        packId: PACK_DAY.id,
        groupCode,
        joinedGroups: [groupCode],
        boardNickname: "Maya",
        phase: "results",
        index: PACK_DAY.cards.length - 1,
        turn: 0,
        here: [localEntry],
        link: [],
      }),
    );

    const parsedUnconfirmed = loadGame(PACK_DAY);
    // Even if raw.joinedGroups carried an unconfirmed code, ChanceGame filters it to confirmed entryId receipts.
    expect(parsedUnconfirmed?.boardEntryId ?? null).toBeNull();

    let postCount = 0;
    global.fetch = jest.fn(async (url: RequestInfo | URL, init?: RequestInit) => {
      const u = String(url);
      if (u.includes(`/api/guess/groups/${groupCode}/entries`) && init?.method === "POST") {
        postCount += 1;
        return mockJsonResponse(201, {
          day: PACK_DAY.id,
          edition_code: PACK_DAY.code,
          group_code: groupCode,
          entry_key: "ek-901",
          me: {
            entry_id: 901,
            nickname: "Maya",
            answers,
            step_times: PACK_DAY.steps.map(() => 5),
            points: score,
            step_points: steps,
            total_time_seconds: 15,
          },
          entries: [
            {
              entry_id: 901,
              nickname: "Maya",
              answers,
              step_times: PACK_DAY.steps.map(() => 5),
              points: score,
              step_points: steps,
              total_time_seconds: 15,
            },
          ],
        });
      }
      if (u.includes(`/api/guess/groups/${groupCode}`)) {
        return mockJsonResponse(200, {
          day: PACK_DAY.id,
          edition_code: PACK_DAY.code,
          group_code: groupCode,
          entries: [],
        });
      }
      return mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null });
    }) as unknown as typeof global.fetch;

    await act(async () => {
      root.render(<ChanceGame pack={PACK_DAY} initialGroupCode={groupCode} />);
    });
    await flushUi(8);

    const addBtn = host.querySelector('[data-testid="add-my-game-btn"]') as HTMLButtonElement | null;
    expect(addBtn).not.toBeNull();
    expect(postCount).toBe(0);

    await act(async () => {
      addBtn?.click();
    });
    await flushUi(8);
    expect(postCount).toBe(1);

    // Case 2: confirmed entryId receipt on legacy master save stays joined with zero duplicate POSTs.
    await act(async () => {
      root.unmount();
    });
    host.remove();
    host = document.createElement("div");
    document.body.appendChild(host);
    root = createRoot(host);
    postCount = 0;

    localStorage.setItem(
      `bainluck_guess_v1:${PACK_DAY.id}`,
      JSON.stringify({
        packId: PACK_DAY.id,
        groupCode,
        boardEntryId: 901,
        boardNickname: "Maya",
        phase: "results",
        index: PACK_DAY.cards.length - 1,
        turn: 0,
        here: [localEntry],
        link: [],
      }),
    );
    expect(loadGame(PACK_DAY)?.joinedGroups).toEqual([groupCode]);

    await act(async () => {
      root.render(<ChanceGame pack={PACK_DAY} initialGroupCode={groupCode} />);
    });
    await flushUi(8);

    expect(host.querySelector('[data-testid="add-my-game-btn"]')).toBeNull();
    expect(postCount).toBe(0);
  });

  it("NAMED_RETURN_A_B_A: preserves per-group named player receipts across A -> B -> A reopen without repeat Add or POST", async () => {
    const groupA = "grp_named_a";
    const groupB = "grp_named_b";
    const p1 = makeCompletedEntry(PACK_DAY, "Maya");
    const p2 = { ...makeCompletedEntry(PACK_DAY, "Devon"), times: PACK_DAY.steps.map(() => 6) };
    const mkRow = (id: number, p: ReturnType<typeof makeCompletedEntry>) => ({
      entry_id: id,
      nickname: p.name,
      answers: p.guesses as number[],
      step_times: p.times,
      points: totalPoints(PACK_DAY, p),
      step_points: PACK_DAY.steps.map((_, s) => stepScore(PACK_DAY, p, s).points),
      total_time_seconds: p.times.reduce((a, b) => a + b, 0),
    });

    const boardA: Array<ReturnType<typeof mkRow>> = [];
    const boardB: Array<ReturnType<typeof mkRow>> = [];
    let postCountA = 0;
    let postCountB = 0;
    let nextIdA = 101;
    let nextIdB = 201;

    saveGame({
      packId: PACK_DAY.id,
      packVersion: "pv-a",
      phase: "results",
      index: PACK_DAY.cards.length - 1,
      turn: 0,
      here: [p1, p2],
      link: [],
    });

    global.fetch = jest.fn(async (url: RequestInfo | URL, init?: RequestInit) => {
      const u = String(url);
      if (u.includes(`/api/guess/groups/${groupA}/entries`) && init?.method === "POST") {
        postCountA += 1;
        const body = JSON.parse(String(init.body)) as { nickname: string };
        const p = body.nickname === "Maya" ? p1 : p2;
        const row = mkRow(nextIdA++, p);
        boardA.push(row);
        return mockJsonResponse(201, { day: PACK_DAY.id, edition_code: PACK_DAY.code, group_code: groupA, pack_version: "pv-a", entry_id: row.entry_id, me: row, entries: [...boardA] });
      }
      if (u.includes(`/api/guess/groups/${groupB}/entries`) && init?.method === "POST") {
        postCountB += 1;
        const body = JSON.parse(String(init.body)) as { nickname: string };
        const p = body.nickname === "Maya" ? p1 : p2;
        const row = mkRow(nextIdB++, p);
        boardB.push(row);
        return mockJsonResponse(201, { day: PACK_DAY.id, edition_code: PACK_DAY.code, group_code: groupB, pack_version: "pv-a", entry_id: row.entry_id, me: row, entries: [...boardB] });
      }
      if (u.includes(`/api/guess/groups/${groupA}`)) {
        return mockJsonResponse(200, { day: PACK_DAY.id, edition_code: PACK_DAY.code, group_code: groupA, pack_version: "pv-a", entries: [...boardA] });
      }
      if (u.includes(`/api/guess/groups/${groupB}`)) {
        return mockJsonResponse(200, { day: PACK_DAY.id, edition_code: PACK_DAY.code, group_code: groupB, pack_version: "pv-a", entries: [...boardB] });
      }
      return mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null });
    }) as unknown as typeof global.fetch;

    const remount = async (gCode: string) => {
      await act(async () => { root.unmount(); });
      host.remove();
      host = document.createElement("div");
      document.body.appendChild(host);
      root = createRoot(host);
      await act(async () => {
        root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={gCode} />);
      });
      await flushUi(10);
    };

    // Open A -> Add
    await act(async () => {
      root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupA} />);
    });
    await flushUi(8);
    await act(async () => {
      (host.querySelector('[data-testid="add-my-game-btn"]') as HTMLButtonElement).click();
    });
    await flushUi(10);
    expect(postCountA).toBe(2);

    // Open B -> Add
    await remount(groupB);
    await act(async () => {
      (host.querySelector('[data-testid="add-my-game-btn"]') as HTMLButtonElement).click();
    });
    await flushUi(10);
    expect(postCountB).toBe(2);

    const savedAfterB = loadGame(PACK_DAY);
    expect(savedAfterB?.groupEntries?.[groupA]?.playerEntryIds).toEqual({ maya: 101, devon: 102 });
    expect(savedAfterB?.groupEntries?.[groupB]?.playerEntryIds).toEqual({ maya: 201, devon: 202 });

    // Reopen A -> stays joined, NO Add button, ZERO redundant POSTs, A's IDs rebound.
    postCountA = 0;
    await remount(groupA);
    expect(host.querySelector('[data-testid="add-my-game-btn"]')).toBeNull();
    expect(postCountA).toBe(0);
    expect(loadGame(PACK_DAY)?.here.map((p) => p.entryId)).toEqual([101, 102]);
  });

  it("ACCOUNT_CHANGE_A_TO_B: drops prior account A receipt when switching to account 2 confirmed only in B", async () => {
    const groupA = "grp_acct_a";
    const groupB = "grp_acct_b";
    const e1 = makeCompletedEntry(PACK_DAY, "You");
    const e2 = {
      ...makeCompletedEntry(PACK_DAY, "You"),
      guesses: PACK_DAY.cards.map((c, idx) => (idx === 0 && c.kind === "side" ? (fullGuess(c) === 0 ? 1 : 0) : fullGuess(c))),
    };
    const mkAcctDaily = (entry: ReturnType<typeof makeCompletedEntry>, gCode: string, eId: number) => {
      const built = buildDailySyncPayload(PACK_DAY, entry, {
        editionCode: PACK_DAY.code,
        packVersion: "pv-a",
        boardEntryId: eId,
        groupCode: gCode,
        source: "live",
      });
      return {
        id: eId,
        game_kind: "daily",
        day_pt: PACK_DAY.id,
        client_game_id: `web-daily-${PACK_DAY.id}`,
        edition_code: PACK_DAY.code,
        board_entry_id: eId,
        score: built.score,
        correct_count: built.correct_count,
        cards_count: built.cards_count,
        avg_miss: built.avg_miss,
        step_times: entry.times,
        meta_json: { source: "live", group_code: gCode, pack_version: "pv-a" },
        completed_at: "2020-05-12T12:00:00Z",
        answers: built.answers,
      };
    };

    const publicBoardEntryIds: string[] = [];
    let currentAcct = 1;
    mockAuthState = {
      ...mockAuthState,
      isAuthenticated: true,
      user: { uid: "acct-1", email: "one@example.com" },
      getToken: jest.fn(async () => "tok-1"),
    };

    global.fetch = jest.fn(async (url: RequestInfo | URL) => {
      const u = String(url);
      if (u.includes("/api/guess/me/games")) {
        return mockJsonResponse(200, {
          daily_played: true,
          daily_streak: 1,
          daily_game: currentAcct === 1 ? mkAcctDaily(e1, groupA, 301) : mkAcctDaily(e2, groupB, 402),
        });
      }
      if (u.includes("/api/guess/board")) {
        const m = u.match(/entry_id=(\d+)/);
        if (m) publicBoardEntryIds.push(m[1]);
        return mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null });
      }
      if (u.includes(`/api/guess/groups/${groupA}`)) {
        return mockJsonResponse(200, {
          day: PACK_DAY.id,
          edition_code: PACK_DAY.code,
          group_code: groupA,
          pack_version: "pv-a",
          entries: [
            {
              entry_id: 301,
              nickname: "Player 301",
              answers: e1.guesses as number[],
              step_times: e1.times,
              points: totalPoints(PACK_DAY, e1),
              step_points: PACK_DAY.steps.map((_, s) => stepScore(PACK_DAY, e1, s).points),
              total_time_seconds: 15,
            },
          ],
        });
      }
      return mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null });
    }) as unknown as typeof global.fetch;

    await act(async () => {
      root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupA} />);
    });
    await flushUi(10);
    expect(host.querySelector('[data-testid="add-my-game-btn"]')).toBeNull();

    // Sign out, then switch to account 2 (confirmed only in B) while A remains open.
    publicBoardEntryIds.length = 0;
    currentAcct = 2;
    mockAuthState = {
      ...mockAuthState,
      isAuthenticated: true,
      user: { uid: "acct-2", email: "two@example.com" },
      getToken: jest.fn(async () => "tok-2"),
    };
    await act(async () => {
      root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupA} />);
    });
    await flushUi(10);

    expect(host.querySelector('[data-testid="add-my-game-btn"]')).not.toBeNull();
    expect(publicBoardEntryIds).not.toContain("301");
    expect(host.querySelector('[data-testid="save-pack-changed-restart"]')).toBeNull();
  });

  it("NAMED_CARRY_SIGNED_IN: includes group_code when carrying a confirmed named game into a new account", async () => {
    const groupCode = "grp_carry_named";
    const maya = makeCompletedEntry(PACK_DAY, "Maya");
    const mayaScore = totalPoints(PACK_DAY, maya);
    const mayaSteps = PACK_DAY.steps.map((_, s) => stepScore(PACK_DAY, maya, s).points);
    const carryPayloads: Array<Record<string, unknown>> = [];

    saveGame({
      packId: PACK_DAY.id,
      packVersion: "pv-a",
      phase: "results",
      index: PACK_DAY.cards.length - 1,
      turn: 0,
      here: [maya],
      link: [],
    });

    global.fetch = jest.fn(async (url: RequestInfo | URL, init?: RequestInit) => {
      const u = String(url);
      if (u.includes(`/api/guess/groups/${groupCode}/entries`) && init?.method === "POST") {
        const row = {
          entry_id: 505,
          nickname: "Maya",
          answers: maya.guesses as number[],
          step_times: maya.times,
          points: mayaScore,
          step_points: mayaSteps,
          total_time_seconds: 15,
        };
        return mockJsonResponse(201, { day: PACK_DAY.id, edition_code: PACK_DAY.code, group_code: groupCode, pack_version: "pv-a", entry_id: 505, me: row, entries: [row] });
      }
      if (u.includes("/api/guess/me/games") && init?.method === "POST") {
        const parsed = JSON.parse(String(init.body)) as { games?: Array<Record<string, unknown>> };
        carryPayloads.push(...(parsed.games ?? []));
        return mockJsonResponse(200, { results: [{ status: "saved" }] });
      }
      if (u.includes("/api/guess/me/games")) {
        return mockJsonResponse(200, { daily_played: false, daily_streak: 0, daily_game: null });
      }
      if (u.includes(`/api/guess/groups/${groupCode}`)) {
        return mockJsonResponse(200, { day: PACK_DAY.id, edition_code: PACK_DAY.code, group_code: groupCode, pack_version: "pv-a", entries: [] });
      }
      return mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null });
    }) as unknown as typeof global.fetch;

    await act(async () => {
      root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupCode} />);
    });
    await flushUi(8);
    await act(async () => {
      (host.querySelector('[data-testid="add-my-game-btn"]') as HTMLButtonElement).click();
    });
    await flushUi(10);

    mockAuthState = {
      ...mockAuthState,
      isAuthenticated: true,
      user: { uid: "acct-carry", email: "carry@example.com" },
      getToken: jest.fn(async () => "tok-carry"),
    };
    await act(async () => {
      root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupCode} />);
    });
    await flushUi(10);

    expect(carryPayloads.length).toBeGreaterThanOrEqual(1);
    const meta = carryPayloads[0]?.meta_json as Record<string, unknown> | undefined;
    expect(meta?.group_code).toBe(groupCode);
    expect(carryPayloads[0]?.board_entry_id).toBe(505);
  });

  it("UNRELATED_MATCHING_PEER_A: never uses or adopts matching peers in A when account is confirmed only in B", async () => {
    const groupA = "grp_peer_a544";
    const groupB = "grp_peer_b544";
    const entry = makeCompletedEntry(PACK_DAY, "You");
    const synced = buildDailySyncPayload(PACK_DAY, entry, {
      editionCode: PACK_DAY.code,
      packVersion: "pv-a",
      boardEntryId: 402,
      groupCode: groupB,
      source: "live",
    });
    const entryScore = totalPoints(PACK_DAY, entry);
    const entrySteps = PACK_DAY.steps.map((_, s) => stepScore(PACK_DAY, entry, s).points);

    for (const peerCount of [1, 2]) {
      window.localStorage.clear();
      const peers = Array.from({ length: peerCount }, (_, idx) => ({
        entry_id: 777 + idx,
        nickname: `Peer ${idx + 1}`,
        answers: entry.guesses as number[],
        step_times: entry.times.map((t) => Math.round(t)),
        points: entryScore,
        step_points: entrySteps,
        total_time_seconds: entry.times.reduce((a, t) => a + Math.round(t), 0),
      }));
      const publicBoardEntryIds: string[] = [];
      let postsToA = 0;

      mockAuthState = {
        ...mockAuthState,
        isAuthenticated: true,
        user: { uid: "acct-peer-b", email: "peer-b@example.com" },
        getToken: jest.fn(async () => "tok-peer-b"),
      };

      global.fetch = jest.fn(async (url: RequestInfo | URL, init?: RequestInit) => {
        const u = String(url);
        if (u.includes("/api/guess/me/games")) {
          return mockJsonResponse(200, {
            day_pt: PACK_DAY.id,
            daily_played: true,
            daily_streak: 1,
            daily_game: {
              id: 402,
              game_kind: "daily",
              day_pt: PACK_DAY.id,
              client_game_id: `web-daily-${PACK_DAY.id}-b`,
              edition_code: PACK_DAY.code,
              board_entry_id: 402,
              score: synced.score,
              correct_count: synced.correct_count,
              cards_count: synced.cards_count,
              avg_miss: synced.avg_miss,
              step_times: synced.step_times,
              meta_json: synced.meta_json,
              completed_at: "2020-05-12T12:00:00Z",
              answers: synced.answers,
            },
            games: [],
            daily_days_played: 1,
            daily_streak_best: 1,
          });
        }
        if (u.includes("/api/guess/board")) {
          const m = u.match(/entry_id=(\d+)/);
          if (m) publicBoardEntryIds.push(m[1]);
          return mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null });
        }
        if (u.includes(`/api/guess/groups/${groupA}/entries`) && init?.method === "POST") {
          postsToA += 1;
          const body = JSON.parse(String(init.body)) as { nickname: string };
          const row = {
            entry_id: 901,
            nickname: body.nickname,
            answers: entry.guesses as number[],
            step_times: entry.times.map((t) => Math.round(t)),
            points: entryScore,
            step_points: entrySteps,
            total_time_seconds: entry.times.reduce((a, t) => a + Math.round(t), 0),
          };
          return mockJsonResponse(201, {
            day: PACK_DAY.id,
            edition_code: PACK_DAY.code,
            group_code: groupA,
            pack_version: "pv-a",
            entry_id: 901,
            entry_key: "key-a-901",
            me: row,
            entries: [...peers, row],
          });
        }
        if (u.includes(`/api/guess/groups/${groupA}`)) {
          return mockJsonResponse(200, {
            day: PACK_DAY.id,
            edition_code: PACK_DAY.code,
            group_code: groupA,
            pack_version: "pv-a",
            entries: peers,
          });
        }
        return mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null });
      }) as unknown as typeof global.fetch;

      await act(async () => {
        root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupA} />);
      });
      await flushUi(10);

      expect(publicBoardEntryIds).not.toContain("777");
      expect(publicBoardEntryIds).not.toContain("778");
      const addBtn = host.querySelector('[data-testid="add-my-game-btn"]') as HTMLButtonElement | null;
      expect(addBtn).not.toBeNull();

      await act(async () => {
        addBtn!.click();
      });
      await flushUi(10);

      expect(postsToA).toBe(1);
      expect(loadGame(PACK_DAY)?.groupEntries?.[groupA]?.entryId).toBe(901);
      expect(loadGame(PACK_DAY)?.groupEntries?.[groupA]?.entryKey).toBe("key-a-901");

      await act(async () => {
        root.unmount();
      });
      root = createRoot(host);
    }
  });

  it("SAME_ACCOUNT_RELOAD_B: preserves independent B receipt with entryKey across reloads and rejects it for another account", async () => {
    const groupA = "grp_same_a544";
    const groupB = "grp_same_b544";
    const entry = makeCompletedEntry(PACK_DAY, "You");
    const synced = buildDailySyncPayload(PACK_DAY, entry, {
      editionCode: PACK_DAY.code,
      packVersion: "pv-a",
      boardEntryId: 301,
      groupCode: groupA,
      source: "live",
    });
    const entryScore = totalPoints(PACK_DAY, entry);
    const entrySteps = PACK_DAY.steps.map((_, s) => stepScore(PACK_DAY, entry, s).points);
    const bRow = {
      entry_id: 602,
      nickname: "Maya",
      answers: entry.guesses as number[],
      step_times: entry.times.map((t) => Math.round(t)),
      points: entryScore,
      step_points: entrySteps,
      total_time_seconds: entry.times.reduce((a, t) => a + Math.round(t), 0),
    };
    let postsToB = 0;
    let activeAcct = "acct-same-1";

    mockAuthState = {
      ...mockAuthState,
      isAuthenticated: true,
      user: { uid: activeAcct, email: "same1@example.com" },
      getToken: jest.fn(async () => `tok-${activeAcct}`),
    };

    global.fetch = jest.fn(async (url: RequestInfo | URL, init?: RequestInit) => {
      const u = String(url);
      if (u.includes("/api/guess/me/games")) {
        return mockJsonResponse(200, {
          day_pt: PACK_DAY.id,
          daily_played: true,
          daily_streak: 1,
          daily_game: {
            id: 301,
            game_kind: "daily",
            day_pt: PACK_DAY.id,
            client_game_id: `web-daily-${PACK_DAY.id}-same`,
            edition_code: PACK_DAY.code,
            board_entry_id: 301,
            score: synced.score,
            correct_count: synced.correct_count,
            cards_count: synced.cards_count,
            avg_miss: synced.avg_miss,
            step_times: synced.step_times,
            meta_json: synced.meta_json,
            completed_at: "2020-05-12T12:00:00Z",
            answers: synced.answers,
          },
          games: [],
          daily_days_played: 1,
        });
      }
      if (u.includes(`/api/guess/groups/${groupB}/entries`) && init?.method === "POST") {
        postsToB += 1;
        return mockJsonResponse(201, {
          day: PACK_DAY.id,
          edition_code: PACK_DAY.code,
          group_code: groupB,
          pack_version: "pv-a",
          entry_id: 602,
          entry_key: "key-b-602",
          me: bRow,
          entries: [bRow],
        });
      }
      if (u.includes(`/api/guess/groups/${groupB}`)) {
        return mockJsonResponse(200, {
          day: PACK_DAY.id,
          edition_code: PACK_DAY.code,
          group_code: groupB,
          pack_version: "pv-a",
          entries: postsToB > 0 ? [bRow] : [],
        });
      }
      if (u.includes(`/api/guess/groups/${groupA}`)) {
        return mockJsonResponse(200, {
          day: PACK_DAY.id,
          edition_code: PACK_DAY.code,
          group_code: groupA,
          pack_version: "pv-a",
          entries: [{ ...bRow, entry_id: 301, nickname: "MayaA" }],
        });
      }
      return mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null });
    }) as unknown as typeof global.fetch;

    // 1. Open B, tap Add, receive entry 602 + key-b-602 while account readback points at A.
    await act(async () => {
      root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupB} />);
    });
    await flushUi(10);
    await act(async () => {
      (host.querySelector('[data-testid="add-my-game-btn"]') as HTMLButtonElement).click();
    });
    await flushUi(10);
    expect(postsToB).toBe(1);
    expect(loadGame(PACK_DAY)?.groupEntries?.[groupB]).toMatchObject({
      entryId: 602,
      entryKey: "key-b-602",
      ownerUid: "acct-same-1",
    });

    // 2. Reopen B directly: B stays joined with entryKey preserved and 0 extra POSTs.
    await act(async () => {
      root.unmount();
    });
    root = createRoot(host);
    await act(async () => {
      root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupB} />);
    });
    await flushUi(10);
    expect(postsToB).toBe(1);
    expect(host.querySelector('[data-testid="add-my-game-btn"]')).toBeNull();
    expect(loadGame(PACK_DAY)?.groupEntries?.[groupB]).toMatchObject({
      entryId: 602,
      entryKey: "key-b-602",
      ownerUid: "acct-same-1",
    });

    // 3. Visit A, then reopen B: B still stays joined with entryKey preserved and 0 extra POSTs.
    await act(async () => {
      root.unmount();
    });
    root = createRoot(host);
    await act(async () => {
      root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupA} />);
    });
    await flushUi(10);
    await act(async () => {
      root.unmount();
    });
    root = createRoot(host);
    await act(async () => {
      root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupB} />);
    });
    await flushUi(10);
    expect(postsToB).toBe(1);
    expect(host.querySelector('[data-testid="add-my-game-btn"]')).toBeNull();
    expect(loadGame(PACK_DAY)?.groupEntries?.[groupB]).toMatchObject({
      entryId: 602,
      entryKey: "key-b-602",
      ownerUid: "acct-same-1",
    });

    // 4. Switch to a different account and open B: acct-same-1's receipt is rejected and Add appears.
    activeAcct = "acct-other-2";
    mockAuthState = {
      ...mockAuthState,
      isAuthenticated: true,
      user: { uid: activeAcct, email: "other2@example.com" },
      getToken: jest.fn(async () => `tok-${activeAcct}`),
    };
    await act(async () => {
      root.unmount();
    });
    root = createRoot(host);
    await act(async () => {
      root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupB} />);
    });
    await flushUi(10);
    expect(host.querySelector('[data-testid="add-my-game-btn"]')).not.toBeNull();
  });

  it("PARTIAL_SAVE_RETRY_MISSING_PLAYER: keeps first player receipt, keeps Add visible, and retries only missing player in both orders", async () => {
    for (const order of [["Maya", "Devon"], ["Devon", "Maya"]] as const) {
      window.localStorage.clear();
      const groupCode = `grp_part_${order[0].toLowerCase()}`;
      const pFirst = makeCompletedEntry(PACK_DAY, order[0]);
      const pSecond = makeCompletedEntry(PACK_DAY, order[1]);
      const mayaEntry = order[0] === "Maya" ? pFirst : pSecond;
      const devonEntry = order[0] === "Devon" ? pFirst : pSecond;
      const makeRow = (id: number, e: typeof mayaEntry) => ({
        entry_id: id,
        nickname: e.name,
        answers: e.guesses as number[],
        step_times: e.times.map((t) => Math.round(t)),
        points: totalPoints(PACK_DAY, e),
        step_points: PACK_DAY.steps.map((_, s) => stepScore(PACK_DAY, e, s).points),
        total_time_seconds: e.times.reduce((a, t) => a + Math.round(t), 0),
      });
      const mayaRow = makeRow(801, mayaEntry);
      const devonRow = makeRow(802, devonEntry);

      saveGame({
        packId: PACK_DAY.id,
        packVersion: "pv-a",
        groupCode,
        joinedGroups: [],
        groupEntries: {
          [groupCode]: {
            entryId: 801,
            entryKey: null,
            nickname: "Maya",
            answers: mayaEntry.guesses as number[],
            playerEntryIds: { maya: 801 },
          },
        },
        boardEntryId: 801,
        boardNickname: "Maya",
        phase: "results",
        index: PACK_DAY.cards.length - 1,
        turn: 0,
        here: [
          order[0] === "Maya" ? { ...pFirst, entryId: 801 } : pFirst,
          order[1] === "Maya" ? { ...pSecond, entryId: 801 } : pSecond,
        ],
        link: [],
      });

      const postedNames: string[] = [];
      let boardEntries = [mayaRow];
      global.fetch = jest.fn(async (url: RequestInfo | URL, init?: RequestInit) => {
        const u = String(url);
        if (u.includes(`/api/guess/groups/${groupCode}/entries`) && init?.method === "POST") {
          const parsed = JSON.parse(String(init.body)) as { nickname: string };
          postedNames.push(parsed.nickname);
          boardEntries = [mayaRow, devonRow];
          return mockJsonResponse(201, {
            day: PACK_DAY.id,
            edition_code: PACK_DAY.code,
            group_code: groupCode,
            pack_version: "pv-a",
            entry_id: 802,
            me: devonRow,
            entries: boardEntries,
          });
        }
        if (u.includes(`/api/guess/groups/${groupCode}`)) {
          return mockJsonResponse(200, {
            day: PACK_DAY.id,
            edition_code: PACK_DAY.code,
            group_code: groupCode,
            pack_version: "pv-a",
            entries: boardEntries,
          });
        }
        return mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null });
      }) as unknown as typeof global.fetch;

      await act(async () => {
        root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupCode} />);
      });
      await flushUi(10);

      const addBtn = host.querySelector('[data-testid="add-my-game-btn"]') as HTMLButtonElement | null;
      expect(addBtn).not.toBeNull();
      expect(postedNames).toEqual([]);

      await act(async () => {
        addBtn!.click();
      });
      await flushUi(10);

      expect(postedNames).toEqual(["Devon"]);
      expect(loadGame(PACK_DAY)?.groupEntries?.[groupCode]?.playerEntryIds).toEqual({
        maya: 801,
        devon: 802,
      });

      // Reload after both are saved: Joined appears, Add is hidden, 0 extra POSTs.
      await act(async () => {
        root.unmount();
      });
      root = createRoot(host);
      await act(async () => {
        root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupCode} />);
      });
      await flushUi(10);

      expect(host.querySelector('[data-testid="add-my-game-btn"]')).toBeNull();
      expect(postedNames).toEqual(["Devon"]);

      await act(async () => {
        root.unmount();
      });
      root = createRoot(host);
    }
  });

  it("ACCOUNT_SWITCH_DURING_ADD_BOTH_ORDERS: never assigns account 1's late C receipt to account 2 in either response order", async () => {
    for (const order of ["acct_first", "add_first"] as const) {
      window.localStorage.clear();
      const groupA = `grp_sw_a_${order}`;
      const groupB = `grp_sw_b_${order}`;
      const groupC = `grp_sw_c_${order}`;
      const e1 = makeCompletedEntry(PACK_DAY, "You");
      const e2 = {
      ...makeCompletedEntry(PACK_DAY, "You"),
      guesses: PACK_DAY.cards.map((c, idx) => (idx === 0 && c.kind === "side" ? (fullGuess(c) === 0 ? 1 : 0) : fullGuess(c))),
      times: e1.times.map((t) => t + 1),
    };
      const s1 = buildDailySyncPayload(PACK_DAY, e1, { editionCode: PACK_DAY.code, packVersion: "pv-a", boardEntryId: 301, groupCode: groupA, source: "live" });
      const s2 = buildDailySyncPayload(PACK_DAY, e2, { editionCode: PACK_DAY.code, packVersion: "pv-a", boardEntryId: 402, groupCode: groupB, source: "live" });
      const mkDaily = (id: number, s: typeof s1) => ({
        id,
        game_kind: "daily",
        day_pt: PACK_DAY.id,
        client_game_id: `web-daily-${PACK_DAY.id}-${id}`,
        edition_code: PACK_DAY.code,
        board_entry_id: id,
        score: s.score,
        correct_count: s.correct_count,
        cards_count: s.cards_count,
        avg_miss: s.avg_miss,
        step_times: s.step_times,
        meta_json: s.meta_json,
        completed_at: "2020-05-12T12:00:00Z",
        answers: s.answers,
      });
      const cRow = {
        entry_id: 955,
        nickname: "MayaC",
        answers: e1.guesses as number[],
        step_times: e1.times.map((t) => Math.round(t)),
        points: totalPoints(PACK_DAY, e1),
        step_points: PACK_DAY.steps.map((_, s) => stepScore(PACK_DAY, e1, s).points),
        total_time_seconds: e1.times.reduce((a, t) => a + Math.round(t), 0),
      };

      let activeUid = "acct-race-1";
      let resolveAdd: ((res: Response) => void) | null = null;
      let resolveAcct2: ((res: Response) => void) | null = null;
      const publicEntryIds: string[] = [];

      mockAuthState = {
        ...mockAuthState,
        isAuthenticated: true,
        user: { uid: activeUid, email: "r1@example.com" },
        getToken: jest.fn(async () => `tok-${activeUid}`),
      };

      global.fetch = jest.fn((url: RequestInfo | URL, init?: RequestInit) => {
        const u = String(url);
        if (u.includes("/api/guess/me/games")) {
          if (activeUid === "acct-race-1") {
            return Promise.resolve(mockJsonResponse(200, { day_pt: PACK_DAY.id, daily_played: true, daily_streak: 1, daily_game: mkDaily(301, s1), games: [], daily_days_played: 1 }));
          }
          return new Promise<Response>((resolve) => {
            resolveAcct2 = resolve;
          });
        }
        if (u.includes(`/api/guess/groups/${groupC}/entries`) && init?.method === "POST") {
          return new Promise<Response>((resolve) => {
            resolveAdd = resolve;
          });
        }
        if (u.includes(`/api/guess/groups/${groupC}`)) {
          return Promise.resolve(mockJsonResponse(200, { day: PACK_DAY.id, edition_code: PACK_DAY.code, group_code: groupC, pack_version: "pv-a", entries: [] }));
        }
        if (u.includes("/api/guess/board")) {
          const m = u.match(/entry_id=(\d+)/);
          if (m) publicEntryIds.push(m[1]);
          return Promise.resolve(mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null }));
        }
        return Promise.resolve(mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null }));
      }) as unknown as typeof global.fetch;

      await act(async () => {
        root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupC} />);
      });
      await flushUi(10);

      // Tap Add in Account 1; hold the POST reply.
      await act(async () => {
        (host.querySelector('[data-testid="add-my-game-btn"]') as HTMLButtonElement).click();
      });
      await flushUi(4);
      expect(resolveAdd).not.toBeNull();

      // Switch to Account 2 while Account 1's Add reply is still held.
      activeUid = "acct-race-2";
      mockAuthState = {
        ...mockAuthState,
        isAuthenticated: true,
        user: { uid: activeUid, email: "r2@example.com" },
        getToken: jest.fn(async () => `tok-${activeUid}`),
      };
      await act(async () => {
        root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupC} />);
      });
      await flushUi(6);
      expect(resolveAcct2).not.toBeNull();

      const releaseAdd = async () => {
        await act(async () => {
          resolveAdd!(mockJsonResponse(201, { day: PACK_DAY.id, edition_code: PACK_DAY.code, group_code: groupC, pack_version: "pv-a", entry_id: 955, entry_key: "key-c-955", me: cRow, entries: [cRow] }));
        });
        await flushUi(8);
      };
      const releaseAcct2 = async () => {
        await act(async () => {
          resolveAcct2!(mockJsonResponse(200, { day_pt: PACK_DAY.id, daily_played: true, daily_streak: 1, daily_game: mkDaily(402, s2), games: [], daily_days_played: 1 }));
        });
        await flushUi(10);
      };

      if (order === "acct_first") {
        await releaseAcct2();
        await releaseAdd();
      } else {
        await releaseAdd();
        await releaseAcct2();
      }

      expect(loadGame(PACK_DAY)?.groupEntries?.[groupC]?.entryId).toBeUndefined();
      expect(host.querySelector('[data-testid="add-my-game-btn"]')).not.toBeNull();

      // Reopen C under Account 2: Add remains and old C entry 955 is never requested.
      publicEntryIds.length = 0;
      await act(async () => {
        root.unmount();
      });
      root = createRoot(host);
      global.fetch = jest.fn(async (url: RequestInfo | URL) => {
        const u = String(url);
        if (u.includes("/api/guess/me/games")) {
          return mockJsonResponse(200, { day_pt: PACK_DAY.id, daily_played: true, daily_streak: 1, daily_game: mkDaily(402, s2), games: [], daily_days_played: 1 });
        }
        if (u.includes(`/api/guess/groups/${groupC}`)) {
          return mockJsonResponse(200, { day: PACK_DAY.id, edition_code: PACK_DAY.code, group_code: groupC, pack_version: "pv-a", entries: [cRow] });
        }
        if (u.includes("/api/guess/board")) {
          const m = u.match(/entry_id=(\d+)/);
          if (m) publicEntryIds.push(m[1]);
          return mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null });
        }
        return mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null });
      }) as unknown as typeof global.fetch;
      await act(async () => {
        root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupC} />);
      });
      await flushUi(10);

      expect(host.querySelector('[data-testid="add-my-game-btn"]')).not.toBeNull();
      expect(publicEntryIds).not.toContain("955");

      await act(async () => {
        root.unmount();
      });
      root = createRoot(host);
    }
  });

  it("SWITCH_BEFORE_ADD_TAP: refuses to submit account 1's local result after switching to account 2 while read is held", async () => {
    const groupA = "grp_pre_a544";
    const groupC = "grp_pre_c544";
    const e1 = makeCompletedEntry(PACK_DAY, "You");
    const e2 = {
      ...makeCompletedEntry(PACK_DAY, "You"),
      guesses: PACK_DAY.cards.map((c, idx) => (idx === 0 && c.kind === "side" ? (fullGuess(c) === 0 ? 1 : 0) : fullGuess(c))),
      times: e1.times.map((t) => t + 1),
    };
    const s1 = buildDailySyncPayload(PACK_DAY, e1, { editionCode: PACK_DAY.code, packVersion: "pv-a", boardEntryId: 301, groupCode: groupA, source: "live" });
    const s2 = buildDailySyncPayload(PACK_DAY, e2, { editionCode: PACK_DAY.code, packVersion: "pv-a", boardEntryId: 402, groupCode: groupA, source: "live" });
    const mkDaily = (id: number, s: typeof s1) => ({
      id,
      game_kind: "daily",
      day_pt: PACK_DAY.id,
      client_game_id: `web-daily-${PACK_DAY.id}-${id}`,
      edition_code: PACK_DAY.code,
      board_entry_id: id,
      score: s.score,
      correct_count: s.correct_count,
      cards_count: s.cards_count,
      avg_miss: s.avg_miss,
      step_times: s.step_times,
      meta_json: s.meta_json,
      completed_at: "2020-05-12T12:00:00Z",
      answers: s.answers,
    });

    let activeUid = "acct-pre-1";
    let postsToC = 0;
    let resolveAcct2: ((res: Response) => void) | null = null;

    mockAuthState = {
      ...mockAuthState,
      isAuthenticated: true,
      user: { uid: activeUid, email: "p1@example.com" },
      getToken: jest.fn(async () => `tok-${activeUid}`),
    };
    global.fetch = jest.fn((url: RequestInfo | URL, init?: RequestInit) => {
      const u = String(url);
      if (u.includes("/api/guess/me/games")) {
        if (activeUid === "acct-pre-1") {
          return Promise.resolve(mockJsonResponse(200, { day_pt: PACK_DAY.id, daily_played: true, daily_streak: 1, daily_game: mkDaily(301, s1), games: [], daily_days_played: 1 }));
        }
        return new Promise<Response>((resolve) => {
          resolveAcct2 = resolve;
        });
      }
      if (u.includes(`/api/guess/groups/${groupC}/entries`) && init?.method === "POST") {
        postsToC += 1;
        return Promise.resolve(mockJsonResponse(201, { day: PACK_DAY.id, edition_code: PACK_DAY.code, group_code: groupC, pack_version: "pv-a", entry_id: 999, entries: [] }));
      }
      if (u.includes(`/api/guess/groups/${groupC}`)) {
        return Promise.resolve(mockJsonResponse(200, { day: PACK_DAY.id, edition_code: PACK_DAY.code, group_code: groupC, pack_version: "pv-a", entries: [] }));
      }
      return Promise.resolve(mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null }));
    }) as unknown as typeof global.fetch;

    await act(async () => {
      root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupC} />);
    });
    await flushUi(10);

    // Switch to Account 2 while its read is held, then tap Add.
    activeUid = "acct-pre-2";
    mockAuthState = {
      ...mockAuthState,
      isAuthenticated: true,
      user: { uid: activeUid, email: "p2@example.com" },
      getToken: jest.fn(async () => `tok-${activeUid}`),
    };
    await act(async () => {
      root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupC} />);
    });
    await flushUi(6);
    expect(resolveAcct2).not.toBeNull();

    // While Account 2's read is held, the dead-end Add button is hidden (shows loading instead).
    expect(host.querySelector('[data-testid="add-my-game-btn"]')).toBeNull();
    expect(host.querySelector('[data-testid="account-sync-loading"]')).not.toBeNull();
    expect(postsToC).toBe(0);

    await act(async () => {
      resolveAcct2!(mockJsonResponse(200, { day_pt: PACK_DAY.id, daily_played: true, daily_streak: 1, daily_game: mkDaily(402, s2), games: [], daily_days_played: 1 }));
    });
    await flushUi(10);
    expect(postsToC).toBe(0);
    expect(host.querySelector('[data-testid="add-my-game-btn"]')).not.toBeNull();
  });

  it("SETTLED_SWITCH_VISIT_A_THEN_REOPEN_B: does not trigger false conflict when visiting B with account 1's receipt after switching via A", async () => {
    const groupA = "grp_set_a544";
    const groupB = "grp_set_b544";
    const e1 = makeCompletedEntry(PACK_DAY, "You");
    const e2 = {
      ...makeCompletedEntry(PACK_DAY, "You"),
      guesses: PACK_DAY.cards.map((c, idx) => (idx === 0 && c.kind === "side" ? (fullGuess(c) === 0 ? 1 : 0) : fullGuess(c))),
      times: e1.times.map((t) => t + 1),
    };
    const s2 = buildDailySyncPayload(PACK_DAY, e2, { editionCode: PACK_DAY.code, packVersion: "pv-a", boardEntryId: 402, groupCode: groupA, source: "live" });
    const rowB1 = {
      entry_id: 602,
      nickname: "MayaB",
      answers: e1.guesses as number[],
      step_times: e1.times.map((t) => Math.round(t)),
      points: totalPoints(PACK_DAY, e1),
      step_points: PACK_DAY.steps.map((_, s) => stepScore(PACK_DAY, e1, s).points),
      total_time_seconds: e1.times.reduce((a, t) => a + Math.round(t), 0),
    };
    const rowA2 = {
      entry_id: 402,
      nickname: "DevonA",
      answers: e2.guesses as number[],
      step_times: e2.times.map((t) => Math.round(t)),
      points: totalPoints(PACK_DAY, e2),
      step_points: PACK_DAY.steps.map((_, s) => stepScore(PACK_DAY, e2, s).points),
      total_time_seconds: e2.times.reduce((a, t) => a + Math.round(t), 0),
    };

    // Seed storage after Account 1 had A and independent B receipt.
    saveGame({
      packId: PACK_DAY.id,
      packVersion: "pv-a",
      groupCode: groupA,
      joinedGroups: [groupA, groupB],
      groupEntries: {
        [groupA]: { entryId: 301, entryKey: "k-a-301", nickname: "MayaA", answers: e1.guesses as number[], ownerUid: "acct-set-1" },
        [groupB]: { entryId: 602, entryKey: "k-b-602", nickname: "MayaB", answers: e1.guesses as number[], ownerUid: "acct-set-1" },
      },
      boardEntryId: 301,
      boardEntryKey: "k-a-301",
      boardNickname: "MayaA",
      phase: "results",
      index: PACK_DAY.cards.length - 1,
      turn: 0,
      here: [{ ...e1, entryId: 301 }],
      link: [],
    });

    mockAuthState = {
      ...mockAuthState,
      isAuthenticated: true,
      user: { uid: "acct-set-2", email: "set2@example.com" },
      getToken: jest.fn(async () => "tok-set-2"),
    };

    let resolveBAccountRead: ((res: Response) => void) | null = null;
    let holdBAccountRead = false;
    global.fetch = jest.fn((url: RequestInfo | URL) => {
      const u = String(url);
      if (u.includes("/api/guess/me/games")) {
        const body = {
          day_pt: PACK_DAY.id,
          daily_played: true,
          daily_streak: 1,
          daily_game: {
            id: 402,
            game_kind: "daily",
            day_pt: PACK_DAY.id,
            client_game_id: `web-daily-${PACK_DAY.id}-set2`,
            edition_code: PACK_DAY.code,
            board_entry_id: 402,
            score: s2.score,
            correct_count: s2.correct_count,
            cards_count: s2.cards_count,
            avg_miss: s2.avg_miss,
            step_times: s2.step_times,
            meta_json: s2.meta_json,
            completed_at: "2020-05-12T12:00:00Z",
            answers: s2.answers,
          },
          games: [],
          daily_days_played: 1,
        };
        if (holdBAccountRead) {
          return new Promise<Response>((resolve) => {
            resolveBAccountRead = () => resolve(mockJsonResponse(200, body));
          });
        }
        return Promise.resolve(mockJsonResponse(200, body));
      }
      if (u.includes(`/api/guess/groups/${groupA}`)) {
        return Promise.resolve(mockJsonResponse(200, { day: PACK_DAY.id, edition_code: PACK_DAY.code, group_code: groupA, pack_version: "pv-a", entries: [rowA2] }));
      }
      if (u.includes(`/api/guess/groups/${groupB}`)) {
        return Promise.resolve(mockJsonResponse(200, { day: PACK_DAY.id, edition_code: PACK_DAY.code, group_code: groupB, pack_version: "pv-a", entries: [rowB1] }));
      }
      return Promise.resolve(mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null }));
    }) as unknown as typeof global.fetch;

    // 1. Visit A under Account 2 first.
    await act(async () => {
      root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupA} />);
    });
    await flushUi(10);
    expect(host.querySelector('[data-testid="save-pack-changed-restart"]')).toBeNull();

    // 2. Reopen B with Account 2's read held so B's board GET resolves BEFORE account restoration.
    holdBAccountRead = true;
    await act(async () => {
      root.unmount();
    });
    root = createRoot(host);
    await act(async () => {
      root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupB} />);
    });
    await flushUi(8);
    expect(host.querySelector('[data-testid="save-pack-changed-restart"]')).toBeNull();
    expect(loadGame(PACK_DAY)?.packChanged).toBeFalsy();

    // Release Account 2's read: Add appears with zero false conflict.
    expect(resolveBAccountRead).not.toBeNull();
    await act(async () => {
      resolveBAccountRead!(mockJsonResponse(200, {}));
    });
    await flushUi(10);
    expect(host.querySelector('[data-testid="save-pack-changed-restart"]')).toBeNull();
    expect(host.querySelector('[data-testid="add-my-game-btn"]')).not.toBeNull();

    // 3. Reopen B a second time: still no false conflict and Add still visible.
    holdBAccountRead = false;
    await act(async () => {
      root.unmount();
    });
    root = createRoot(host);
    await act(async () => {
      root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupB} />);
    });
    await flushUi(10);
    expect(host.querySelector('[data-testid="save-pack-changed-restart"]')).toBeNull();
    expect(host.querySelector('[data-testid="add-my-game-btn"]')).not.toBeNull();
  });

  it("EMPTY_SECOND_ACCOUNT_NO_CARRY_OR_LIVE_SYNC: never carries or live-syncs account 1's result into an empty or failed-read account 2", async () => {
    const groupA = "grp_emp_a544";
    const groupC = "grp_emp_c544";
    const e1 = makeCompletedEntry(PACK_DAY, "You");
    const syncPosts: string[] = [];

    saveGame({
      packId: PACK_DAY.id,
      packVersion: "pv-a",
      groupCode: groupA,
      joinedGroups: [groupA],
      groupEntries: {
        [groupA]: { entryId: 301, entryKey: "k-a-301", nickname: "MayaA", answers: e1.guesses as number[], ownerUid: "acct-emp-1" },
      },
      boardEntryId: 301,
      boardEntryKey: "k-a-301",
      boardNickname: "MayaA",
      phase: "results",
      index: PACK_DAY.cards.length - 1,
      turn: 0,
      here: [{ ...e1, entryId: 301 }],
      link: [],
    });

    mockAuthState = {
      ...mockAuthState,
      isAuthenticated: true,
      user: { uid: "acct-emp-2", email: "emp2@example.com" },
      getToken: jest.fn(async () => "tok-emp-2"),
    };

    // Case 1: empty second account (daily_played: false).
    global.fetch = jest.fn(async (url: RequestInfo | URL, init?: RequestInit) => {
      const u = String(url);
      if (u.includes("/api/guess/me/games") && init?.method === "POST") {
        syncPosts.push(u);
        return mockJsonResponse(200, { results: [{ status: "saved" }] });
      }
      if (u.includes("/api/guess/me/games")) {
        return mockJsonResponse(200, { day_pt: PACK_DAY.id, daily_played: false, daily_streak: 0, daily_game: null, games: [] });
      }
      return mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null });
    }) as unknown as typeof global.fetch;

    await act(async () => {
      root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupA} />);
    });
    await flushUi(10);
    expect(syncPosts).toHaveLength(0);

    // Case 2: remount into pending invite C where account 2 read rejects (500) -> live sync must NOT send account 1's result.
    await act(async () => {
      root.unmount();
    });
    root = createRoot(host);
    global.fetch = jest.fn(async (url: RequestInfo | URL, init?: RequestInit) => {
      const u = String(url);
      if (u.includes("/api/guess/me/games") && init?.method === "POST") {
        syncPosts.push(u);
        return mockJsonResponse(200, { results: [{ status: "saved" }] });
      }
      if (u.includes("/api/guess/me/games")) {
        return mockJsonResponse(500, { detail: "boom" });
      }
      if (u.includes(`/api/guess/groups/${groupC}`)) {
        return mockJsonResponse(200, { day: PACK_DAY.id, edition_code: PACK_DAY.code, group_code: groupC, pack_version: "pv-a", entries: [] });
      }
      return mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null });
    }) as unknown as typeof global.fetch;

    await act(async () => {
      root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupC} />);
    });
    await flushUi(10);
    expect(syncPosts).toHaveLength(0);
  });

  it("PREMATURE_TAP_DURING_LOAD_DOES_NOT_BLOCK_READ: blocks first tap before bumping interaction gen so account 2 restores and submits cleanly on second tap", async () => {
    const groupA = "grp_tap_a544";
    const groupC = "grp_tap_c544";
    const e1 = makeCompletedEntry(PACK_DAY, "You");
    const e2 = {
      ...makeCompletedEntry(PACK_DAY, "You"),
      guesses: PACK_DAY.cards.map((c, idx) => (idx === 0 && c.kind === "side" ? (fullGuess(c) === 0 ? 1 : 0) : fullGuess(c))),
      times: e1.times.map((t) => t + 1),
    };
    const s1 = buildDailySyncPayload(PACK_DAY, e1, { editionCode: PACK_DAY.code, packVersion: "pv-a", boardEntryId: 301, groupCode: groupA, source: "live" });
    const s2 = buildDailySyncPayload(PACK_DAY, e2, { editionCode: PACK_DAY.code, packVersion: "pv-a", boardEntryId: 402, groupCode: groupA, source: "live" });
    const mkDaily = (id: number, s: typeof s1) => ({
      id,
      game_kind: "daily",
      day_pt: PACK_DAY.id,
      client_game_id: `web-daily-${PACK_DAY.id}-${id}`,
      edition_code: PACK_DAY.code,
      board_entry_id: id,
      score: s.score,
      correct_count: s.correct_count,
      cards_count: s.cards_count,
      avg_miss: s.avg_miss,
      step_times: s.step_times,
      meta_json: s.meta_json,
      completed_at: "2020-05-12T12:00:00Z",
      answers: s.answers,
    });

    let activeUid = "acct-tap-1";
    const submittedAnswers: number[][] = [];
    let resolveAcct2: ((res: Response) => void) | null = null;

    mockAuthState = {
      ...mockAuthState,
      isAuthenticated: true,
      user: { uid: activeUid, email: "tap1@example.com" },
      getToken: jest.fn(async () => `tok-${activeUid}`),
    };
    global.fetch = jest.fn((url: RequestInfo | URL, init?: RequestInit) => {
      const u = String(url);
      if (u.includes("/api/guess/me/games")) {
        if (activeUid === "acct-tap-1") {
          return Promise.resolve(mockJsonResponse(200, { day_pt: PACK_DAY.id, daily_played: true, daily_streak: 1, daily_game: mkDaily(301, s1), games: [], daily_days_played: 1 }));
        }
        return new Promise<Response>((resolve) => {
          resolveAcct2 = resolve;
        });
      }
      if (u.includes(`/api/guess/groups/${groupC}/entries`) && init?.method === "POST") {
        const body = JSON.parse(String(init.body)) as { nickname: string; answers: number[] };
        submittedAnswers.push(body.answers);
        const row = {
          entry_id: 970,
          nickname: body.nickname,
          answers: body.answers,
          step_times: e2.times.map((t) => Math.round(t)),
          points: totalPoints(PACK_DAY, e2),
          step_points: PACK_DAY.steps.map((_, s) => stepScore(PACK_DAY, e2, s).points),
          total_time_seconds: e2.times.reduce((a, t) => a + Math.round(t), 0),
        };
        return Promise.resolve(mockJsonResponse(201, { day: PACK_DAY.id, edition_code: PACK_DAY.code, group_code: groupC, pack_version: "pv-a", entry_id: 970, entry_key: "k-c-970", me: row, entries: [row] }));
      }
      if (u.includes(`/api/guess/groups/${groupC}`)) {
        return Promise.resolve(mockJsonResponse(200, { day: PACK_DAY.id, edition_code: PACK_DAY.code, group_code: groupC, pack_version: "pv-a", entries: [] }));
      }
      return Promise.resolve(mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null }));
    }) as unknown as typeof global.fetch;

    await act(async () => {
      root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupC} />);
    });
    await flushUi(10);

    // Switch to Account 2 (hold read) and tap Add prematurely.
    activeUid = "acct-tap-2";
    mockAuthState = {
      ...mockAuthState,
      isAuthenticated: true,
      user: { uid: activeUid, email: "tap2@example.com" },
      getToken: jest.fn(async () => `tok-${activeUid}`),
    };
    await act(async () => {
      root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupC} />);
    });
    await flushUi(6);
    // While Account 2's read is held, Add is hidden so Account 1's result cannot be clicked or block Account 2's read.
    expect(host.querySelector('[data-testid="add-my-game-btn"]')).toBeNull();
    expect(host.querySelector('[data-testid="account-sync-loading"]')).not.toBeNull();
    expect(submittedAnswers).toHaveLength(0);

    // Release Account 2 read: account 2 loads cleanly and second tap submits e2.
    await act(async () => {
      resolveAcct2!(mockJsonResponse(200, { day_pt: PACK_DAY.id, daily_played: true, daily_streak: 1, daily_game: mkDaily(402, s2), games: [], daily_days_played: 1 }));
    });
    await flushUi(10);
    await act(async () => {
      (host.querySelector('[data-testid="add-my-game-btn"]') as HTMLButtonElement).click();
    });
    await flushUi(10);
    expect(submittedAnswers).toEqual([e2.guesses]);
  });

  it("PUBLIC_REPLY_BEFORE_ACCOUNT_RESTORE_NO_FALSE_CONFLICT: ignores account 1's on-page or off-page public row before account 2 restores", async () => {
    for (const mode of ["on_page", "off_page_me"] as const) {
      window.localStorage.clear();
      const groupA = `grp_pub_a_${mode}`;
      const groupB = `grp_pub_b_${mode}`;
      const e1 = makeCompletedEntry(PACK_DAY, "You");
      const e2 = {
        ...makeCompletedEntry(PACK_DAY, "You"),
        guesses: PACK_DAY.cards.map((c, idx) => (idx === 0 && c.kind === "side" ? (fullGuess(c) === 0 ? 1 : 0) : fullGuess(c))),
        times: e1.times.map((t) => t + 1),
      };
      const s2 = buildDailySyncPayload(PACK_DAY, e2, { editionCode: PACK_DAY.code, packVersion: "pv-a", boardEntryId: 402, groupCode: groupA, source: "live" });
      const pubRow1 = {
        entry_id: 602,
        rank: 1,
        nickname: "MayaB",
        points: totalPoints(PACK_DAY, e1),
        step_points: PACK_DAY.steps.map((_, s) => stepScore(PACK_DAY, e1, s).points),
        total_time_seconds: e1.times.reduce((a, t) => a + Math.round(t), 0),
      };

      // Seed storage as if Account 2 visited A after Account 1 had A & B.
      saveGame({
        packId: PACK_DAY.id,
        packVersion: "pv-a",
        groupCode: groupA,
        joinedGroups: [groupA, groupB],
        groupEntries: {
          [groupA]: { entryId: 402, entryKey: "k-a-402", nickname: "DevonA", answers: e2.guesses as number[], ownerUid: "acct-pub-2" },
          [groupB]: { entryId: 602, entryKey: "k-b-602", nickname: "MayaB", answers: e1.guesses as number[], ownerUid: "acct-pub-1" },
        },
        boardEntryId: 402,
        boardEntryKey: "k-a-402",
        boardNickname: "DevonA",
        phase: "results",
        index: PACK_DAY.cards.length - 1,
        turn: 0,
        here: [{ ...e2, entryId: 402 }],
        link: [],
      });

      mockAuthState = {
        ...mockAuthState,
        isAuthenticated: true,
        user: { uid: "acct-pub-2", email: "pub2@example.com" },
        getToken: jest.fn(async () => "tok-pub-2"),
      };
      let resolveAcct2: ((res: Response) => void) | null = null;
      const acctBody = {
        day_pt: PACK_DAY.id,
        daily_played: true,
        daily_streak: 1,
        daily_game: {
          id: 402,
          game_kind: "daily",
          day_pt: PACK_DAY.id,
          client_game_id: `web-daily-${PACK_DAY.id}-pub2`,
          edition_code: PACK_DAY.code,
          board_entry_id: 402,
          score: s2.score,
          correct_count: s2.correct_count,
          cards_count: s2.cards_count,
          avg_miss: s2.avg_miss,
          step_times: s2.step_times,
          meta_json: s2.meta_json,
          completed_at: "2020-05-12T12:00:00Z",
          answers: s2.answers,
        },
        games: [],
        daily_days_played: 1,
      };
      let accountRestored = false;
      const requestedPublicEntryIds: string[] = [];
      global.fetch = jest.fn((url: RequestInfo | URL) => {
        const u = String(url);
        if (u.includes("/api/guess/me/games")) {
          return new Promise<Response>((resolve) => {
            resolveAcct2 = () => {
              accountRestored = true;
              resolve(mockJsonResponse(200, acctBody));
            };
          });
        }
        if (u.includes("/api/guess/board")) {
          const m = u.match(/entry_id=(\d+)/);
          requestedPublicEntryIds.push(m ? m[1] : "none");
          return Promise.resolve(mockJsonResponse(200, {
            entries: !accountRestored && mode === "on_page" ? [pubRow1] : [],
            total_count: 1,
            page: 1,
            total_pages: 1,
            me: !accountRestored && mode === "off_page_me" ? pubRow1 : null,
          }));
        }
        if (u.includes(`/api/guess/groups/${groupB}`)) {
          return Promise.resolve(mockJsonResponse(200, {
            day: PACK_DAY.id,
            edition_code: PACK_DAY.code,
            group_code: groupB,
            pack_version: "pv-a",
            entries: [{
              ...pubRow1,
              answers: e1.guesses as number[],
              step_times: e1.times.map((t) => Math.round(t)),
            }],
          }));
        }
        return Promise.resolve(mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null }));
      }) as unknown as typeof global.fetch;

      await act(async () => {
        root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupB} />);
      });
      await flushUi(8);
      expect(host.querySelector('[data-testid="save-pack-changed-restart"]')).toBeNull();

      await act(async () => {
        resolveAcct2!(mockJsonResponse(200, acctBody));
      });
      await flushUi(10);
      expect(host.querySelector('[data-testid="save-pack-changed-restart"]')).toBeNull();
      expect(host.querySelector('[data-testid="add-my-game-btn"]')).not.toBeNull();
      expect(requestedPublicEntryIds).not.toContain("602");

      await act(async () => {
        root.unmount();
      });
      root = createRoot(host);
    }
  });

  it("STANDALONE_OWNER_NO_BOARD_ID: preserves resultOwnerUid without a board ID so account 2 never carries or live-syncs it", async () => {
    const groupC = "grp_noid_c544";
    const e1 = makeCompletedEntry(PACK_DAY, "You");
    const s1 = buildDailySyncPayload(PACK_DAY, e1, { editionCode: PACK_DAY.code, packVersion: "pv-a", boardEntryId: null, groupCode: null, source: "live" });
    const outboundSync: string[] = [];

    mockAuthState = {
      ...mockAuthState,
      isAuthenticated: true,
      user: { uid: "acct-noid-1", email: "n1@example.com" },
      getToken: jest.fn(async () => "tok-n1"),
    };
    global.fetch = jest.fn(async (url: RequestInfo | URL, init?: RequestInit) => {
      const u = String(url);
      if (u.includes("/api/guess/me/games") && init?.method === "POST") {
        outboundSync.push(u);
        return mockJsonResponse(200, { results: [{ status: "saved" }] });
      }
      if (u.includes("/api/guess/me/games")) {
        return mockJsonResponse(200, {
          day_pt: PACK_DAY.id,
          daily_played: true,
          daily_streak: 1,
          daily_game: {
            id: 101,
            game_kind: "daily",
            day_pt: PACK_DAY.id,
            client_game_id: `web-daily-${PACK_DAY.id}-n1`,
            edition_code: PACK_DAY.code,
            board_entry_id: null,
            score: s1.score,
            correct_count: s1.correct_count,
            cards_count: s1.cards_count,
            avg_miss: s1.avg_miss,
            step_times: s1.step_times,
            meta_json: { source: "live", pack_version: "pv-a" },
            completed_at: "2020-05-12T12:00:00Z",
            answers: s1.answers,
          },
          games: [],
          daily_days_played: 1,
        });
      }
      if (u.includes(`/api/guess/groups/${groupC}`)) {
        return mockJsonResponse(200, { day: PACK_DAY.id, edition_code: PACK_DAY.code, group_code: groupC, pack_version: "pv-a", entries: [] });
      }
      return mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null });
    }) as unknown as typeof global.fetch;

    // 1. Account 1 restores result with NO board_entry_id and leaves C pending.
    await act(async () => {
      root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupC} />);
    });
    await flushUi(10);
    expect(loadGame(PACK_DAY)?.resultOwnerUid).toBe("acct-noid-1");

    // 2. Unmount and reopen C as Account 2 on BOTH empty read and 500 read.
    for (const mode of ["empty", "error_500"] as const) {
      outboundSync.length = 0;
      await act(async () => {
        root.unmount();
      });
      root = createRoot(host);
      mockAuthState = {
        ...mockAuthState,
        isAuthenticated: true,
        user: { uid: "acct-noid-2", email: "n2@example.com" },
        getToken: jest.fn(async () => "tok-n2"),
      };
      global.fetch = jest.fn(async (url: RequestInfo | URL, init?: RequestInit) => {
        const u = String(url);
        if (u.includes("/api/guess/me/games") && init?.method === "POST") {
          outboundSync.push(u);
          return mockJsonResponse(200, { results: [{ status: "saved" }] });
        }
        if (u.includes("/api/guess/me/games")) {
          return mode === "empty"
            ? mockJsonResponse(200, { day_pt: PACK_DAY.id, daily_played: false, daily_streak: 0, daily_game: null, games: [] })
            : mockJsonResponse(500, { detail: "boom" });
        }
        if (u.includes(`/api/guess/groups/${groupC}`)) {
          return mockJsonResponse(200, { day: PACK_DAY.id, edition_code: PACK_DAY.code, group_code: groupC, pack_version: "pv-a", entries: [] });
        }
        return mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null });
      }) as unknown as typeof global.fetch;
      await act(async () => {
        root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupC} />);
      });
      await flushUi(10);
      expect(outboundSync).toHaveLength(0);
    }
  });

  it("EMPTY_AND_FAILED_SECOND_ACCOUNT_NO_DEAD_END: empty read resets to start screen; 503 read hides Add and offers Retry", async () => {
    const groupA = "grp_dead_a544";
    const groupC = "grp_dead_c544";
    const e1 = makeCompletedEntry(PACK_DAY, "You");
    const e2 = {
      ...makeCompletedEntry(PACK_DAY, "You"),
      guesses: PACK_DAY.cards.map((c, idx) => (idx === 0 && c.kind === "side" ? (fullGuess(c) === 0 ? 1 : 0) : fullGuess(c))),
      times: e1.times.map((t) => t + 1),
    };
    const s2 = buildDailySyncPayload(PACK_DAY, e2, { editionCode: PACK_DAY.code, packVersion: "pv-a", boardEntryId: 402, groupCode: groupA, source: "live" });
    const seedAcct1 = () =>
      saveGame({
        packId: PACK_DAY.id,
        packVersion: "pv-a",
        groupCode: groupA,
        joinedGroups: [groupA],
        groupEntries: {
          [groupA]: { entryId: 301, entryKey: "k-a-301", nickname: "MayaA", answers: e1.guesses as number[], ownerUid: "acct-dead-1" },
        },
        resultOwnerUid: "acct-dead-1",
        boardEntryId: 301,
        boardEntryKey: "k-a-301",
        boardNickname: "MayaA",
        phase: "results",
        index: PACK_DAY.cards.length - 1,
        turn: 0,
        here: [{ ...e1, entryId: 301 }],
        link: [],
      });

    mockAuthState = {
      ...mockAuthState,
      isAuthenticated: true,
      user: { uid: "acct-dead-2", email: "d2@example.com" },
      getToken: jest.fn(async () => "tok-d2"),
    };

    // 1. Empty read resets to fresh start screen without false "already finished" / dead Add button.
    seedAcct1();
    global.fetch = jest.fn(async (url: RequestInfo | URL) => {
      const u = String(url);
      if (u.includes("/api/guess/me/games")) {
        return mockJsonResponse(200, { day_pt: PACK_DAY.id, daily_played: false, daily_streak: 0, daily_game: null, games: [] });
      }
      if (u.includes(`/api/guess/groups/${groupC}`)) {
        return mockJsonResponse(200, { day: PACK_DAY.id, edition_code: PACK_DAY.code, group_code: groupC, pack_version: "pv-a", entries: [] });
      }
      return mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null });
    }) as unknown as typeof global.fetch;
    await act(async () => {
      root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupC} />);
    });
    await flushUi(10);
    expect(host.querySelector('[data-testid="add-my-game-btn"]')).toBeNull();
    expect(host.querySelector('[data-testid="start-button"]')).not.toBeNull();

    // 2. 503 read hides dead Add button and shows Retry; clicking Retry loads Account 2 and enables Add.
    await act(async () => {
      root.unmount();
    });
    root = createRoot(host);
    seedAcct1();
    let failRead = true;
    global.fetch = jest.fn(async (url: RequestInfo | URL) => {
      const u = String(url);
      if (u.includes("/api/guess/me/games")) {
        if (failRead) return mockJsonResponse(503, { detail: "down" });
        return mockJsonResponse(200, {
          day_pt: PACK_DAY.id,
          daily_played: true,
          daily_streak: 1,
          daily_game: {
            id: 402,
            game_kind: "daily",
            day_pt: PACK_DAY.id,
            client_game_id: `web-daily-${PACK_DAY.id}-d2`,
            edition_code: PACK_DAY.code,
            board_entry_id: 402,
            score: s2.score,
            correct_count: s2.correct_count,
            cards_count: s2.cards_count,
            avg_miss: s2.avg_miss,
            step_times: s2.step_times,
            meta_json: s2.meta_json,
            completed_at: "2020-05-12T12:00:00Z",
            answers: s2.answers,
          },
          games: [],
          daily_days_played: 1,
        });
      }
      if (u.includes(`/api/guess/groups/${groupC}`)) {
        return mockJsonResponse(200, { day: PACK_DAY.id, edition_code: PACK_DAY.code, group_code: groupC, pack_version: "pv-a", entries: [] });
      }
      return mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null });
    }) as unknown as typeof global.fetch;
    await act(async () => {
      root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupC} />);
    });
    await flushUi(10);
    expect(host.querySelector('[data-testid="add-my-game-btn"]')).toBeNull();
    const retryBtn = host.querySelector('[data-testid="account-sync-retry"]') as HTMLButtonElement | null;
    expect(retryBtn).not.toBeNull();

    failRead = false;
    await act(async () => {
      retryBtn!.click();
    });
    await flushUi(10);
    expect(host.querySelector('[data-testid="account-sync-error"]')).toBeNull();
    expect(host.querySelector('[data-testid="add-my-game-btn"]')).not.toBeNull();
  });

  it("RETURN_TO_CONFIRMED_GROUP_PRESERVES_RECEIPT_AND_RENAME: keeps account 1's C receipt and Rename form after switching to account 2 and back", async () => {
    const groupA = "grp_ret_a544";
    const groupB = "grp_ret_b544";
    const groupC = "grp_ret_c544";
    const e1 = makeCompletedEntry(PACK_DAY, "You");
    const e2 = {
      ...makeCompletedEntry(PACK_DAY, "You"),
      guesses: PACK_DAY.cards.map((c, idx) => (idx === 0 && c.kind === "side" ? (fullGuess(c) === 0 ? 1 : 0) : fullGuess(c))),
      times: e1.times.map((t) => t + 1),
    };
    const s1 = buildDailySyncPayload(PACK_DAY, e1, { editionCode: PACK_DAY.code, packVersion: "pv-a", boardEntryId: 301, groupCode: groupA, source: "live" });
    const s2 = buildDailySyncPayload(PACK_DAY, e2, { editionCode: PACK_DAY.code, packVersion: "pv-a", boardEntryId: 402, groupCode: groupB, source: "live" });
    const mkDaily = (id: number, s: typeof s1) => ({
      id,
      game_kind: "daily",
      day_pt: PACK_DAY.id,
      client_game_id: `web-daily-${PACK_DAY.id}-${id}`,
      edition_code: PACK_DAY.code,
      board_entry_id: id,
      score: s.score,
      correct_count: s.correct_count,
      cards_count: s.cards_count,
      avg_miss: s.avg_miss,
      step_times: s.step_times,
      meta_json: s.meta_json,
      completed_at: "2020-05-12T12:00:00Z",
      answers: s.answers,
    });
    const cRow = {
      entry_id: 955,
      nickname: "MayaC",
      answers: e1.guesses as number[],
      step_times: e1.times.map((t) => Math.round(t)),
      points: totalPoints(PACK_DAY, e1),
      step_points: PACK_DAY.steps.map((_, s) => stepScore(PACK_DAY, e1, s).points),
      total_time_seconds: e1.times.reduce((a, t) => a + Math.round(t), 0),
    };

    let activeUid = "acct-ret-1";
    let postsToC = 0;
    mockAuthState = {
      ...mockAuthState,
      isAuthenticated: true,
      user: { uid: activeUid, email: "ret1@example.com" },
      getToken: jest.fn(async () => `tok-${activeUid}`),
    };
    global.fetch = jest.fn(async (url: RequestInfo | URL, init?: RequestInit) => {
      const u = String(url);
      if (u.includes("/api/guess/me/games")) {
        return mockJsonResponse(200, {
          day_pt: PACK_DAY.id,
          daily_played: true,
          daily_streak: 1,
          daily_game: activeUid === "acct-ret-1" ? mkDaily(301, s1) : mkDaily(402, s2),
          games: [],
          daily_days_played: 1,
        });
      }
      if (u.includes(`/api/guess/groups/${groupC}/entries`) && init?.method === "POST") {
        postsToC += 1;
        return mockJsonResponse(201, { day: PACK_DAY.id, edition_code: PACK_DAY.code, group_code: groupC, pack_version: "pv-a", entry_id: 955, entry_key: "k-c-955", me: cRow, entries: [cRow] });
      }
      if (u.includes(`/api/guess/groups/${groupC}`)) {
        return mockJsonResponse(200, { day: PACK_DAY.id, edition_code: PACK_DAY.code, group_code: groupC, pack_version: "pv-a", entries: postsToC > 0 ? [cRow] : [] });
      }
      return mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null });
    }) as unknown as typeof global.fetch;

    // 1. Account 1 adds to C -> Rename visible, key persisted.
    await act(async () => {
      root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupC} />);
    });
    await flushUi(10);
    await act(async () => {
      (host.querySelector('[data-testid="add-my-game-btn"]') as HTMLButtonElement).click();
    });
    await flushUi(10);
    expect(postsToC).toBe(1);
    expect(host.querySelector('[data-testid="unnamed-board-rename"]')).not.toBeNull();

    // 2. Switch to Account 2 on C -> Add appears for Account 2.
    activeUid = "acct-ret-2";
    mockAuthState = {
      ...mockAuthState,
      isAuthenticated: true,
      user: { uid: activeUid, email: "ret2@example.com" },
      getToken: jest.fn(async () => `tok-${activeUid}`),
    };
    await act(async () => {
      root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupC} />);
    });
    await flushUi(10);
    expect(host.querySelector('[data-testid="add-my-game-btn"]')).not.toBeNull();
    expect(host.querySelector('[data-testid="unnamed-board-rename"]')).toBeNull();

    // 3. Switch back to Account 1 on C -> receipt, Rename form, and key all preserved with 0 repeat POSTs.
    activeUid = "acct-ret-1";
    mockAuthState = {
      ...mockAuthState,
      isAuthenticated: true,
      user: { uid: activeUid, email: "ret1@example.com" },
      getToken: jest.fn(async () => `tok-${activeUid}`),
    };
    await act(async () => {
      root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupC} />);
    });
    await flushUi(10);
    expect(postsToC).toBe(1);
    expect(host.querySelector('[data-testid="add-my-game-btn"]')).toBeNull();
    expect(host.querySelector('[data-testid="unnamed-board-rename"]')).not.toBeNull();
    expect(loadGame(PACK_DAY)?.groupEntries?.[groupC]).toMatchObject({
      entryId: 955,
      entryKey: "k-c-955",
      ownerUid: "acct-ret-1",
    });
  });

  it("INTERRUPTED_FINAL_MULTIPLAYER_RECEIPT_RECONCILED: restores missing final player entryId and mapping when server already has all players", async () => {
    const groupCode = "grp_int_mp544";
    const maya = makeCompletedEntry(PACK_DAY, "Maya");
    const devon = {
      ...makeCompletedEntry(PACK_DAY, "Devon"),
      guesses: PACK_DAY.cards.map((c, idx) => (idx === 0 && c.kind === "side" ? (fullGuess(c) === 0 ? 1 : 0) : fullGuess(c))),
      times: maya.times.map((t) => t + 1),
    };
    const mkRow = (id: number, e: typeof maya) => ({
      entry_id: id,
      nickname: e.name,
      answers: e.guesses as number[],
      step_times: e.times.map((t) => Math.round(t)),
      points: totalPoints(PACK_DAY, e),
      step_points: PACK_DAY.steps.map((_, s) => stepScore(PACK_DAY, e, s).points),
      total_time_seconds: e.times.reduce((a, t) => a + Math.round(t), 0),
    });

    // Local state after unmount before Devon's final 201 landed locally (Maya has 801, Devon missing).
    saveGame({
      packId: PACK_DAY.id,
      packVersion: "pv-a",
      groupCode,
      joinedGroups: [],
      groupEntries: {
        [groupCode]: { entryId: 801, entryKey: null, nickname: "Maya", answers: maya.guesses as number[], playerEntryIds: { maya: 801 } },
      },
      boardEntryId: 801,
      boardNickname: "Maya",
      phase: "results",
      index: PACK_DAY.cards.length - 1,
      turn: 0,
      here: [{ ...maya, entryId: 801 }, devon],
      link: [],
    });

    let postCount = 0;
    global.fetch = jest.fn(async (url: RequestInfo | URL, init?: RequestInit) => {
      const u = String(url);
      if (init?.method === "POST" && u.includes(`/api/guess/groups/${groupCode}/entries`)) {
        postCount += 1;
        return mockJsonResponse(500, { detail: "should not repost" });
      }
      if (u.includes(`/api/guess/groups/${groupCode}`)) {
        return mockJsonResponse(200, {
          day: PACK_DAY.id,
          edition_code: PACK_DAY.code,
          group_code: groupCode,
          pack_version: "pv-a",
          entries: [mkRow(801, maya), mkRow(802, devon)],
        });
      }
      return mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null });
    }) as unknown as typeof global.fetch;

    await act(async () => {
      root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupCode} />);
    });
    await flushUi(10);

    expect(postCount).toBe(0);
    expect(host.querySelector('[data-testid="add-my-game-btn"]')).toBeNull();
    const saved = loadGame(PACK_DAY);
    expect(saved?.joinedGroups).toContain(groupCode);
    expect(saved?.groupEntries?.[groupCode]?.playerEntryIds).toEqual({
      maya: 801,
      devon: 802,
    });
    expect(saved?.here.find((p) => p.name === "Devon")?.entryId).toBe(802);
  });

  it("EMPTY_SECOND_ACCOUNT_START_FRESH_SUBMITS_SAME_GROUP: clears old joinedGroups on empty second account so starting fresh submits to the same group while preserving account 1's receipt", async () => {
    const groupC = "grp_sf_c544";
    const e1 = makeCompletedEntry(PACK_DAY, "You");
    const row1 = {
      entry_id: 301,
      nickname: "MayaOne",
      answers: e1.guesses as number[],
      step_times: e1.times.map((t) => Math.round(t)),
      points: totalPoints(PACK_DAY, e1),
      step_points: PACK_DAY.steps.map((_, s) => stepScore(PACK_DAY, e1, s).points),
      total_time_seconds: e1.times.reduce((a, t) => a + Math.round(t), 0),
    };

    saveGame({
      packId: PACK_DAY.id,
      packVersion: "pv-a",
      groupCode: groupC,
      joinedGroups: [groupC],
      groupEntries: {
        [groupC]: { entryId: 301, entryKey: "k-c-301", nickname: "MayaOne", answers: e1.guesses as number[], ownerUid: "acct-sf-1" },
      },
      groupEntriesByOwner: {
        "acct-sf-1": {
          [groupC]: { entryId: 301, entryKey: "k-c-301", nickname: "MayaOne", answers: e1.guesses as number[], ownerUid: "acct-sf-1" },
        },
      },
      resultOwnerUid: "acct-sf-1",
      boardEntryId: 301,
      boardEntryKey: "k-c-301",
      boardNickname: "MayaOne",
      phase: "results",
      index: PACK_DAY.cards.length - 1,
      turn: 0,
      here: [{ ...e1, entryId: 301 }],
      link: [],
    });

    const submittedToC: Array<Record<string, unknown>> = [];
    mockAuthState = {
      ...mockAuthState,
      isAuthenticated: true,
      user: { uid: "acct-sf-2", email: "sf2@example.com" },
      getToken: jest.fn(async () => "tok-sf-2"),
    };
    global.fetch = jest.fn(async (url: RequestInfo | URL, init?: RequestInit) => {
      const u = String(url);
      if (u.includes("/api/guess/me/games") && init?.method === "POST") {
        return mockJsonResponse(200, { results: [{ status: "saved" }] });
      }
      if (u.includes("/api/guess/me/games")) {
        return mockJsonResponse(200, { day_pt: PACK_DAY.id, daily_played: false, daily_streak: 0, daily_game: null, games: [] });
      }
      if (u.includes(`/api/guess/groups/${groupC}/entries`) && init?.method === "POST") {
        const body = JSON.parse(String(init.body)) as Record<string, unknown>;
        submittedToC.push(body);
        const submittedEntry = {
          ...e1,
          guesses: body.answers as number[],
          times: body.step_times as number[],
        };
        const row2 = {
          entry_id: 402,
          nickname: String(body.nickname),
          answers: body.answers as number[],
          step_times: body.step_times as number[],
          points: totalPoints(PACK_DAY, submittedEntry),
          step_points: PACK_DAY.steps.map((_, s) => stepScore(PACK_DAY, submittedEntry, s).points),
          total_time_seconds: (body.step_times as number[]).reduce((a, t) => a + t, 0),
        };
        return mockJsonResponse(201, { day: PACK_DAY.id, edition_code: PACK_DAY.code, group_code: groupC, pack_version: "pv-a", entry_id: 402, entry_key: "k-c-402", me: row2, entries: [row1, row2] });
      }
      if (u.includes(`/api/guess/groups/${groupC}`)) {
        return mockJsonResponse(200, { day: PACK_DAY.id, edition_code: PACK_DAY.code, group_code: groupC, pack_version: "pv-a", entries: [row1] });
      }
      return mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null });
    }) as unknown as typeof global.fetch;

    await act(async () => {
      root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupC} />);
    });
    await flushUi(10);

    // Resets to clean start screen; start fresh and complete all cards.
    saveBetCheckAnswer("no");
    const startBtn = host.querySelector('[data-testid="start-button"]') as HTMLButtonElement | null;
    expect(startBtn).not.toBeNull();
    await act(async () => {
      startBtn!.click();
    });
    await flushUi(4);

    for (let i = 0; i < PACK_DAY.cards.length; i += 1) {
      const tapZero = host.querySelector('[data-testid="tap-0"]') as HTMLButtonElement | null;
      if (tapZero) {
        await act(async () => {
          tapZero.click();
        });
      }
      await act(async () => {
        (host.querySelector('[data-testid="lock-button"]') as HTMLButtonElement | null)?.click();
      });
      await flushUi(3);
      const nextBtn = host.querySelector('[data-testid="next-button"]') as HTMLButtonElement | null;
      if (nextBtn) {
        await act(async () => {
          nextBtn.click();
        });
        await flushUi(3);
      }
      const roundBtn = host.querySelector('[data-testid="round-button"]') as HTMLButtonElement | null;
      if (roundBtn) {
        await act(async () => {
          roundBtn.click();
        });
        await flushUi(3);
      }
    }
    await flushUi(12);

    expect(submittedToC).toHaveLength(1);
    const saved = loadGame(PACK_DAY);
    expect(saved?.groupEntries?.[groupC]).toMatchObject({ entryId: 402, ownerUid: "acct-sf-2" });
    expect(saved?.groupEntriesByOwner?.["acct-sf-1"]?.[groupC]).toMatchObject({
      entryId: 301,
      entryKey: "k-c-301",
      ownerUid: "acct-sf-1",
    });
  });

  it("DIRECT_SWITCH_PUBLIC_RACE_NO_FALSE_CONFLICT: never requests or applies account 1's public row after direct switch (with or without loading render)", async () => {
    const groupA = "GRPDS1";
    const e1 = makeCompletedEntry(PACK_DAY, "MayaOne");
    const oldRow = {
      entry_id: 701,
      nickname: "MayaOne",
      answers: e1.guesses as number[],
      step_times: e1.times.map((t) => Math.round(t)),
      points: totalPoints(PACK_DAY, e1),
      step_points: PACK_DAY.steps.map((_, s) => stepScore(PACK_DAY, e1, s).points),
      total_time_seconds: e1.times.reduce((a, t) => a + Math.round(t), 0),
    };
    const publicRequestedIds: Array<string | null> = [];
    let releaseOldPublic: (() => void) | null = null;
    const oldPublicDeferred = new Promise<Response>((resolve) => {
      releaseOldPublic = () =>
        resolve(
          mockJsonResponse(200, {
            entries: [oldRow],
            total_count: 1,
            page: 1,
            total_pages: 1,
            me: oldRow,
          }),
        );
    });
    let releaseFreshGroup: (() => void) | null = null;
    let postedFresh = false;
    let syncedAcct2 = 0;

    let activeAcct = 1;
    mockAuthState = {
      ...mockAuthState,
      isAuthenticated: true,
      isLoading: false,
      user: { uid: "acct-ds-1", email: "ds1@example.com" },
      getToken: jest.fn(async () => "tok-ds-1"),
    };
    global.fetch = jest.fn(async (url: RequestInfo | URL, init?: RequestInit) => {
      const u = String(url);
      if (u.includes("/api/guess/me/games") && init?.method === "POST") {
        if (activeAcct === 2) syncedAcct2 += 1;
        return mockJsonResponse(200, { results: [{ status: "saved" }] });
      }
      if (u.includes("/api/guess/me/games")) {
        if (activeAcct === 1) {
          return mockJsonResponse(200, {
            day_pt: PACK_DAY.id,
            daily_played: true,
            daily_streak: 1,
            daily_game: {
              day_pt: PACK_DAY.id,
              edition_code: PACK_DAY.code,
              answers: e1.guesses,
              step_times: e1.times.map((t) => Math.round(t)),
              points: oldRow.points,
              board_entry_id: 701,
              group_code: groupA,
              meta_json: { pack_version: "pv-a" },
            },
            games: [],
          });
        }
        return mockJsonResponse(200, {
          day_pt: PACK_DAY.id,
          daily_played: false,
          daily_streak: 0,
          daily_game: null,
          games: [],
        });
      }
      if (u.includes(`/api/guess/groups/${groupA}/entries`) && init?.method === "POST") {
        postedFresh = true;
        const body = JSON.parse(String(init.body)) as Record<string, unknown>;
        const submittedEntry = {
          ...e1,
          guesses: body.answers as number[],
          times: body.step_times as number[],
        };
        const row2 = {
          entry_id: 802,
          nickname: String(body.nickname),
          answers: body.answers as number[],
          step_times: body.step_times as number[],
          points: totalPoints(PACK_DAY, submittedEntry),
          step_points: PACK_DAY.steps.map((_, s) => stepScore(PACK_DAY, submittedEntry, s).points),
          total_time_seconds: (body.step_times as number[]).reduce((a, t) => a + t, 0),
        };
        return new Promise<Response>((resolve) => {
          releaseFreshGroup = () =>
            resolve(
              mockJsonResponse(201, {
                day: PACK_DAY.id,
                edition_code: PACK_DAY.code,
                group_code: groupA,
                pack_version: "pv-a",
                entry_id: 802,
                entry_key: "k-ds-802",
                me: row2,
                entries: [oldRow, row2],
              }),
            );
        });
      }
      if (u.includes(`/api/guess/groups/${groupA}`)) {
        return mockJsonResponse(200, {
          day: PACK_DAY.id,
          edition_code: PACK_DAY.code,
          group_code: groupA,
          pack_version: "pv-a",
          entries: [oldRow],
        });
      }
      if (u.includes("/api/guess/public-board") || u.includes("/board")) {
        const parsed = new URL(u, "http://localhost");
        const entryIdParam = parsed.searchParams.get("entry_id");
        publicRequestedIds.push(entryIdParam);
        if (entryIdParam === "701") {
          return oldPublicDeferred;
        }
        return mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null });
      }
      return mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null });
    }) as unknown as typeof global.fetch;

    saveGame({
      packId: PACK_DAY.id,
      packVersion: "pv-a",
      groupCode: groupA,
      joinedGroups: [groupA],
      groupEntries: {
        [groupA]: { entryId: 701, entryKey: "k-ds-701", nickname: "MayaOne", answers: e1.guesses as number[], ownerUid: "acct-ds-1" },
      },
      groupEntriesByOwner: {
        "acct-ds-1": {
          [groupA]: { entryId: 701, entryKey: "k-ds-701", nickname: "MayaOne", answers: e1.guesses as number[], ownerUid: "acct-ds-1" },
        },
      },
      resultOwnerUid: "acct-ds-1",
      boardEntryId: 701,
      boardEntryKey: "k-ds-701",
      boardNickname: "MayaOne",
      phase: "results",
      index: PACK_DAY.cards.length - 1,
      turn: 0,
      here: [{ ...e1, entryId: 701 }],
      link: [],
    });

    await act(async () => {
      root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupA} />);
    });
    await flushUi(8);
    publicRequestedIds.length = 0;

    // Intervening loading render while switching directly from acct 1 to acct 2.
    activeAcct = 2;
    mockAuthState = {
      ...mockAuthState,
      isAuthenticated: false,
      isLoading: true,
      user: null,
      getToken: jest.fn(async () => null),
    };
    await act(async () => {
      root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupA} />);
    });
    await flushUi(4);

    // Finish switch directly to empty account 2.
    mockAuthState = {
      ...mockAuthState,
      isAuthenticated: true,
      isLoading: false,
      user: { uid: "acct-ds-2", email: "ds2@example.com" },
      getToken: jest.fn(async () => "tok-ds-2"),
    };
    await act(async () => {
      root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupA} />);
    });
    await flushUi(8);

    // No public request after switch should select account 1's row 701.
    expect(publicRequestedIds).not.toContain("701");

    // Start fresh and complete a distinct run.
    saveBetCheckAnswer("no");
    const startBtn = host.querySelector('[data-testid="start-button"]') as HTMLButtonElement | null;
    expect(startBtn).not.toBeNull();
    await act(async () => {
      startBtn!.click();
    });
    await flushUi(4);
    for (let i = 0; i < PACK_DAY.cards.length; i += 1) {
      const tapZero = host.querySelector('[data-testid="tap-0"]') as HTMLButtonElement | null;
      if (tapZero) {
        await act(async () => {
          tapZero.click();
        });
      }
      await act(async () => {
        (host.querySelector('[data-testid="lock-button"]') as HTMLButtonElement | null)?.click();
      });
      await flushUi(3);
      const nextBtn = host.querySelector('[data-testid="next-button"]') as HTMLButtonElement | null;
      if (nextBtn) {
        await act(async () => {
          nextBtn.click();
        });
        await flushUi(3);
      }
      const roundBtn = host.querySelector('[data-testid="round-button"]') as HTMLButtonElement | null;
      if (roundBtn) {
        await act(async () => {
          roundBtn.click();
        });
        await flushUi(3);
      }
    }
    await flushUi(6);
    expect(postedFresh).toBe(true);
    expect(publicRequestedIds).not.toContain("701");

    // Release delayed old public row first, then fresh group 201 response.
    await act(async () => {
      releaseOldPublic?.();
    });
    await flushUi(4);
    await act(async () => {
      releaseFreshGroup?.();
    });
    await flushUi(10);

    expect(host.querySelector('[data-testid="save-pack-changed-restart"]')).toBeNull();
    expect(syncedAcct2).toBeGreaterThanOrEqual(1);
    const saved = loadGame(PACK_DAY);
    expect(saved?.groupEntries?.[groupA]).toMatchObject({ entryId: 802, ownerUid: "acct-ds-2" });
  });

  it("JOINED_GROUP_SWITCH_HIDES_RENAME_ON_HELD_AND_503_READ: hides account 1 Rename during held/503 read and offers Retry", async () => {
    const groupC = "GRPJR1";
    const e1 = makeCompletedEntry(PACK_DAY, "MayaOne");
    saveGame({
      packId: PACK_DAY.id,
      packVersion: "pv-a",
      groupCode: groupC,
      joinedGroups: [groupC],
      groupEntries: {
        [groupC]: { entryId: 901, entryKey: "k-jr-901", nickname: "MayaOne", answers: e1.guesses as number[], ownerUid: "acct-jr-1" },
      },
      groupEntriesByOwner: {
        "acct-jr-1": {
          [groupC]: { entryId: 901, entryKey: "k-jr-901", nickname: "MayaOne", answers: e1.guesses as number[], ownerUid: "acct-jr-1" },
        },
      },
      resultOwnerUid: "acct-jr-1",
      boardEntryId: 901,
      boardEntryKey: "k-jr-901",
      boardNickname: "MayaOne",
      phase: "results",
      index: PACK_DAY.cards.length - 1,
      turn: 0,
      here: [{ ...e1, name: "You", entryId: 901 }],
      link: [],
    });

    let releaseHeldAccount: (() => void) | null = null;
    let acctAttempt = 0;
    mockAuthState = {
      ...mockAuthState,
      isAuthenticated: true,
      isLoading: false,
      user: { uid: "acct-jr-2", email: "jr2@example.com" },
      getToken: jest.fn(async () => "tok-jr-2"),
    };
    global.fetch = jest.fn(async (url: RequestInfo | URL) => {
      const u = String(url);
      if (u.includes("/api/guess/me/games")) {
        acctAttempt += 1;
        if (acctAttempt === 1) {
          return new Promise<Response>((resolve) => {
            releaseHeldAccount = () => resolve(mockJsonResponse(503, { detail: "unavailable" }));
          });
        }
        return mockJsonResponse(200, {
          day_pt: PACK_DAY.id,
          daily_played: false,
          daily_streak: 0,
          daily_game: null,
          games: [],
        });
      }
      if (u.includes(`/api/guess/groups/${groupC}`)) {
        return mockJsonResponse(200, {
          day: PACK_DAY.id,
          edition_code: PACK_DAY.code,
          group_code: groupC,
          pack_version: "pv-a",
          entries: [
            {
              entry_id: 901,
              nickname: "MayaOne",
              answers: e1.guesses as number[],
              step_times: e1.times.map((t) => Math.round(t)),
              points: totalPoints(PACK_DAY, e1),
              step_points: PACK_DAY.steps.map((_, s) => stepScore(PACK_DAY, e1, s).points),
              total_time_seconds: 15,
            },
          ],
        });
      }
      return mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null });
    }) as unknown as typeof global.fetch;

    await act(async () => {
      root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupC} />);
    });
    await flushUi(6);

    // Held read: Rename form must be hidden and loading shown.
    expect(host.querySelector('[data-testid="unnamed-board-rename"]')).toBeNull();
    expect(host.querySelector('[data-testid="board-save-button"]')).toBeNull();
    expect(host.querySelector('[data-testid="account-sync-loading"]')).not.toBeNull();

    // 503 response: Rename stays hidden and Retry banner appears.
    await act(async () => {
      releaseHeldAccount?.();
    });
    await flushUi(8);
    expect(host.querySelector('[data-testid="unnamed-board-rename"]')).toBeNull();
    expect(host.querySelector('[data-testid="account-sync-error"]')).not.toBeNull();
    const retryBtn = host.querySelector('[data-testid="account-sync-retry"]') as HTMLButtonElement | null;
    expect(retryBtn).not.toBeNull();

    // Retry returns empty: resets cleanly to start screen.
    await act(async () => {
      retryBtn!.click();
    });
    await flushUi(10);
    expect(host.querySelector('[data-testid="start-button"]')).not.toBeNull();
    expect(host.querySelector('[data-testid="unnamed-board-rename"]')).toBeNull();
  });

  it("IN_FLIGHT_RENAME_INVALIDATED_ON_OWNER_SWITCH: drops delayed resolve/reject across switch and switch-back while preserving same-owner rename", async () => {
    const groupR = "GRPRN1";
    const e1 = makeCompletedEntry(PACK_DAY, "MayaOne");
    const row1 = {
      entry_id: 911,
      nickname: "Player 1111",
      answers: e1.guesses as number[],
      step_times: e1.times.map((t) => Math.round(t)),
      points: totalPoints(PACK_DAY, e1),
      step_points: PACK_DAY.steps.map((_, s) => stepScore(PACK_DAY, e1, s).points),
      total_time_seconds: 15,
    };
    const e2 = {
      ...e1,
      name: "DevonTwo",
      guesses: (e1.guesses as number[]).map((g) => (g === 0 ? 1 : 0)),
      times: e1.times.map((t) => t + 1),
    };
    const row2 = {
      entry_id: 922,
      nickname: "DevonTwo",
      answers: e2.guesses as number[],
      step_times: e2.times.map((t) => Math.round(t)),
      points: totalPoints(PACK_DAY, e2),
      step_points: PACK_DAY.steps.map((_, s) => stepScore(PACK_DAY, e2, s).points),
      total_time_seconds: 25,
    };

    const runScenario = async (mode: "resolve" | "reject" | "switch_back" | "same_owner") => {
      window.localStorage.clear();
      saveGame({
        packId: PACK_DAY.id,
        packVersion: "pv-a",
        groupCode: groupR,
        joinedGroups: [groupR],
        groupEntries: {
          [groupR]: { entryId: 911, entryKey: "k-rn-911", nickname: "Player 1111", answers: e1.guesses as number[], ownerUid: "acct-rn-1" },
        },
        groupEntriesByOwner: {
          "acct-rn-1": {
            [groupR]: { entryId: 911, entryKey: "k-rn-911", nickname: "Player 1111", answers: e1.guesses as number[], ownerUid: "acct-rn-1" },
          },
        },
        resultOwnerUid: "acct-rn-1",
        boardEntryId: 911,
        boardEntryKey: "k-rn-911",
        boardNickname: "Player 1111",
        phase: "results",
        index: PACK_DAY.cards.length - 1,
        turn: 0,
        here: [{ ...e1, name: "You", entryId: 911 }],
        link: [],
      });

      let currentAcct = 1;
      let releaseRename: (() => void) | null = null;
      mockAuthState = {
        ...mockAuthState,
        isAuthenticated: true,
        isLoading: false,
        user: { uid: "acct-rn-1", email: "rn1@example.com" },
        getToken: jest.fn(async () => "tok-rn-1"),
      };
      global.fetch = jest.fn(async (url: RequestInfo | URL, init?: RequestInit) => {
        const u = String(url);
        if (u.includes(`/api/guess/groups/${groupR}/entries/911`) && init?.method === "PATCH") {
          return new Promise<Response>((resolve) => {
            releaseRename = () => {
              if (mode === "reject") {
                resolve(mockJsonResponse(500, { detail: "boom" }));
              } else {
                const updated = { ...row1, nickname: "Maya" };
                resolve(
                  mockJsonResponse(200, {
                    day: PACK_DAY.id,
                    edition_code: PACK_DAY.code,
                    group_code: groupR,
                    pack_version: "pv-a",
                    entry_id: 911,
                    me: updated,
                    entries: [updated, row2],
                  }),
                );
              }
            };
          });
        }
        if (u.includes("/api/guess/me/games")) {
          const targetEntry = currentAcct === 2 ? e2 : e1;
          const targetRow = currentAcct === 2 ? row2 : row1;
          const targetSync = buildDailySyncPayload(PACK_DAY, targetEntry, {
            editionCode: PACK_DAY.code,
            packVersion: "pv-a",
            boardEntryId: targetRow.entry_id,
            groupCode: groupR,
            source: "device",
          });
          return mockJsonResponse(200, {
            day_pt: PACK_DAY.id,
            daily_played: true,
            daily_streak: 1,
            daily_game: {
              id: currentAcct === 2 ? 2 : 1,
              game_kind: "daily",
              day_pt: PACK_DAY.id,
              client_game_id: `web-daily-${PACK_DAY.id}`,
              edition_code: PACK_DAY.code,
              board_entry_id: targetRow.entry_id,
              group_code: groupR,
              score: targetSync.score,
              correct_count: targetSync.correct_count,
              cards_count: targetSync.cards_count,
              avg_miss: targetSync.avg_miss,
              step_times: targetRow.step_times,
              meta_json: { source: "device", pack_version: "pv-a", group_code: groupR },
              answers: targetSync.answers,
              completed_at: `${PACK_DAY.id}T12:00:00Z`,
            },
            games: [],
          });
        }
        if (u.includes(`/api/guess/groups/${groupR}`)) {
          return mockJsonResponse(200, {
            day: PACK_DAY.id,
            edition_code: PACK_DAY.code,
            group_code: groupR,
            pack_version: "pv-a",
            entries: [row1, row2],
          });
        }
        return mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null });
      }) as unknown as typeof global.fetch;

      await act(async () => {
        root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupR} />);
      });
      await flushUi(8);

      const input = host.querySelector('[data-testid="board-name-input"]') as HTMLInputElement | null;
      expect(input).not.toBeNull();
      await act(async () => {
        const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value")!.set!;
        setter.call(input!, "Maya");
        input!.dispatchEvent(new Event("input", { bubbles: true }));
      });
      const saveBtn = host.querySelector('[data-testid="board-save-button"]') as HTMLButtonElement | null;
      expect(saveBtn).not.toBeNull();
      await act(async () => {
        saveBtn!.click();
      });
      await flushUi(3);
      expect(releaseRename).not.toBeNull();

      if (mode !== "same_owner") {
        // Switch directly to account 2 while Rename is in flight.
        currentAcct = 2;
        mockAuthState = {
          ...mockAuthState,
          isAuthenticated: true,
          isLoading: false,
          user: { uid: "acct-rn-2", email: "rn2@example.com" },
          getToken: jest.fn(async () => "tok-rn-2"),
        };
        await act(async () => {
          root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupR} />);
        });
        await flushUi(8);
        if (mode === "switch_back") {
          currentAcct = 1;
          mockAuthState = {
            ...mockAuthState,
            isAuthenticated: true,
            isLoading: false,
            user: { uid: "acct-rn-1", email: "rn1@example.com" },
            getToken: jest.fn(async () => "tok-rn-1"),
          };
          await act(async () => {
            root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupR} />);
          });
          await flushUi(8);
        }
      }

      // Release held Rename reply/error.
      await act(async () => {
        releaseRename?.();
      });
      await flushUi(8);

      const saved = loadGame(PACK_DAY);
      if (mode === "same_owner") {
        expect(saved?.groupEntries?.[groupR]).toMatchObject({ entryId: 911, nickname: "Maya", ownerUid: "acct-rn-1" });
        expect(host.querySelector('[data-testid="board-rename-error"]')).toBeNull();
      } else if (mode === "switch_back") {
        // Stale reply dropped even after switching back; Rename button is no longer busy.
        expect(saved?.groupEntries?.[groupR]?.nickname).not.toBe("Maya");
        expect(host.querySelector('[data-testid="save-pack-changed-restart"]')).toBeNull();
        expect(host.querySelector('[data-testid="board-save-button"]')?.textContent).toBe("Save");
      } else {
        // resolve or reject while on account 2: no false conflict, no error banner, account 2's receipt untouched.
        expect(host.querySelector('[data-testid="save-pack-changed-restart"]')).toBeNull();
        expect(host.querySelector('[data-testid="board-rename-error"]')).toBeNull();
        expect(saved?.groupEntries?.[groupR]).toMatchObject({ entryId: 922, ownerUid: "acct-rn-2" });
      }
    };

    for (const mode of ["resolve", "reject", "switch_back", "same_owner"] as const) {
      await runScenario(mode);
      await act(async () => {
        root.unmount();
      });
      root = createRoot(host);
    }
  });

  it("UNSAVED_RENAME_DRAFT_CLEARED_ON_ACCOUNT_SWITCH: clears account 2's unsaved Rename draft when switching back to account 1 (direct and via loading) while keeping same-account draft", async () => {
    const groupD = "GRPDR1";
    const e1 = makeCompletedEntry(PACK_DAY, "MayaOne");
    const row1 = {
      entry_id: 931,
      nickname: "Player 3131",
      answers: e1.guesses as number[],
      step_times: e1.times.map((t) => Math.round(t)),
      points: totalPoints(PACK_DAY, e1),
      step_points: PACK_DAY.steps.map((_, s) => stepScore(PACK_DAY, e1, s).points),
      total_time_seconds: 15,
    };
    const e2 = {
      ...e1,
      name: "You",
      guesses: (e1.guesses as number[]).map((g) => (g === 0 ? 1 : 0)),
      times: e1.times.map((t) => t + 1),
    };
    const row2 = {
      entry_id: 932,
      nickname: "Player 3232",
      answers: e2.guesses as number[],
      step_times: e2.times.map((t) => Math.round(t)),
      points: totalPoints(PACK_DAY, e2),
      step_points: PACK_DAY.steps.map((_, s) => stepScore(PACK_DAY, e2, s).points),
      total_time_seconds: 25,
    };

    const runDraftCase = async (viaLoading: boolean) => {
      window.localStorage.clear();
      saveGame({
        packId: PACK_DAY.id,
        packVersion: "pv-a",
        groupCode: groupD,
        joinedGroups: [groupD],
        groupEntries: {
          [groupD]: { entryId: 931, entryKey: "k-dr-931", nickname: "Player 3131", answers: e1.guesses as number[], ownerUid: "acct-dr-1" },
        },
        groupEntriesByOwner: {
          "acct-dr-1": {
            [groupD]: { entryId: 931, entryKey: "k-dr-931", nickname: "Player 3131", answers: e1.guesses as number[], ownerUid: "acct-dr-1" },
          },
          "acct-dr-2": {
            [groupD]: { entryId: 932, entryKey: "k-dr-932", nickname: "Player 3232", answers: e2.guesses as number[], ownerUid: "acct-dr-2" },
          },
        },
        resultOwnerUid: "acct-dr-1",
        boardEntryId: 931,
        boardEntryKey: "k-dr-931",
        boardNickname: "Player 3131",
        phase: "results",
        index: PACK_DAY.cards.length - 1,
        turn: 0,
        here: [{ ...e1, name: "You", entryId: 931 }],
        link: [],
      });

      let currentAcct = 1;
      const patchCalls: Array<{ entryId: string; nickname: string }> = [];
      mockAuthState = {
        ...mockAuthState,
        isAuthenticated: true,
        isLoading: false,
        user: { uid: "acct-dr-1", email: "dr1@example.com" },
        getToken: jest.fn(async () => "tok-dr-1"),
      };
      global.fetch = jest.fn(async (url: RequestInfo | URL, init?: RequestInit) => {
        const u = String(url);
        if (u.includes("/entries/") && init?.method === "PATCH") {
          const body = JSON.parse(String(init.body)) as { nickname: string };
          const id = u.split("/entries/")[1]?.split("?")[0] ?? "";
          patchCalls.push({ entryId: id, nickname: body.nickname });
          return mockJsonResponse(503, { detail: "unavailable" });
        }
        if (u.includes("/api/guess/me/games")) {
          const targetEntry = currentAcct === 2 ? e2 : e1;
          const targetRow = currentAcct === 2 ? row2 : row1;
          const targetSync = buildDailySyncPayload(PACK_DAY, targetEntry, {
            editionCode: PACK_DAY.code,
            packVersion: "pv-a",
            boardEntryId: targetRow.entry_id,
            groupCode: groupD,
            source: "device",
          });
          return mockJsonResponse(200, {
            day_pt: PACK_DAY.id,
            daily_played: true,
            daily_streak: 1,
            daily_game: {
              id: currentAcct === 2 ? 2 : 1,
              game_kind: "daily",
              day_pt: PACK_DAY.id,
              client_game_id: `web-daily-${PACK_DAY.id}`,
              edition_code: PACK_DAY.code,
              board_entry_id: targetRow.entry_id,
              group_code: groupD,
              score: targetSync.score,
              correct_count: targetSync.correct_count,
              cards_count: targetSync.cards_count,
              avg_miss: targetSync.avg_miss,
              step_times: targetRow.step_times,
              meta_json: { source: "device", pack_version: "pv-a", group_code: groupD },
              answers: targetSync.answers,
              completed_at: `${PACK_DAY.id}T12:00:00Z`,
            },
            games: [],
          });
        }
        if (u.includes(`/api/guess/groups/${groupD}`)) {
          return mockJsonResponse(200, {
            day: PACK_DAY.id,
            edition_code: PACK_DAY.code,
            group_code: groupD,
            pack_version: "pv-a",
            entries: [row1, row2],
          });
        }
        return mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null });
      }) as unknown as typeof global.fetch;

      await act(async () => {
        root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupD} />);
      });
      await flushUi(8);

      // Switch to account 2 and type an unsaved Rename draft (plus keep it across a same-account re-render).
      if (viaLoading) {
        mockAuthState = { ...mockAuthState, isAuthenticated: false, isLoading: true, user: null, getToken: jest.fn(async () => null) };
        await act(async () => {
          root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupD} />);
        });
        await flushUi(3);
      }
      currentAcct = 2;
      mockAuthState = {
        ...mockAuthState,
        isAuthenticated: true,
        isLoading: false,
        user: { uid: "acct-dr-2", email: "dr2@example.com" },
        getToken: jest.fn(async () => "tok-dr-2"),
      };
      await act(async () => {
        root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupD} />);
      });
      await flushUi(8);

      const input2 = host.querySelector('[data-testid="board-name-input"]') as HTMLInputElement | null;
      expect(input2).not.toBeNull();
      await act(async () => {
        const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value")!.set!;
        setter.call(input2!, "Devon");
        input2!.dispatchEvent(new Event("input", { bubbles: true }));
      });
      // Same-account re-render preserves draft.
      await act(async () => {
        root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupD} />);
      });
      await flushUi(3);
      expect((host.querySelector('[data-testid="board-name-input"]') as HTMLInputElement | null)?.value).toBe("Devon");

      // Return to account 1 (direct or via loading).
      if (viaLoading) {
        mockAuthState = { ...mockAuthState, isAuthenticated: false, isLoading: true, user: null, getToken: jest.fn(async () => null) };
        await act(async () => {
          root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupD} />);
        });
        await flushUi(3);
      }
      currentAcct = 1;
      mockAuthState = {
        ...mockAuthState,
        isAuthenticated: true,
        isLoading: false,
        user: { uid: "acct-dr-1", email: "dr1@example.com" },
        getToken: jest.fn(async () => "tok-dr-1"),
      };
      await act(async () => {
        root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupD} />);
      });
      await flushUi(8);

      const input1 = host.querySelector('[data-testid="board-name-input"]') as HTMLInputElement | null;
      const save1 = host.querySelector('[data-testid="board-save-button"]') as HTMLButtonElement | null;
      expect(input1).not.toBeNull();
      expect(input1!.value).toBe("");
      expect(save1?.disabled).toBe(true);
      expect(patchCalls).toHaveLength(0);
    };

    for (const viaLoading of [false, true]) {
      await runDraftCase(viaLoading);
      await act(async () => {
        root.unmount();
      });
      root = createRoot(host);
    }
  });

  const playTapZeroRun = async () => {
    const startBtn = host.querySelector('[data-testid="start-button"]') as HTMLButtonElement | null;
    expect(startBtn).not.toBeNull();
    await act(async () => {
      startBtn!.click();
    });
    await flushUi(4);
    for (let i = 0; i < PACK_DAY.cards.length; i += 1) {
      const tapZero = host.querySelector('[data-testid="tap-0"]') as HTMLButtonElement | null;
      if (tapZero) {
        await act(async () => {
          tapZero.click();
        });
      }
      await act(async () => {
        (host.querySelector('[data-testid="lock-button"]') as HTMLButtonElement | null)?.click();
      });
      await flushUi(3);
      const nextBtn = host.querySelector('[data-testid="next-button"]') as HTMLButtonElement | null;
      if (nextBtn) {
        await act(async () => {
          nextBtn.click();
        });
        await flushUi(3);
      }
      const roundBtn = host.querySelector('[data-testid="round-button"]') as HTMLButtonElement | null;
      if (roundBtn) {
        await act(async () => {
          roundBtn.click();
        });
        await flushUi(3);
      }
    }
    await flushUi(12);
  };

  it("CROSS_ACCOUNT_RECEIPT_REUSE: scopes saved daily submission receipts by ownerUid so account 2 never reuses account 1's group/entry/nickname (versioned & unversioned) while same-account retries still recover", async () => {

    const runReceiptCase = async (opts: {
      version: string | null;
      ownerOnReceipt: string | null;
      activeOwner: string;
      expectReuse: boolean;
      differentTimes?: boolean;
      differentVersion?: string | null;
    }) => {
      const nowSpy = jest.spyOn(Date, "now").mockReturnValue(1_700_000_000_000);
      try {
        window.localStorage.clear();
        saveBetCheckAnswer("no");
        const groupOne = "GRPRR1";
        let capturedAnswers: number[] = [];
        let capturedTimes: number[] = [];
        const postedGroups: string[] = [];

        mockAuthState = {
          ...mockAuthState,
          isAuthenticated: true,
          isLoading: false,
          user: { uid: opts.ownerOnReceipt ?? "acct-rr-seed", email: "seed@example.com" },
          getToken: jest.fn(async () => "tok-rr-seed"),
        };
        global.fetch = jest.fn(async (url: RequestInfo | URL, init?: RequestInit) => {
          const u = String(url);
          if (u.includes("/api/guess/me/games") && init?.method === "POST") {
            return mockJsonResponse(200, { results: [{ status: "saved" }] });
          }
          if (u.includes("/api/guess/me/games")) {
            return mockJsonResponse(200, {
              day_pt: PACK_DAY.id,
              daily_played: false,
              daily_streak: 0,
              daily_game: null,
              games: [],
            });
          }
          const m = u.match(/\/api\/guess\/groups\/([^/?]+)\/entries/);
          if (m && init?.method === "POST") {
            const g = m[1];
            postedGroups.push(g);
            const body = JSON.parse(String(init.body)) as Record<string, unknown>;
            capturedAnswers = body.answers as number[];
            capturedTimes = body.step_times as number[];
            const row = {
              entry_id: 522,
              nickname: String(body.nickname),
              answers: body.answers as number[],
              step_times: body.step_times as number[],
              points: totalPoints(PACK_DAY, {
                ...makeCompletedEntry(PACK_DAY, "You"),
                guesses: body.answers as number[],
                times: body.step_times as number[],
              }),
              step_points: PACK_DAY.steps.map((_, s) =>
                stepScore(
                  PACK_DAY,
                  {
                    ...makeCompletedEntry(PACK_DAY, "You"),
                    guesses: body.answers as number[],
                    times: body.step_times as number[],
                  },
                  s,
                ).points,
              ),
              total_time_seconds: 0,
            };
            return mockJsonResponse(201, {
              day: PACK_DAY.id,
              edition_code: PACK_DAY.code,
              group_code: g,
              ...(opts.version ? { pack_version: opts.version } : {}),
              entry_id: 522,
              entry_key: "k-rr-522",
              me: row,
              entries: [row],
            });
          }
          if (u.includes(`/api/guess/groups/${groupOne}`)) {
            return mockJsonResponse(200, {
              day: PACK_DAY.id,
              edition_code: PACK_DAY.code,
              group_code: groupOne,
              ...(opts.version ? { pack_version: opts.version } : {}),
              entries: [],
            });
          }
          return mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null });
        }) as unknown as typeof global.fetch;

        // First pass: capture the exact real answers and rounded step times produced by playTapZeroRun.
        window.history.replaceState({}, "", `/guess?day=${PACK_DAY.id}`);
        await act(async () => {
          root.render(<ChanceGame pack={PACK_DAY} packVersion={opts.version} />);
        });
        await flushUi(6);
        await playTapZeroRun();
        expect(capturedAnswers.length).toBe(PACK_DAY.cards.length);
        await act(async () => {
          root.unmount();
        });
        root = createRoot(host);

        // Clear the game slot only, seed the saved daily submission receipt with exact fingerprint.
        window.localStorage.clear();
        saveBetCheckAnswer("no");
        postedGroups.length = 0;
        const seededVersion = opts.differentVersion !== undefined ? opts.differentVersion : opts.version;
        const seededTimes = opts.differentTimes ? capturedTimes.map((t) => t + 9) : capturedTimes;
        saveSavedDailySubmission(PACK_DAY.id, {
          fingerprint: buildDailySubmissionFingerprint(capturedAnswers, seededTimes, seededVersion),
          groupCode: groupOne,
          entryId: 411,
          nickname: "MayaOne",
          ...(seededVersion ? { packVersion: seededVersion } : {}),
          ...(opts.ownerOnReceipt ? { ownerUid: opts.ownerOnReceipt } : {}),
        });

        mockAuthState = {
          ...mockAuthState,
          isAuthenticated: true,
          isLoading: false,
          user: { uid: opts.activeOwner, email: `${opts.activeOwner}@example.com` },
          getToken: jest.fn(async () => `tok-${opts.activeOwner}`),
        };
        window.history.replaceState({}, "", `/guess?day=${PACK_DAY.id}`);
        await act(async () => {
          root.render(<ChanceGame pack={PACK_DAY} packVersion={opts.version} />);
        });
        await flushUi(6);
        await playTapZeroRun();

        const saved = loadGame(PACK_DAY);
        if (opts.expectReuse) {
          expect(saved?.groupCode).toBe(groupOne);
          expect(saved?.boardEntryId).toBe(411);
          expect(saved?.boardNickname).toBe("MayaOne");
          expect(window.location.search).toContain(`group=${groupOne}`);
          expect(postedGroups).toHaveLength(0);
        } else {
          expect(saved?.groupCode).not.toBe(groupOne);
          expect(saved?.boardEntryId).not.toBe(411);
          expect(saved?.boardNickname).not.toBe("MayaOne");
          expect(window.location.search).not.toContain(`group=${groupOne}`);
          expect(postedGroups).toHaveLength(1);
          expect(postedGroups[0]).not.toBe(groupOne);
        }
      } finally {
        nowSpy.mockRestore();
      }
    };

    const cases = [
      { version: "pv-a", ownerOnReceipt: "acct-rr-1", activeOwner: "acct-rr-2", expectReuse: false },
      { version: null, ownerOnReceipt: "acct-rr-1", activeOwner: "acct-rr-2", expectReuse: false },
      { version: "pv-a", ownerOnReceipt: null, activeOwner: "acct-rr-2", expectReuse: false },
      { version: "pv-a", ownerOnReceipt: "acct-rr-1", activeOwner: "acct-rr-1", expectReuse: true },
      { version: null, ownerOnReceipt: "acct-rr-1", activeOwner: "acct-rr-1", expectReuse: true },
      { version: "pv-a", ownerOnReceipt: "acct-rr-1", activeOwner: "acct-rr-2", expectReuse: false, differentTimes: true },
      { version: "pv-a", ownerOnReceipt: "acct-rr-1", activeOwner: "acct-rr-2", expectReuse: false, differentVersion: "pv-b" },
    ];
    for (const c of cases) {
      await runReceiptCase(c);
      await act(async () => {
        root.unmount();
      });
      root = createRoot(host);
    }

    // Storage-level check: identical fingerprint under two owners stays isolated without merging.
    window.localStorage.clear();
    const fp = buildDailySubmissionFingerprint([0, 1], [3, 4], "pv-a");
    saveSavedDailySubmission(PACK_DAY.id, { fingerprint: fp, groupCode: "GRPO1", entryId: 11, nickname: "Maya", packVersion: "pv-a", ownerUid: "u1" });
    saveSavedDailySubmission(PACK_DAY.id, { fingerprint: fp, groupCode: "GRPO2", entryId: 22, nickname: "Devon", packVersion: "pv-a", ownerUid: "u2" });
    expect(loadSavedDailySubmission(PACK_DAY.id, fp, "u1")?.entryId).toBe(11);
    expect(loadSavedDailySubmission(PACK_DAY.id, fp, "u2")?.entryId).toBe(22);
    expect(loadSavedDailySubmission(PACK_DAY.id, fp, null)).toBeNull();
    expect(loadSavedDailySubmission(PACK_DAY.id, fp)).toBeNull();
  }, 30000);

  test("LEGACY_OWNER_UNKNOWN: four-field pre-upgrade receipt without ownerUid is never adopted by guest or signed-in players, while explicit guest receipt recovers", async () => {
    const legacyKey = `bainluck_guess_saved_sub_v1:${PACK_DAY.id}`;
    const fp = buildDailySubmissionFingerprint([0, 1, 2], [3, 4, 5], null);
    window.localStorage.clear();
    window.localStorage.setItem(
      legacyKey,
      JSON.stringify([{ fingerprint: fp, groupCode: "LEGACY1", entryId: 77, nickname: "EarlierUser" }]),
    );

    // Neither guest nor signed-in player may infer ownership from a missing ownerUid key.
    expect(loadSavedDailySubmission(PACK_DAY.id, fp, null)).toBeNull();
    expect(loadSavedDailySubmission(PACK_DAY.id, fp, undefined)).toBeNull();
    expect(loadSavedDailySubmission(PACK_DAY.id, fp, "acct-1")).toBeNull();

    // Explicit guest save (ownerUid: null) keeps the legacy record intact and recovers for guest only.
    saveSavedDailySubmission(PACK_DAY.id, {
      fingerprint: fp,
      groupCode: "GUEST2",
      entryId: 88,
      nickname: "GuestTwo",
      ownerUid: null,
    });
    const stored = JSON.parse(window.localStorage.getItem(legacyKey) || "[]") as Array<Record<string, unknown>>;
    expect(stored).toHaveLength(2);
    expect(stored[0].groupCode).toBe("LEGACY1");
    expect("ownerUid" in stored[0]).toBe(false);
    expect(stored[1].ownerUid).toBeNull();
    expect(loadSavedDailySubmission(PACK_DAY.id, fp, null)?.groupCode).toBe("GUEST2");
    expect(loadSavedDailySubmission(PACK_DAY.id, fp, "acct-1")).toBeNull();

    // Mounted replay signed out with legacy 4-field receipt must submit a fresh group, not inherit LEGACY1.
    const fixedNow = Date.parse(`${PACK_DAY.id}T12:00:00Z`);
    const nowSpy = jest.spyOn(Date, "now").mockReturnValue(fixedNow);
    const postedGroups: string[] = [];
    let capturedAnswers: number[] = [];
    let capturedTimes: number[] = [];
    try {
      window.localStorage.clear();
      saveBetCheckAnswer("no");
      mockAuthState = {
        ...mockAuthState,
        isAuthenticated: false,
        isLoading: false,
        user: null,
        getToken: jest.fn(async () => null),
      };
      global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = typeof input === "string" ? input : input.toString();
        if (url.includes("/api/guess/groups/") && init?.method === "POST") {
          const code = url.split("/api/guess/groups/")[1]?.split("/")[0] || "";
          const body = JSON.parse(String(init.body || "{}")) as { answers: number[]; step_times: number[]; nickname?: string };
          postedGroups.push(code);
          capturedAnswers = body.answers;
          capturedTimes = body.step_times;
          return mockJsonResponse(201, {
            entry_id: 901,
            entry_key: "key-901",
            nickname: body.nickname || "Guest",
            group_code: code,
            entries: [],
          });
        }
        return mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null });
      }) as unknown as typeof global.fetch;

      window.history.replaceState({}, "", `/guess?day=${PACK_DAY.id}`);
      await act(async () => {
        root.render(<ChanceGame pack={PACK_DAY} packVersion={null} />);
      });
      await flushUi(6);
      await playTapZeroRun();
      await act(async () => {
        root.unmount();
      });
      root = createRoot(host);

      window.localStorage.clear();
      saveBetCheckAnswer("no");
      postedGroups.length = 0;
      const matchFp = buildDailySubmissionFingerprint(capturedAnswers, capturedTimes, null);
      window.localStorage.setItem(
        legacyKey,
        JSON.stringify([{ fingerprint: matchFp, groupCode: "LEGACY99", entryId: 99, nickname: "PriorAcct" }]),
      );

      window.history.replaceState({}, "", `/guess?day=${PACK_DAY.id}`);
      await act(async () => {
        root.render(<ChanceGame pack={PACK_DAY} packVersion={null} />);
      });
      await flushUi(6);
      await playTapZeroRun();

      const saved = loadGame(PACK_DAY);
      expect(saved?.groupCode).not.toBe("LEGACY99");
      expect(saved?.boardEntryId).not.toBe(99);
      expect(saved?.boardNickname).not.toBe("PriorAcct");
      expect(window.location.search).not.toContain("group=LEGACY99");
      expect(postedGroups).toHaveLength(1);
      const stillStored = JSON.parse(window.localStorage.getItem(legacyKey) || "[]") as Array<Record<string, unknown>>;
      expect(stillStored.some((r) => r.groupCode === "LEGACY99" && !("ownerUid" in r))).toBe(true);
    } finally {
      nowSpy.mockRestore();
    }
  });

  test("INTERRUPTED_RETRY_WHILE_LOADING: waits for auth.isLoading to settle before consuming auto-submit or replacing receipt", async () => {
    const fixedNow = Date.parse(`${PACK_DAY.id}T12:00:00Z`);
    const nowSpy = jest.spyOn(Date, "now").mockReturnValue(fixedNow);
    const postedGroups: string[] = [];
    try {
      for (const version of ["pv-a", null] as const) {
        for (const settleTo of ["signed-in", "guest"] as const) {
          for (const replyMode of ["immediate", "delayed"] as const) {
            window.localStorage.clear();
            saveBetCheckAnswer("no");
            postedGroups.length = 0;
            let capturedAnswers: number[] = [];
            let capturedTimes: number[] = [];
            const origGroup = settleTo === "signed-in" ? "GRP-SIG" : "GRP-GST";

            mockAuthState = {
              ...mockAuthState,
              isAuthenticated: settleTo === "signed-in",
              isLoading: false,
              user: settleTo === "signed-in" ? { uid: "acct-load-1", email: "maya@example.com" } : null,
              getToken: jest.fn(async () => (settleTo === "signed-in" ? "tok-load-1" : null)),
            };
            let releaseDelayedBoard: (() => void) | null = null;
            let holdBoardReads = false;
            global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
              const url = typeof input === "string" ? input : input.toString();
              if (url.includes("/api/guess/groups/") && init?.method === "POST") {
                const body = JSON.parse(String(init.body || "{}")) as { answers: number[]; step_times: number[]; nickname?: string };
                postedGroups.push(url);
                capturedAnswers = body.answers;
                capturedTimes = body.step_times;
                return mockJsonResponse(201, {
                  entry_id: 511,
                  entry_key: "key-511",
                  nickname: body.nickname || "Maya",
                  group_code: origGroup,
                  entries: [],
                });
              }
              if (holdBoardReads && replyMode === "delayed") {
                await new Promise<void>((resolve) => {
                  releaseDelayedBoard = resolve;
                });
              }
              return mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null });
            }) as unknown as typeof global.fetch;

            // Complete a game to capture a realistic results state and receipt.
            window.history.replaceState({}, "", `/guess?day=${PACK_DAY.id}`);
            await act(async () => {
              root.render(<ChanceGame pack={PACK_DAY} packVersion={version} />);
            });
            await flushUi(6);
            await playTapZeroRun();
            const completedGame = loadGame(PACK_DAY);
            expect(completedGame).not.toBeNull();
            expect(
              loadSavedDailySubmission(
                PACK_DAY.id,
                buildDailySubmissionFingerprint(capturedAnswers, capturedTimes, version),
                settleTo === "signed-in" ? "acct-load-1" : null,
              ),
            ).not.toBeNull();
            await act(async () => {
              root.unmount();
            });
            root = createRoot(host);

            // Simulate interruption right after receipt write and before group confirmation is persisted.
            postedGroups.length = 0;
            holdBoardReads = true;
            saveSavedDailySubmission(PACK_DAY.id, {
              fingerprint: buildDailySubmissionFingerprint(capturedAnswers, capturedTimes, version),
              groupCode: origGroup,
              entryId: 511,
              nickname: "MayaOrig",
              ...(version ? { packVersion: version } : {}),
              ownerUid: settleTo === "signed-in" ? "acct-load-1" : null,
            });
            saveGame({
              ...completedGame!,
              groupCode: null,
              boardEntryId: null,
              boardNickname: null,
              joinedGroups: [],
              groupEntries: {},
            });

            // Remount while auth identity is still loading.
            mockAuthState = {
              ...mockAuthState,
              isAuthenticated: false,
              isLoading: true,
              user: null,
              getToken: jest.fn(async () => null),
            };
            window.history.replaceState({}, "", `/guess?day=${PACK_DAY.id}`);
            await act(async () => {
              root.render(<ChanceGame pack={PACK_DAY} packVersion={version} />);
            });
            await flushUi(6);
            expect(postedGroups).toHaveLength(0);
            expect(window.location.search).not.toContain("group=");

            // Now settle identity to the original owner; receipt must restore with zero new submissions.
            mockAuthState = {
              ...mockAuthState,
              isAuthenticated: settleTo === "signed-in",
              isLoading: false,
              user: settleTo === "signed-in" ? { uid: "acct-load-1", email: "maya@example.com" } : null,
              getToken: jest.fn(async () => (settleTo === "signed-in" ? "tok-load-1" : null)),
            };
            await act(async () => {
              root.render(<ChanceGame pack={PACK_DAY} packVersion={version} />);
            });
            await flushUi(6);
            if (releaseDelayedBoard) {
              (releaseDelayedBoard as () => void)();
            }
            await flushUi(8);

            expect(postedGroups).toHaveLength(0);
            expect(window.location.search).toContain(`group=${origGroup}`);
            const restored = loadGame(PACK_DAY);
            expect(restored?.groupCode).toBe(origGroup);
            expect(restored?.boardEntryId).toBe(511);
            expect(restored?.boardNickname).toBe("MayaOrig");
            await act(async () => {
              root.unmount();
            });
            root = createRoot(host);
          }
        }
      }
    } finally {
      nowSpy.mockRestore();
    }
  }, 30000);

  test("RETAINED_URL_AND_EARLY_ADD_RECOVERY: handles early Add 503 then matching read AND read-before-add across versioned/unversioned and guest/signed-in", async () => {
    const fixedNow = Date.parse(`${PACK_DAY.id}T12:00:00Z`);
    const nowSpy = jest.spyOn(Date, "now").mockReturnValue(fixedNow);
    const postedGroups: string[] = [];
    try {
      for (const version of ["pv-a", null] as const) {
        for (const mode of ["guest", "signed-in"] as const) {
          for (const order of ["early-add-503-then-read", "read-before-add"] as const) {
            const origGroup = mode === "signed-in" ? "GRP-RETS" : "GRP-RETG";
            const ownerUid = mode === "signed-in" ? "acct-ret-1" : null;
            let capturedAnswers: number[] = [];
            let capturedTimes: number[] = [];
            mockAuthState = {
              ...mockAuthState,
              isAuthenticated: mode === "signed-in",
              isLoading: false,
              user: mode === "signed-in" ? { uid: "acct-ret-1", email: "maya@example.com" } : null,
              getToken: jest.fn(async () => (mode === "signed-in" ? "tok-ret-1" : null)),
            };
            global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
              const url = typeof input === "string" ? input : input.toString();
              if (url.includes("/api/guess/groups/") && init?.method === "POST") {
                const body = JSON.parse(String(init.body || "{}")) as { answers: number[]; step_times: number[]; nickname?: string };
                postedGroups.push(url);
                capturedAnswers = body.answers;
                capturedTimes = body.step_times;
                return mockJsonResponse(201, {
                  entry_id: 611,
                  entry_key: "key-611",
                  nickname: body.nickname || "MayaRet",
                  group_code: origGroup,
                  entries: [],
                });
              }
              return mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null });
            }) as unknown as typeof global.fetch;

            window.localStorage.clear();
            saveBetCheckAnswer("no");
            window.history.replaceState({}, "", `/guess?day=${PACK_DAY.id}`);
            await act(async () => {
              root.render(<ChanceGame pack={PACK_DAY} packVersion={version} />);
            });
            await flushUi(6);
            await playTapZeroRun();
            const completedGame = loadGame(PACK_DAY);
            expect(completedGame).not.toBeNull();
            const initialReceipt = loadSavedDailySubmission(
              PACK_DAY.id,
              buildDailySubmissionFingerprint(capturedAnswers, capturedTimes, version),
              ownerUid,
            );
            expect(initialReceipt).not.toBeNull();
            await act(async () => {
              root.unmount();
            });
            root = createRoot(host);

            // Remount with URL retained as initialGroupCode, receipt-only saved state, and held board read.
            postedGroups.length = 0;
            saveSavedDailySubmission(PACK_DAY.id, {
              fingerprint: buildDailySubmissionFingerprint(capturedAnswers, capturedTimes, version),
              groupCode: origGroup,
              entryId: 611,
              nickname: "MayaRet",
              ...(version ? { packVersion: version } : {}),
              ownerUid,
            });
            saveGame({
              ...completedGame!,
              groupCode: null,
              boardEntryId: null,
              boardNickname: null,
              joinedGroups: [],
              groupEntries: {},
            });
            let releaseRead: (() => void) | null = null;
            let readReleased = false;
            const readGate = new Promise<void>((resolve) => {
              releaseRead = () => {
                readReleased = true;
                resolve();
              };
            });
            global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
              const url = typeof input === "string" ? input : input.toString();
              if (url.includes("/api/guess/groups/") && init?.method === "POST") {
                postedGroups.push(url);
                return mockJsonResponse(503, { detail: "Simulated outage" });
              }
              if (!readReleased) {
                await readGate;
              }
              return mockJsonResponse(200, {
                group_code: origGroup,
                day: PACK_DAY.id,
                entries: [
                  {
                    entry_id: 611,
                    nickname: "MayaRet",
                    answers: capturedAnswers,
                    step_times: capturedTimes,
                    points: 100,
                    step_points: capturedAnswers.map(() => 10),
                    rank: 1,
                  },
                ],
                total_count: 1,
                page: 1,
                total_pages: 1,
                me: null,
              });
            }) as unknown as typeof global.fetch;

            window.history.replaceState({}, "", `/guess?day=${PACK_DAY.id}&group=${origGroup}`);
            await act(async () => {
              root.render(<ChanceGame pack={PACK_DAY} packVersion={version} initialGroupCode={origGroup} />);
            });
            await flushUi(4);

            if (order === "early-add-503-then-read") {
              const addBtn = host.querySelector('[data-testid="add-my-game-btn"]') as HTMLButtonElement | null;
              expect(addBtn).not.toBeNull();
              expect(addBtn!.disabled).toBe(false);
              await act(async () => {
                addBtn!.click();
              });
              await flushUi(6);
              expect(postedGroups).toHaveLength(1);
            }

            if (releaseRead) (releaseRead as () => void)();
            await flushUi(8);

            if (order === "read-before-add") {
              expect(postedGroups).toHaveLength(0);
            }
            const restored = loadGame(PACK_DAY);
            expect(restored?.groupCode).toBe(origGroup);
            expect(restored?.boardEntryId).toBe(611);
            expect(restored?.boardNickname).toBe("MayaRet");
            expect(host.textContent).not.toContain("Simulated outage");

            await act(async () => {
              root.unmount();
            });
            root = createRoot(host);
          }
        }
      }

      // Cross-account replay with retained link and identical play/timings: account B must NOT adopt account A's row.
      const linkGroup = "GRP-CROSSLINK";
      let acctAAnswers: number[] = [];
      let acctATimes: number[] = [];
      postedGroups.length = 0;
      mockAuthState = {
        ...mockAuthState,
        isAuthenticated: true,
        isLoading: false,
        user: { uid: "acct-alpha", email: "alpha@example.com" },
        getToken: jest.fn(async () => "tok-alpha"),
      };
      global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = typeof input === "string" ? input : input.toString();
        if (url.includes("/api/guess/groups/") && init?.method === "POST") {
          const body = JSON.parse(String(init.body || "{}")) as { answers: number[]; step_times: number[]; nickname?: string };
          postedGroups.push(url);
          acctAAnswers = body.answers;
          acctATimes = body.step_times;
          return mockJsonResponse(201, {
            entry_id: 711,
            entry_key: "key-711",
            nickname: "AlphaName",
            group_code: linkGroup,
            entries: [],
          });
        }
        return mockJsonResponse(200, { entries: [], total_count: 0, page: 1, total_pages: 1, me: null });
      }) as unknown as typeof global.fetch;

      window.localStorage.clear();
      saveBetCheckAnswer("no");
      window.history.replaceState({}, "", `/guess?day=${PACK_DAY.id}&group=${linkGroup}`);
      await act(async () => {
        root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={linkGroup} />);
      });
      await flushUi(6);
      await playTapZeroRun();
      expect(acctAAnswers.length).toBe(PACK_DAY.cards.length);
      await act(async () => {
        root.unmount();
      });
      root = createRoot(host);

      // Reopen as account B with empty local state, retained link, and account A's row present on board.
      // Hold account B's POST so we can verify account B NEVER requests A's entry_id or displays A's rank while held.
      postedGroups.length = 0;
      const requestedPublicEntryIds: string[] = [];
      let releaseBetaPost: (() => void) | null = null;
      const betaPostGate = new Promise<void>((resolve) => {
        releaseBetaPost = resolve;
      });
      window.localStorage.clear();
      saveBetCheckAnswer("no");
      mockAuthState = {
        ...mockAuthState,
        isAuthenticated: true,
        isLoading: false,
        user: { uid: "acct-beta", email: "beta@example.com" },
        getToken: jest.fn(async () => "tok-beta"),
      };
      global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = typeof input === "string" ? input : input.toString();
        if (url.includes("/api/guess/groups/") && init?.method === "POST") {
          postedGroups.push(url);
          await betaPostGate;
          return mockJsonResponse(201, {
            entry_id: 722,
            entry_key: "key-722",
            nickname: "BetaName",
            group_code: linkGroup,
            entries: [],
          });
        }
        if (url.includes("/api/guess/public-board") || url.includes("/api/guess/board")) {
          const parsed = new URL(url, "https://example.com");
          const eid = parsed.searchParams.get("entry_id");
          if (eid) requestedPublicEntryIds.push(eid);
        }
        return mockJsonResponse(200, {
          group_code: linkGroup,
          day: PACK_DAY.id,
          entries: [
            {
              entry_id: 711,
              nickname: "AlphaName",
              answers: acctAAnswers,
              step_times: acctATimes,
              points: 100,
              step_points: acctAAnswers.map(() => 10),
              rank: 1,
            },
          ],
          total_count: 1,
          page: 1,
          total_pages: 1,
          me: null,
        });
      }) as unknown as typeof global.fetch;

      window.history.replaceState({}, "", `/guess?day=${PACK_DAY.id}&group=${linkGroup}`);
      await act(async () => {
        root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={linkGroup} />);
      });
      await flushUi(6);
      await playTapZeroRun();
      expect(postedGroups).toHaveLength(1);
      // While B's POST is held, B must NOT request A's entry_id (711).
      expect(requestedPublicEntryIds).not.toContain("711");
      if (releaseBetaPost) (releaseBetaPost as () => void)();
      await flushUi(8);
      const betaGame = loadGame(PACK_DAY);
      expect(betaGame?.boardEntryId).not.toBe(711);
      expect(betaGame?.boardNickname).not.toBe("AlphaName");
    } finally {
      nowSpy.mockRestore();
    }
  }, 30000);

  test("SECOND_PLAYER_ERROR_NOT_SWALLOWED: accepting player 1 then rejecting player 2 surfaces 409/422/503 instead of sticking on Saving", async () => {
    const fixedNow = Date.parse(`${PACK_DAY.id}T12:00:00Z`);
    const nowSpy = jest.spyOn(Date, "now").mockReturnValue(fixedNow);
    try {
      for (const errStatus of [409, 422, 503] as const) {
        const groupCode = `GRP-P2-${errStatus}`;
        const p1 = makeCompletedEntry(PACK_DAY, "Maya");
        const p2 = makeCompletedEntry(PACK_DAY, "Devon");
        const answers = p1.guesses.map((g) => (typeof g === "number" ? g : 0));
        const times = PACK_DAY.steps.map(() => 5);
        let postCount = 0;

        window.localStorage.clear();
        saveBetCheckAnswer("no");
        saveGame({
          packId: PACK_DAY.id,
          packVersion: "pv-a",
          phase: "results",
          index: PACK_DAY.cards.length - 1,
          turn: 0,
          here: [p1, p2],
          link: [],
        });
        mockAuthState = {
          ...mockAuthState,
          isAuthenticated: false,
          isLoading: false,
          user: null,
          getToken: jest.fn(async () => null),
        };
        global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
          const url = typeof input === "string" ? input : input.toString();
          if (url.includes(`/groups/${groupCode}/entries`) && init?.method === "POST") {
            postCount += 1;
            const body = JSON.parse(String(init.body || "{}")) as { nickname: string };
            if (postCount === 1) {
              return mockJsonResponse(201, {
                group_code: groupCode,
                day: PACK_DAY.id,
                pack_version: "pv-a",
                entry_id: 901,
                entry_key: "key-901",
                entries: [
                  {
                    entry_id: 901,
                    nickname: body.nickname,
                    answers,
                    step_times: times,
                    points: totalPoints(PACK_DAY, p1),
                    step_points: PACK_DAY.steps.map((_, s) => stepScore(PACK_DAY, p1, s).points),
                    total_time_seconds: 15,
                  },
                ],
              });
            }
            if (errStatus === 409) {
              return mockJsonResponse(409, { detail: "Name already used on this board.", reason: "nickname_refused" });
            }
            if (errStatus === 422) {
              return mockJsonResponse(422, { detail: "Second player write refused." });
            }
            return mockJsonResponse(503, { detail: "Second player temporary outage." });
          }
          return mockJsonResponse(200, { ...makeBoard(PACK_DAY.id, groupCode), pack_version: "pv-a", entries: [] });
        }) as unknown as typeof global.fetch;

        window.history.replaceState({}, "", `/guess?day=${PACK_DAY.id}&group=${groupCode}`);
        await act(async () => {
          root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupCode} />);
        });
        await flushUi(8);
        const addBtn = host.querySelector('[data-testid="add-my-game-btn"]') as HTMLButtonElement | null;
        if (addBtn && !addBtn.disabled) {
          await act(async () => {
            addBtn.click();
          });
          await flushUi(8);
        }
        expect(postCount).toBe(2);
        const text = host.textContent || "";
        expect(text).not.toMatch(/Saving\.\.\./);
        expect(text).toContain("Could not save to the group board.");
        if (errStatus === 409) {
          expect(text).toContain("Name already used on this board.");
        } else {
          expect(text).toContain("Could not save your finished game right now.");
          expect(text).toContain("Try saving again");
        }
        await act(async () => {
          root.unmount();
        });
        root = createRoot(host);
      }
    } finally {
      nowSpy.mockRestore();
    }
  }, 30000);

  test("SOLO_LATE_WRITE_AFTER_EMPTY_READ_RESTORE: ignores late 503, 409 (no second POST), and 201 (keeps restored receipt)", async () => {
    const fixedNow = Date.parse(`${PACK_DAY.id}T12:00:00Z`);
    const nowSpy = jest.spyOn(Date, "now").mockReturnValue(fixedNow);
    try {
      for (const outcome of [503, 409, 201] as const) {
        const origGroup = `GRP-LATE-${outcome}`;
        const entry = makeCompletedEntry(PACK_DAY, "You");
        const answers = entry.guesses.map((g) => (typeof g === "number" ? g : 0));
        const times = PACK_DAY.steps.map(() => Math.max(0, Math.min(PACK_DAY.perRound * 60, Math.round(entry.times[0] ?? 0))));
        let postCount = 0;
        let releaseRead: (() => void) | null = null;
        let readReleased = false;
        const readGate = new Promise<void>((resolve) => {
          releaseRead = () => {
            readReleased = true;
            resolve();
          };
        });
        let releaseWrite: (() => void) | null = null;
        const writeGate = new Promise<void>((resolve) => {
          releaseWrite = resolve;
        });

        window.localStorage.clear();
        saveBetCheckAnswer("no");
        saveSavedDailySubmission(PACK_DAY.id, {
          fingerprint: buildDailySubmissionFingerprint(answers, times, "pv-a"),
          groupCode: origGroup,
          entryId: 811,
          nickname: "MayaLate",
          packVersion: "pv-a",
          ownerUid: null,
        });
        saveGame({
          packId: PACK_DAY.id,
          packVersion: "pv-a",
          phase: "results",
          index: PACK_DAY.cards.length - 1,
          turn: 0,
          here: [entry],
          link: [],
          groupCode: null,
          boardEntryId: null,
          boardNickname: null,
          joinedGroups: [],
          groupEntries: {},
        });
        mockAuthState = {
          ...mockAuthState,
          isAuthenticated: false,
          isLoading: false,
          user: null,
          getToken: jest.fn(async () => null),
        };
        global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
          const url = typeof input === "string" ? input : input.toString();
          if (url.includes(`/groups/${origGroup}/entries`) && init?.method === "POST") {
            postCount += 1;
            await writeGate;
            if (outcome === 503) {
              return mockJsonResponse(503, { detail: "Late solo outage" });
            }
            if (outcome === 409) {
              return mockJsonResponse(409, { detail: "Nickname taken" });
            }
            return mockJsonResponse(201, {
              group_code: origGroup,
              day: PACK_DAY.id,
              pack_version: "pv-a",
              entry_id: 999,
              entry_key: "key-999",
              nickname: "WrongReplacement",
              entries: [],
            });
          }
          if (!readReleased) {
            await readGate;
          }
          return mockJsonResponse(200, { ...makeBoard(PACK_DAY.id, origGroup), pack_version: "pv-a", entries: [] });
        }) as unknown as typeof global.fetch;

        window.history.replaceState({}, "", `/guess?day=${PACK_DAY.id}&group=${origGroup}`);
        await act(async () => {
          root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={origGroup} />);
        });
        await flushUi(4);
        const addBtn = host.querySelector('[data-testid="add-my-game-btn"]') as HTMLButtonElement | null;
        expect(addBtn).not.toBeNull();
        expect(addBtn!.disabled).toBe(false);
        await act(async () => {
          addBtn!.click();
        });
        await flushUi(2);
        expect(postCount).toBe(1);

        // Resolve empty board read FIRST so auto-recovery restores the saved receipt.
        if (releaseRead) (releaseRead as () => void)();
        await flushUi(8);
        // THEN resolve/reject the held solo write.
        if (releaseWrite) (releaseWrite as () => void)();
        await flushUi(8);

        expect(postCount).toBe(1);
        expect(host.textContent || "").not.toContain("Late solo outage");
        const saved = loadGame(PACK_DAY);
        expect(saved?.boardEntryId).toBe(811);
        expect(saved?.boardNickname).toBe("MayaLate");
        await act(async () => {
          root.unmount();
        });
        root = createRoot(host);
      }
    } finally {
      nowSpy.mockRestore();
    }
  }, 30000);

  test("SECOND_PLAYER_RENAME_AFTER_IDENTICAL_CHOICE_REFUSAL: replacing refused second player fires 3rd POST and retains both", async () => {
    const fixedNow = Date.parse(`${PACK_DAY.id}T12:00:00Z`);
    const nowSpy = jest.spyOn(Date, "now").mockReturnValue(fixedNow);
    try {
      const groupCode = "GRP-P2-RENAME";
      const p1 = makeCompletedEntry(PACK_DAY, "Maya");
      const p2 = makeCompletedEntry(PACK_DAY, "Devon");
      const answers = p1.guesses.map((g) => (typeof g === "number" ? g : 0));
      const times = PACK_DAY.steps.map(() => 5);
      const postedNicks: string[] = [];

      window.localStorage.clear();
      saveBetCheckAnswer("no");
      saveGame({
        packId: PACK_DAY.id,
        packVersion: "pv-a",
        phase: "results",
        index: PACK_DAY.cards.length - 1,
        turn: 0,
        here: [p1, p2],
        link: [],
      });
      mockAuthState = {
        ...mockAuthState,
        isAuthenticated: false,
        isLoading: false,
        user: null,
        getToken: jest.fn(async () => null),
      };
      global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = typeof input === "string" ? input : input.toString();
        if (url.includes(`/groups/${groupCode}/entries`) && init?.method === "POST") {
          const body = JSON.parse(String(init.body || "{}")) as { nickname: string };
          postedNicks.push(body.nickname);
          if (postedNicks.length === 1) {
            return mockJsonResponse(201, {
              group_code: groupCode,
              day: PACK_DAY.id,
              pack_version: "pv-a",
              entry_id: 911,
              entry_key: "key-911",
              entries: [
                {
                  entry_id: 911,
                  nickname: body.nickname,
                  answers,
                  step_times: times,
                  points: totalPoints(PACK_DAY, p1),
                  step_points: PACK_DAY.steps.map((_, s) => stepScore(PACK_DAY, p1, s).points),
                  total_time_seconds: 15,
                },
              ],
            });
          }
          if (postedNicks.length === 2) {
            return mockJsonResponse(422, { detail: "Name refused.", reason: "nickname_refused" });
          }
          return mockJsonResponse(201, {
            group_code: groupCode,
            day: PACK_DAY.id,
            pack_version: "pv-a",
            entry_id: 912,
            entry_key: "key-912",
            entries: [
              {
                entry_id: 911,
                nickname: "Maya",
                answers,
                step_times: times,
                points: totalPoints(PACK_DAY, p1),
                step_points: PACK_DAY.steps.map((_, s) => stepScore(PACK_DAY, p1, s).points),
                total_time_seconds: 15,
              },
              {
                entry_id: 912,
                nickname: body.nickname,
                answers,
                step_times: times,
                points: totalPoints(PACK_DAY, p2),
                step_points: PACK_DAY.steps.map((_, s) => stepScore(PACK_DAY, p2, s).points),
                total_time_seconds: 15,
              },
            ],
          });
        }
        return mockJsonResponse(200, { ...makeBoard(PACK_DAY.id, groupCode), pack_version: "pv-a", entries: [] });
      }) as unknown as typeof global.fetch;

      window.history.replaceState({}, "", `/guess?day=${PACK_DAY.id}&group=${groupCode}`);
      await act(async () => {
        root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupCode} />);
      });
      await flushUi(8);
      const addBtn = host.querySelector('[data-testid="add-my-game-btn"]') as HTMLButtonElement | null;
      if (addBtn && !addBtn.disabled) {
        await act(async () => {
          addBtn.click();
        });
        await flushUi(8);
      }
      expect(postedNicks).toEqual(["Maya", "Devon"]);
      const input = host.querySelector('[data-testid="save-error"] input') as HTMLInputElement | null;
      expect(input).not.toBeNull();
      await act(async () => {
        Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(input!, "DevonB");
        input!.dispatchEvent(new Event("input", { bubbles: true }));
        input!.dispatchEvent(new Event("change", { bubbles: true }));
      });
      await flushUi(2);
      const saveBtn = Array.from(host.querySelectorAll('[data-testid="save-error"] button')).find((b) =>
        /save name/i.test(b.textContent || ""),
      ) as HTMLButtonElement;
      expect(saveBtn).toBeTruthy();
      await act(async () => {
        saveBtn.click();
      });
      await flushUi(8);
      expect(postedNicks).toEqual(["Maya", "Devon", "DevonB"]);
      const saved = loadGame(PACK_DAY);
      expect(saved?.groupEntries?.[groupCode]?.playerEntryIds?.devonb).toBe(912);
    } finally {
      nowSpy.mockRestore();
    }
  }, 30000);

  test("ACTIVE_SAVE_RACE_EMPTY_READ_BEFORE_201: empty read resolving before player 1 201 still submits player 2", async () => {
    const fixedNow = Date.parse(`${PACK_DAY.id}T12:00:00Z`);
    const nowSpy = jest.spyOn(Date, "now").mockReturnValue(fixedNow);
    try {
      const groupCode = "GRP-RACE-P1-P2";
      const p1 = makeCompletedEntry(PACK_DAY, "Maya");
      const p2 = makeCompletedEntry(PACK_DAY, "Devon");
      const answers = p1.guesses.map((g) => (typeof g === "number" ? g : 0));
      const times = PACK_DAY.steps.map(() => 5);
      const postedNicks: string[] = [];
      let releaseRead: (() => void) | null = null;
      let readReleased = false;
      const readGate = new Promise<void>((resolve) => {
        releaseRead = () => {
          readReleased = true;
          resolve();
        };
      });
      let releaseP1Post: (() => void) | null = null;
      const p1PostGate = new Promise<void>((resolve) => {
        releaseP1Post = resolve;
      });

      window.localStorage.clear();
      saveBetCheckAnswer("no");
      // Snapshot captured right after player 1 receipt write, before group update.
      saveSavedDailySubmission(PACK_DAY.id, {
        fingerprint: buildDailySubmissionFingerprint(answers, times, "pv-a"),
        groupCode,
        entryId: 921,
        nickname: "Maya",
        packVersion: "pv-a",
        ownerUid: null,
      });
      saveGame({
        packId: PACK_DAY.id,
        packVersion: "pv-a",
        phase: "results",
        index: PACK_DAY.cards.length - 1,
        turn: 0,
        here: [p1, p2],
        link: [],
        groupCode: null,
        boardEntryId: null,
        boardNickname: null,
        joinedGroups: [],
        groupEntries: {},
      });
      mockAuthState = {
        ...mockAuthState,
        isAuthenticated: false,
        isLoading: false,
        user: null,
        getToken: jest.fn(async () => null),
      };
      global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = typeof input === "string" ? input : input.toString();
        if (url.includes(`/groups/${groupCode}/entries`) && init?.method === "POST") {
          const body = JSON.parse(String(init.body || "{}")) as { nickname: string };
          postedNicks.push(body.nickname);
          if (body.nickname === "Maya") {
            await p1PostGate;
            return mockJsonResponse(201, {
              group_code: groupCode,
              day: PACK_DAY.id,
              pack_version: "pv-a",
              entry_id: 921,
              entry_key: "key-921",
              entries: [],
            });
          }
          return mockJsonResponse(201, {
            group_code: groupCode,
            day: PACK_DAY.id,
            pack_version: "pv-a",
            entry_id: 922,
            entry_key: "key-922",
            entries: [],
          });
        }
        if (!readReleased) {
          await readGate;
        }
        return mockJsonResponse(200, { ...makeBoard(PACK_DAY.id, groupCode), pack_version: "pv-a", entries: [] });
      }) as unknown as typeof global.fetch;

      window.history.replaceState({}, "", `/guess?day=${PACK_DAY.id}&group=${groupCode}`);
      await act(async () => {
        root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupCode} />);
      });
      await flushUi(4);
      const addBtn = host.querySelector('[data-testid="add-my-game-btn"]') as HTMLButtonElement | null;
      expect(addBtn).not.toBeNull();
      expect(addBtn!.disabled).toBe(false);
      await act(async () => {
        addBtn!.click();
      });
      await flushUi(2);
      expect(postedNicks).toEqual(["Maya"]);

      // Resolve empty read FIRST. Must NOT mark group joined or clear Saving while player 2 is unconfirmed.
      if (releaseRead) (releaseRead as () => void)();
      await flushUi(6);
      expect(host.textContent || "").toContain("Saving");

      // Now resolve player 1 201 -> loop must continue and POST player 2 ("Devon").
      if (releaseP1Post) (releaseP1Post as () => void)();
      await flushUi(10);
      expect(postedNicks).toEqual(["Maya", "Devon"]);
      const saved = loadGame(PACK_DAY);
      expect(saved?.groupEntries?.[groupCode]?.playerEntryIds?.devon).toBe(922);
    } finally {
      nowSpy.mockRestore();
    }
  }, 30000);

  test("THREE_PLAYER_REMOUNT_AND_RACE: distinct receipt required per player when players 2 and 3 share identical choices and times", async () => {
    const fixedNow = Date.parse(`${PACK_DAY.id}T12:00:00Z`);
    const nowSpy = jest.spyOn(Date, "now").mockReturnValue(fixedNow);
    try {
      const groupCode = "GRP-3P-IDENT";
      const p1 = makeCompletedEntry(PACK_DAY, "Maya");
      const p2 = makeCompletedEntry(PACK_DAY, "Devon");
      const p3 = makeCompletedEntry(PACK_DAY, "Avery");
      // Give p1 a different first choice; p2 and p3 share identical choices and rounded times.
      p1.guesses = p1.guesses.map((g, i) => (i === 0 ? (typeof g === "number" ? (g === 0 ? 1 : 0) : 1) : g));
      const p1Ans = p1.guesses.map((g) => (typeof g === "number" ? g : 0));
      const p2Ans = p2.guesses.map((g) => (typeof g === "number" ? g : 0));
      const times = PACK_DAY.steps.map(() => 5);
      const postedNicks: string[] = [];
      let releaseRead: (() => void) | null = null;
      let readReleased = false;
      const readGate = new Promise<void>((resolve) => {
        releaseRead = () => {
          readReleased = true;
          resolve();
        };
      });
      let releaseP2Post: (() => void) | null = null;
      const p2PostGate = new Promise<void>((resolve) => {
        releaseP2Post = resolve;
      });

      window.localStorage.clear();
      saveBetCheckAnswer("no");
      saveSavedDailySubmission(PACK_DAY.id, {
        fingerprint: buildDailySubmissionFingerprint(p1Ans, times, "pv-a"),
        groupCode,
        entryId: 931,
        nickname: "Maya",
        packVersion: "pv-a",
        ownerUid: null,
      });
      saveSavedDailySubmission(PACK_DAY.id, {
        fingerprint: buildDailySubmissionFingerprint(p2Ans, times, "pv-a"),
        groupCode,
        entryId: 932,
        nickname: "Devon",
        packVersion: "pv-a",
        ownerUid: null,
      });
      saveGame({
        packId: PACK_DAY.id,
        packVersion: "pv-a",
        phase: "results",
        index: PACK_DAY.cards.length - 1,
        turn: 0,
        here: [p1, p2, p3],
        link: [],
        groupCode: null,
        boardEntryId: null,
        boardNickname: null,
        joinedGroups: [],
        groupEntries: {},
      });
      mockAuthState = {
        ...mockAuthState,
        isAuthenticated: false,
        isLoading: false,
        user: null,
        getToken: jest.fn(async () => null),
      };
      global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = typeof input === "string" ? input : input.toString();
        if (url.includes(`/groups/${groupCode}/entries`) && init?.method === "POST") {
          const body = JSON.parse(String(init.body || "{}")) as { nickname: string };
          postedNicks.push(body.nickname);
          if (body.nickname === "Maya") {
            return mockJsonResponse(201, {
              group_code: groupCode,
              day: PACK_DAY.id,
              pack_version: "pv-a",
              entry_id: 931,
              entry_key: "key-931",
              entries: [],
            });
          }
          if (body.nickname === "Devon") {
            await p2PostGate;
            return mockJsonResponse(201, {
              group_code: groupCode,
              day: PACK_DAY.id,
              pack_version: "pv-a",
              entry_id: 932,
              entry_key: "key-932",
              entries: [],
            });
          }
          return mockJsonResponse(201, {
            group_code: groupCode,
            day: PACK_DAY.id,
            pack_version: "pv-a",
            entry_id: 933,
            entry_key: "key-933",
            entries: [],
          });
        }
        if (!readReleased) {
          await readGate;
        }
        return mockJsonResponse(200, { ...makeBoard(PACK_DAY.id, groupCode), pack_version: "pv-a", entries: [] });
      }) as unknown as typeof global.fetch;

      window.history.replaceState({}, "", `/guess?day=${PACK_DAY.id}&group=${groupCode}`);
      await act(async () => {
        root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupCode} />);
      });
      await flushUi(4);
      const addBtn = host.querySelector('[data-testid="add-my-game-btn"]') as HTMLButtonElement | null;
      expect(addBtn).not.toBeNull();
      await act(async () => {
        addBtn!.click();
      });
      await flushUi(2);
      expect(postedNicks).toEqual(["Maya", "Devon"]);

      // Empty board resolves FIRST: player 3 ("Avery") is still unconfirmed, so must stay Saving!
      if (releaseRead) (releaseRead as () => void)();
      await flushUi(6);
      expect(host.textContent || "").toContain("Saving");

      // Player 2 resolves -> loop proceeds to player 3 ("Avery") and stores all 3 distinct ids!
      if (releaseP2Post) (releaseP2Post as () => void)();
      await flushUi(10);
      expect(postedNicks).toEqual(["Maya", "Devon", "Avery"]);
      const saved = loadGame(PACK_DAY);
      expect(saved?.groupEntries?.[groupCode]?.playerEntryIds?.maya).toBe(931);
      expect(saved?.groupEntries?.[groupCode]?.playerEntryIds?.devon).toBe(932);
      expect(saved?.groupEntries?.[groupCode]?.playerEntryIds?.avery).toBe(933);
    } finally {
      nowSpy.mockRestore();
    }
  }, 30000);

  test("THREE_PLAYER_DUPLICATE_POLICY_REUSED_RECEIPT: server returning player 2 entry for player 3 keeps group pending instead of falsely joining", async () => {
    const fixedNow = Date.parse(`${PACK_DAY.id}T12:00:00Z`);
    const nowSpy = jest.spyOn(Date, "now").mockReturnValue(fixedNow);
    try {
      const groupCode = "GRP-3P-REUSE";
      const p1 = makeCompletedEntry(PACK_DAY, "Maya");
      const p2 = makeCompletedEntry(PACK_DAY, "Devon");
      const p3 = makeCompletedEntry(PACK_DAY, "Avery");
      p1.guesses = p1.guesses.map((g, i) => (i === 0 ? (typeof g === "number" ? (g === 0 ? 1 : 0) : 1) : g));
      const p1Ans = p1.guesses.map((g) => (typeof g === "number" ? g : 0));
      const p2Ans = p2.guesses.map((g) => (typeof g === "number" ? g : 0));
      const times = PACK_DAY.steps.map(() => 5);
      const postedNicks: string[] = [];

      window.localStorage.clear();
      saveBetCheckAnswer("no");
      saveGame({
        packId: PACK_DAY.id,
        packVersion: "pv-a",
        phase: "results",
        index: PACK_DAY.cards.length - 1,
        turn: 0,
        here: [p1, p2, p3],
        link: [],
      });
      mockAuthState = {
        ...mockAuthState,
        isAuthenticated: false,
        isLoading: false,
        user: null,
        getToken: jest.fn(async () => null),
      };
      global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = typeof input === "string" ? input : input.toString();
        if (url.includes(`/groups/${groupCode}/entries`) && init?.method === "POST") {
          const body = JSON.parse(String(init.body || "{}")) as { nickname: string };
          postedNicks.push(body.nickname);
          if (body.nickname === "Maya") {
            return mockJsonResponse(201, {
              group_code: groupCode,
              day: PACK_DAY.id,
              pack_version: "pv-a",
              entry_id: 941,
              entry_key: "key-941",
              entries: [
                {
                  entry_id: 941,
                  nickname: "Maya",
                  answers: p1Ans,
                  step_times: times,
                  points: totalPoints(PACK_DAY, p1),
                  step_points: PACK_DAY.steps.map((_, s) => stepScore(PACK_DAY, p1, s).points),
                  total_time_seconds: 15,
                },
              ],
            });
          }
          // Existing duplicate policy: Devon gets 201 (942), Avery gets 200 reusing Devon's row (942).
          return mockJsonResponse(body.nickname === "Devon" ? 201 : 200, {
            group_code: groupCode,
            day: PACK_DAY.id,
            pack_version: "pv-a",
            entry_id: 942,
            entries: [
              {
                entry_id: 941,
                nickname: "Maya",
                answers: p1Ans,
                step_times: times,
                points: totalPoints(PACK_DAY, p1),
                step_points: PACK_DAY.steps.map((_, s) => stepScore(PACK_DAY, p1, s).points),
                total_time_seconds: 15,
              },
              {
                entry_id: 942,
                nickname: "Devon",
                answers: p2Ans,
                step_times: times,
                points: totalPoints(PACK_DAY, p2),
                step_points: PACK_DAY.steps.map((_, s) => stepScore(PACK_DAY, p2, s).points),
                total_time_seconds: 15,
              },
            ],
          });
        }
        return mockJsonResponse(200, { ...makeBoard(PACK_DAY.id, groupCode), pack_version: "pv-a", entries: [] });
      }) as unknown as typeof global.fetch;

      window.history.replaceState({}, "", `/guess?day=${PACK_DAY.id}&group=${groupCode}`);
      await act(async () => {
        root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupCode} />);
      });
      await flushUi(6);
      const addBtn = host.querySelector('[data-testid="add-my-game-btn"]') as HTMLButtonElement | null;
      expect(addBtn).not.toBeNull();
      await act(async () => {
        addBtn!.click();
      });
      await flushUi(10);
      expect(postedNicks).toEqual(["Maya", "Devon", "Avery"]);
      expect(host.textContent || "").toContain("Could not confirm a separate board row");
      expect(host.textContent || "").not.toContain("Your score is on today's board.");
      const saved = loadGame(PACK_DAY);
      expect(saved?.joinedGroups ?? []).not.toContain(groupCode);
      expect(saved?.groupEntries?.[groupCode]?.playerEntryIds?.avery).toBeUndefined();
    } finally {
      nowSpy.mockRestore();
    }
  }, 30000);

  test("UNNAMED_PRIMARY_PLUS_SECOND_PLAYER_DISTINCT_RECEIPTS: confirms cleanly without error alert for full and empty reply boards", async () => {
    const fixedNow = Date.parse(`${PACK_DAY.id}T12:00:00Z`);
    const nowSpy = jest.spyOn(Date, "now").mockReturnValue(fixedNow);
    try {
      for (const emptyReplyBoard of [false, true]) {
        const groupCode = emptyReplyBoard ? "GRP-U2-EMPTY" : "GRP-U2-FULL";
        const p1 = makeCompletedEntry(PACK_DAY, "You");
        const p2 = makeCompletedEntry(PACK_DAY, "Devon");
        p1.guesses = p1.guesses.map((g, i) => (i === 0 ? (typeof g === "number" ? (g === 0 ? 1 : 0) : 1) : g));
        const p1Ans = p1.guesses.map((g) => (typeof g === "number" ? g : 0));
        const p2Ans = p2.guesses.map((g) => (typeof g === "number" ? g : 0));
        const times = PACK_DAY.steps.map(() => 5);
        const postedNicks: string[] = [];

        window.localStorage.clear();
        saveBetCheckAnswer("no");
        saveGame({
          packId: PACK_DAY.id,
          packVersion: "pv-a",
          phase: "results",
          index: PACK_DAY.cards.length - 1,
          turn: 0,
          here: [p1, p2],
          link: [],
        });
        mockAuthState = {
          ...mockAuthState,
          isAuthenticated: false,
          isLoading: false,
          user: null,
          getToken: jest.fn(async () => null),
        };
        global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
          const url = typeof input === "string" ? input : input.toString();
          if (url.includes(`/groups/${groupCode}/entries`) && init?.method === "POST") {
            const body = JSON.parse(String(init.body || "{}")) as { nickname: string };
            postedNicks.push(body.nickname);
            const isSecond = body.nickname === "Devon";
            const row1 = {
              entry_id: 951,
              nickname: isSecond ? postedNicks[0] : body.nickname,
              answers: p1Ans,
              step_times: times,
              points: totalPoints(PACK_DAY, p1),
              step_points: PACK_DAY.steps.map((_, s) => stepScore(PACK_DAY, p1, s).points),
              total_time_seconds: 15,
            };
            const row2 = {
              entry_id: 952,
              nickname: "Devon",
              answers: p2Ans,
              step_times: times,
              points: totalPoints(PACK_DAY, p2),
              step_points: PACK_DAY.steps.map((_, s) => stepScore(PACK_DAY, p2, s).points),
              total_time_seconds: 15,
            };
            return mockJsonResponse(201, {
              group_code: groupCode,
              day: PACK_DAY.id,
              pack_version: "pv-a",
              entry_id: isSecond ? 952 : 951,
              entry_key: isSecond ? "key-952" : "key-951",
              entries: emptyReplyBoard ? [] : isSecond ? [row1, row2] : [row1],
            });
          }
          return mockJsonResponse(200, { ...makeBoard(PACK_DAY.id, groupCode), pack_version: "pv-a", entries: [] });
        }) as unknown as typeof global.fetch;

        window.history.replaceState({}, "", `/guess?day=${PACK_DAY.id}&group=${groupCode}`);
        await act(async () => {
          root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupCode} />);
        });
        await flushUi(6);
        const addBtn = host.querySelector('[data-testid="add-my-game-btn"]') as HTMLButtonElement | null;
        expect(addBtn).not.toBeNull();
        await act(async () => {
          addBtn!.click();
        });
        await flushUi(10);
        expect(postedNicks).toHaveLength(2);
        expect(host.querySelector('[data-testid="save-error"]')).toBeNull();
        expect(host.textContent || "").not.toContain("Could not confirm a separate board row");
        const saved = loadGame(PACK_DAY);
        expect(saved?.joinedGroups ?? []).toContain(groupCode);
        expect(saved?.groupEntries?.[groupCode]?.playerEntryIds?.you).toBe(951);
        expect(saved?.groupEntries?.[groupCode]?.playerEntryIds?.devon).toBe(952);
        await act(async () => {
          root.unmount();
        });
        root = createRoot(host);
      }
    } finally {
      nowSpy.mockRestore();
    }
  }, 30000);

  test("UNNAMED_PRIMARY_HELD_SECOND_PLAYER: does not persist joinedGroups before player 2 confirms", async () => {
    const fixedNow = Date.parse(`${PACK_DAY.id}T12:00:00Z`);
    const nowSpy = jest.spyOn(Date, "now").mockReturnValue(fixedNow);
    try {
      const groupCode = "GRP-U2-HOLD";
      const p1 = makeCompletedEntry(PACK_DAY, "You");
      const p2 = makeCompletedEntry(PACK_DAY, "Devon");
      p1.guesses = p1.guesses.map((g, i) => (i === 0 ? (typeof g === "number" ? (g === 0 ? 1 : 0) : 1) : g));
      const times = PACK_DAY.steps.map(() => 5);
      let resolveSecond: ((res: Response) => void) | null = null;

      window.localStorage.clear();
      saveBetCheckAnswer("no");
      saveGame({
        packId: PACK_DAY.id,
        packVersion: "pv-a",
        phase: "results",
        index: PACK_DAY.cards.length - 1,
        turn: 0,
        here: [p1, p2],
        link: [],
      });
      mockAuthState = {
        ...mockAuthState,
        isAuthenticated: false,
        isLoading: false,
        user: null,
        getToken: jest.fn(async () => null),
      };
      global.fetch = jest.fn((input: RequestInfo | URL, init?: RequestInit) => {
        const url = typeof input === "string" ? input : input.toString();
        if (url.includes(`/groups/${groupCode}/entries`) && init?.method === "POST") {
          const body = JSON.parse(String(init.body || "{}")) as { nickname: string };
          if (body.nickname === "Devon") {
            return new Promise<Response>((resolve) => {
              resolveSecond = resolve;
            });
          }
          return Promise.resolve(
            mockJsonResponse(201, {
              group_code: groupCode,
              day: PACK_DAY.id,
              pack_version: "pv-a",
              entry_id: 961,
              entry_key: "key-961",
              entries: [],
            }),
          );
        }
        return Promise.resolve(mockJsonResponse(200, { ...makeBoard(PACK_DAY.id, groupCode), pack_version: "pv-a", entries: [] }));
      }) as unknown as typeof global.fetch;

      window.history.replaceState({}, "", `/guess?day=${PACK_DAY.id}&group=${groupCode}`);
      await act(async () => {
        root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupCode} />);
      });
      await flushUi(6);
      const addBtn = host.querySelector('[data-testid="add-my-game-btn"]') as HTMLButtonElement | null;
      expect(addBtn).not.toBeNull();
      await act(async () => {
        addBtn!.click();
      });
      await flushUi(6);
      // While player 2 POST is still pending, group must NOT be marked joined in localStorage.
      expect(resolveSecond).not.toBeNull();
      expect(loadGame(PACK_DAY)?.joinedGroups ?? []).not.toContain(groupCode);
      // Fail player 2 and verify group stays unjoined.
      await act(async () => {
        resolveSecond!(mockJsonResponse(503, { detail: "Temporarily unavailable" }));
      });
      await flushUi(8);
      expect(loadGame(PACK_DAY)?.joinedGroups ?? []).not.toContain(groupCode);
      expect(host.querySelector('[data-testid="save-error"]')).not.toBeNull();
      expect(times.length).toBe(PACK_DAY.steps.length);
    } finally {
      nowSpy.mockRestore();
    }
  }, 30000);

  test("UPGRADE_DUPLICATE_PLAYER_ENTRY_IDS: strips colliding ID on hydration, drops group from joinedGroups, and allows completing player 3", async () => {
    const fixedNow = Date.parse(`${PACK_DAY.id}T12:00:00Z`);
    const nowSpy = jest.spyOn(Date, "now").mockReturnValue(fixedNow);
    try {
      const groupCode = "GRP-UPG-DUP";
      const p1 = makeCompletedEntry(PACK_DAY, "Maya");
      const p2 = makeCompletedEntry(PACK_DAY, "Devon");
      const p3 = makeCompletedEntry(PACK_DAY, "Avery");
      const p1Ans = p1.guesses.map((g) => (typeof g === "number" ? g : 0));
      const postedNicks: string[] = [];

      window.localStorage.clear();
      saveBetCheckAnswer("no");
      saveGame({
        packId: PACK_DAY.id,
        packVersion: "pv-a",
        groupCode,
        joinedGroups: [groupCode],
        groupEntries: {
          [groupCode]: {
            entryId: 971,
            entryKey: "key-971",
            nickname: "Maya",
            answers: p1Ans,
            playerEntryIds: { maya: 971, devon: 972, avery: 972 },
          },
        },
        boardNickname: "Maya",
        boardEntryId: 971,
        boardEntryKey: "key-971",
        phase: "results",
        index: PACK_DAY.cards.length - 1,
        turn: 0,
        here: [
          { ...p1, entryId: 971 },
          { ...p2, entryId: 972 },
          { ...p3, entryId: 972 },
        ],
        link: [],
      });
      mockAuthState = {
        ...mockAuthState,
        isAuthenticated: false,
        isLoading: false,
        user: null,
        getToken: jest.fn(async () => null),
      };
      global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = typeof input === "string" ? input : input.toString();
        if (url.includes(`/groups/${groupCode}/entries`) && init?.method === "POST") {
          const body = JSON.parse(String(init.body || "{}")) as { nickname: string };
          postedNicks.push(body.nickname);
          return mockJsonResponse(201, {
            group_code: groupCode,
            day: PACK_DAY.id,
            pack_version: "pv-a",
            entry_id: 973,
            entry_key: "key-973",
            entries: [],
          });
        }
        return mockJsonResponse(200, { ...makeBoard(PACK_DAY.id, groupCode), pack_version: "pv-a", entries: [] });
      }) as unknown as typeof global.fetch;

      window.history.replaceState({}, "", `/guess?day=${PACK_DAY.id}&group=${groupCode}`);
      await act(async () => {
        root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupCode} />);
      });
      await flushUi(8);
      const addBtn = host.querySelector('[data-testid="add-my-game-btn"]') as HTMLButtonElement | null;
      expect(addBtn).not.toBeNull();
      await act(async () => {
        addBtn!.click();
      });
      await flushUi(10);
      expect(postedNicks).toEqual(["Avery"]);
      expect(host.querySelector('[data-testid="save-error"]')).toBeNull();
      const saved = loadGame(PACK_DAY);
      expect(saved?.joinedGroups ?? []).toContain(groupCode);
      expect(saved?.groupEntries?.[groupCode]?.playerEntryIds).toEqual({
        maya: 971,
        devon: 972,
        avery: 973,
      });
    } finally {
      nowSpy.mockRestore();
    }
  }, 30000);

  test("MASTER_UPGRADE_HIDDEN_ROW_RENAME_PRESERVES_PRIMARY: player 2 rename never hijacks boardEntryId from player 1", async () => {
    const fixedNow = Date.parse(`${PACK_DAY.id}T12:00:00Z`);
    const nowSpy = jest.spyOn(Date, "now").mockReturnValue(fixedNow);
    try {
      const groupCode = "GRP-MAST-REN";
      const p1 = makeCompletedEntry(PACK_DAY, "Maya");
      const p2 = makeCompletedEntry(PACK_DAY, "Devon");
      const p3 = makeCompletedEntry(PACK_DAY, "Avery");
      p1.guesses = p1.guesses.map((g, i) => (i === 0 ? (typeof g === "number" ? (g === 0 ? 1 : 0) : 1) : g));
      const p1Ans = p1.guesses.map((g) => (typeof g === "number" ? g : 0));
      const p2Ans = p2.guesses.map((g) => (typeof g === "number" ? g : 0));
      const times = PACK_DAY.steps.map(() => 5);
      const postedNicks: string[] = [];

      window.localStorage.clear();
      saveBetCheckAnswer("no");
      // Master c1d88bb95b format: no playerEntryIds map; receipts on here[] and boardEntryId/boardNickname.
      saveGame({
        packId: PACK_DAY.id,
        packVersion: "pv-a",
        groupCode,
        joinedGroups: [groupCode],
        boardNickname: "Maya",
        boardEntryId: 981,
        boardEntryKey: "key-981",
        phase: "results",
        index: PACK_DAY.cards.length - 1,
        turn: 0,
        here: [
          { ...p1, entryId: 981 },
          { ...p2, entryId: 982 },
          { ...p3, entryId: 982 },
        ],
        link: [],
      });
      mockAuthState = {
        ...mockAuthState,
        isAuthenticated: false,
        isLoading: false,
        user: null,
        getToken: jest.fn(async () => null),
      };
      global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = typeof input === "string" ? input : input.toString();
        if (url.includes(`/groups/${groupCode}/entries`) && init?.method === "POST") {
          const body = JSON.parse(String(init.body || "{}")) as { nickname: string };
          postedNicks.push(body.nickname);
          if (body.nickname === "Devon") {
            return mockJsonResponse(409, { detail: "That name is already on this board.", reason: "nickname_refused" });
          }
          // Replacement name gets fresh 201 (984); player 3 gets 200 reusing 984.
          return mockJsonResponse(body.nickname === "Devon B" ? 201 : 200, {
            group_code: groupCode,
            day: PACK_DAY.id,
            pack_version: "pv-a",
            entry_id: 984,
            ...(body.nickname === "Devon B" ? { entry_key: "key-984" } : {}),
            entries: [
              {
                entry_id: 981,
                nickname: "Maya",
                answers: p1Ans,
                step_times: times,
                points: totalPoints(PACK_DAY, p1),
                step_points: PACK_DAY.steps.map((_, s) => stepScore(PACK_DAY, p1, s).points),
                total_time_seconds: 15,
              },
              {
                entry_id: 984,
                nickname: "Devon B",
                answers: p2Ans,
                step_times: times,
                points: totalPoints(PACK_DAY, p2),
                step_points: PACK_DAY.steps.map((_, s) => stepScore(PACK_DAY, p2, s).points),
                total_time_seconds: 15,
              },
            ],
          });
        }
        // Group read simulates player 2's old row (982) hidden: returns only player 1 (981).
        return mockJsonResponse(200, {
          ...makeBoard(PACK_DAY.id, groupCode),
          pack_version: "pv-a",
          entries: [
            {
              entry_id: 981,
              nickname: "Maya",
              answers: p1Ans,
              step_times: times,
              points: totalPoints(PACK_DAY, p1),
              step_points: PACK_DAY.steps.map((_, s) => stepScore(PACK_DAY, p1, s).points),
              total_time_seconds: 15,
            },
          ],
        });
      }) as unknown as typeof global.fetch;

      window.history.replaceState({}, "", `/guess?day=${PACK_DAY.id}&group=${groupCode}`);
      await act(async () => {
        root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupCode} />);
      });
      await flushUi(8);
      const addBtn = host.querySelector('[data-testid="add-my-game-btn"]') as HTMLButtonElement | null;
      expect(addBtn).not.toBeNull();
      await act(async () => {
        addBtn!.click();
      });
      await flushUi(8);
      // Player 2 got 409; rename to "Devon B" and retry.
      const renameInput = host.querySelector('[data-testid="conflict-name-input"]') as HTMLInputElement | null;
      expect(renameInput).not.toBeNull();
      await act(async () => {
        const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value")?.set;
        setter?.call(renameInput!, "Devon B");
        renameInput!.dispatchEvent(new Event("input", { bubbles: true }));
        renameInput!.dispatchEvent(new Event("change", { bubbles: true }));
      });
      await flushUi(4);
      const retryBtn = host.querySelector('[data-testid="conflict-save-button"]') as HTMLButtonElement | null;
      expect(retryBtn).not.toBeNull();
      await act(async () => {
        retryBtn!.click();
      });
      await flushUi(10);

      expect(postedNicks).toEqual(["Devon", "Devon B", "Avery"]);
      const saved = loadGame(PACK_DAY);
      expect(saved?.boardEntryId).toBe(981);
      expect(saved?.boardNickname).toBe("Maya");
      expect(saved?.groupEntries?.[groupCode]?.entryId).toBe(981);
      expect(saved?.groupEntries?.[groupCode]?.nickname).toBe("Maya");
      expect(saved?.groupEntries?.[groupCode]?.playerEntryIds?.maya).toBe(981);
      expect(saved?.groupEntries?.[groupCode]?.playerEntryIds?.["devon b"]).toBe(984);
      expect(saved?.groupEntries?.[groupCode]?.playerEntryIds?.avery).toBeUndefined();
      expect(saved?.joinedGroups ?? []).not.toContain(groupCode);
    } finally {
      nowSpy.mockRestore();
    }
  }, 30000);

  test("ADD_HIDDEN_DURING_CONFLICT_AND_REOPEN_PRESERVES_PRIMARY: player 2 conflict never falls back to You or lets Add overwrite player 1", async () => {
    const fixedNow = Date.parse(`${PACK_DAY.id}T12:00:00Z`);
    const nowSpy = jest.spyOn(Date, "now").mockReturnValue(fixedNow);
    try {
      const groupCode = "GRP-CONFLICT-GUARD";
      const p1 = makeCompletedEntry(PACK_DAY, "Maya");
      const p2 = makeCompletedEntry(PACK_DAY, "Devon");
      p1.guesses = p1.guesses.map((g, i) => (i === 0 ? (typeof g === "number" ? (g === 0 ? 1 : 0) : 1) : g));
      const p1Ans = p1.guesses.map((g) => (typeof g === "number" ? g : 0));
      const p2Ans = p2.guesses.map((g) => (typeof g === "number" ? g : 0));
      const times = PACK_DAY.steps.map(() => 5);
      const postedNicks: string[] = [];

      window.localStorage.clear();
      saveBetCheckAnswer("no");
      saveGame({
        packId: PACK_DAY.id,
        packVersion: "pv-a",
        phase: "results",
        index: PACK_DAY.cards.length - 1,
        turn: 0,
        here: [p1, p2],
        link: [],
      });
      mockAuthState = {
        ...mockAuthState,
        isAuthenticated: false,
        isLoading: false,
        user: null,
        getToken: jest.fn(async () => null),
      };
      global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = typeof input === "string" ? input : input.toString();
        if (url.includes(`/groups/${groupCode}/entries`) && init?.method === "POST") {
          const body = JSON.parse(String(init.body || "{}")) as { nickname: string };
          postedNicks.push(body.nickname);
          if (body.nickname === "Maya") {
            return mockJsonResponse(201, {
              group_code: groupCode,
              day: PACK_DAY.id,
              pack_version: "pv-a",
              entry_id: 991,
              entry_key: "key-991",
              entries: [
                {
                  entry_id: 991,
                  nickname: "Maya",
                  answers: p1Ans,
                  step_times: times,
                  points: totalPoints(PACK_DAY, p1),
                  step_points: PACK_DAY.steps.map((_, s) => stepScore(PACK_DAY, p1, s).points),
                  total_time_seconds: 15,
                },
              ],
            });
          }
          if (body.nickname === "Devon") {
            return mockJsonResponse(409, { detail: "That name is already on this board.", reason: "nickname_refused" });
          }
          return mockJsonResponse(201, {
            group_code: groupCode,
            day: PACK_DAY.id,
            pack_version: "pv-a",
            entry_id: 992,
            entry_key: "key-992",
            entries: [
              {
                entry_id: 991,
                nickname: "Maya",
                answers: p1Ans,
                step_times: times,
                points: totalPoints(PACK_DAY, p1),
                step_points: PACK_DAY.steps.map((_, s) => stepScore(PACK_DAY, p1, s).points),
                total_time_seconds: 15,
              },
              {
                entry_id: 992,
                nickname: body.nickname,
                answers: p2Ans,
                step_times: times,
                points: totalPoints(PACK_DAY, p2),
                step_points: PACK_DAY.steps.map((_, s) => stepScore(PACK_DAY, p2, s).points),
                total_time_seconds: 15,
              },
            ],
          });
        }
        return mockJsonResponse(200, { ...makeBoard(PACK_DAY.id, groupCode), pack_version: "pv-a", entries: [] });
      }) as unknown as typeof global.fetch;

      window.history.replaceState({}, "", `/guess?day=${PACK_DAY.id}&group=${groupCode}`);
      await act(async () => {
        root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupCode} />);
      });
      await flushUi(8);
      const addBtn = host.querySelector('[data-testid="add-my-game-btn"]') as HTMLButtonElement | null;
      expect(addBtn).not.toBeNull();
      await act(async () => {
        addBtn!.click();
      });
      await flushUi(8);

      // During conflict, Add must be hidden and player 2 must keep its name (never fall back to "You").
      expect(host.querySelector('[data-testid="add-my-game-btn"]')).toBeNull();
      expect(host.querySelector('[data-testid="conflict-name-input"]')).not.toBeNull();
      const midSave = loadGame(PACK_DAY);
      expect(midSave?.here[1]?.name).toBe("Devon");
      expect(midSave?.boardEntryId).toBe(991);
      expect(midSave?.boardNickname).toBe("Maya");

      // Cold reopen after 409 must keep the conflict active without Add and without overwriting player 1.
      await act(async () => {
        root.unmount();
      });
      root = createRoot(host);
      await act(async () => {
        root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupCode} />);
      });
      await flushUi(8);
      expect(host.querySelector('[data-testid="add-my-game-btn"]')).toBeNull();
      expect(host.querySelector('[data-testid="conflict-name-input"]')).not.toBeNull();
      expect(postedNicks).toEqual(["Maya", "Devon"]);
      const afterReopen = loadGame(PACK_DAY);
      expect(afterReopen?.boardEntryId).toBe(991);
      expect(afterReopen?.boardNickname).toBe("Maya");
      expect(afterReopen?.groupEntries?.[groupCode]?.entryId).toBe(991);
    } finally {
      nowSpy.mockRestore();
    }
  }, 30000);

  test("ACCOUNT_SWITCH_DURING_CONFLICT_SHOWS_ADD_FOR_NEW_ACCOUNT: arriving account sees Add instead of guest's stale refusal", async () => {
    const fixedNow = Date.parse(`${PACK_DAY.id}T12:00:00Z`);
    const nowSpy = jest.spyOn(Date, "now").mockReturnValue(fixedNow);
    try {
      const groupCode = "GRP-SW-CONFLICT";
      const otherGroup = "GRP-ACC2-OTHER";
      const p1 = makeCompletedEntry(PACK_DAY, "Maya");
      const p2 = makeCompletedEntry(PACK_DAY, "Devon");
      const acc2 = makeCompletedEntry(PACK_DAY, "You");
      acc2.guesses = acc2.guesses.map((g, i) => (i === 0 ? (typeof g === "number" ? (g === 0 ? 1 : 0) : 1) : g));
      const p1Ans = p1.guesses.map((g) => (typeof g === "number" ? g : 0));
      const acc2Ans = acc2.guesses.map((g) => (typeof g === "number" ? g : 0));
      const times = PACK_DAY.steps.map(() => 5);
      const posted: Array<{ auth: string | null; nick: string }> = [];

      window.localStorage.clear();
      saveBetCheckAnswer("no");
      saveGame({
        packId: PACK_DAY.id,
        packVersion: "pv-a",
        phase: "results",
        index: PACK_DAY.cards.length - 1,
        turn: 0,
        here: [p1, p2],
        link: [],
      });
      mockAuthState = {
        ...mockAuthState,
        isAuthenticated: false,
        isLoading: false,
        user: null,
        getToken: jest.fn(async () => null),
      };
      global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = typeof input === "string" ? input : input.toString();
        const headers = new Headers(init?.headers);
        const auth = headers.get("Authorization");
        if (url.includes("/api/guess/me/games")) {
          if (auth === "Bearer tok-acc2") {
            const syncPayload = buildDailySyncPayload(PACK_DAY, acc2, {
              editionCode: PACK_DAY.code,
              packVersion: "pv-a",
              source: "live",
              groupCode: otherGroup,
              boardEntryId: 771,
            });
            return mockJsonResponse(200, {
              day_pt: PACK_DAY.id,
              daily_played: true,
              daily_game: {
                id: 77,
                game_kind: "daily",
                day_pt: PACK_DAY.id,
                client_game_id: `web-daily-${PACK_DAY.id}`,
                edition_code: PACK_DAY.code,
                board_entry_id: 771,
                score: syncPayload.score,
                correct_count: syncPayload.correct_count,
                cards_count: syncPayload.cards_count,
                avg_miss: syncPayload.avg_miss,
                step_times: syncPayload.step_times,
                meta_json: { ...syncPayload.meta_json, group_code: otherGroup },
                completed_at: "2020-05-12T12:00:00Z",
                answers: syncPayload.answers,
              },
              games: [],
              daily_days_played: 1,
              daily_streak: 1,
            });
          }
          return mockJsonResponse(404, { detail: "Not found" });
        }
        if (url.includes(`/groups/${groupCode}/entries`) && init?.method === "POST") {
          const body = JSON.parse(String(init.body || "{}")) as { nickname: string };
          posted.push({ auth, nick: body.nickname });
          if (!auth && body.nickname === "Maya") {
            return mockJsonResponse(201, {
              group_code: groupCode,
              day: PACK_DAY.id,
              pack_version: "pv-a",
              entry_id: 991,
              entry_key: "key-991",
              entries: [
                {
                  entry_id: 991,
                  nickname: "Maya",
                  answers: p1Ans,
                  step_times: times,
                  points: totalPoints(PACK_DAY, p1),
                  step_points: PACK_DAY.steps.map((_, s) => stepScore(PACK_DAY, p1, s).points),
                  total_time_seconds: 15,
                },
              ],
            });
          }
          if (!auth && body.nickname === "Devon") {
            return mockJsonResponse(409, { detail: "That name is already on this board.", reason: "nickname_refused" });
          }
          return mockJsonResponse(201, {
            group_code: groupCode,
            day: PACK_DAY.id,
            pack_version: "pv-a",
            entry_id: 881,
            entry_key: "key-881",
            entries: [
              {
                entry_id: 881,
                nickname: body.nickname,
                answers: acc2Ans,
                step_times: times,
                points: totalPoints(PACK_DAY, acc2),
                step_points: PACK_DAY.steps.map((_, s) => stepScore(PACK_DAY, acc2, s).points),
                total_time_seconds: 15,
              },
            ],
          });
        }
        return mockJsonResponse(200, { ...makeBoard(PACK_DAY.id, groupCode), pack_version: "pv-a", entries: [] });
      }) as unknown as typeof global.fetch;

      window.history.replaceState({}, "", `/guess?day=${PACK_DAY.id}&group=${groupCode}`);
      await act(async () => {
        root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupCode} />);
      });
      await flushUi(8);
      await act(async () => {
        (host.querySelector('[data-testid="add-my-game-btn"]') as HTMLButtonElement).click();
      });
      await flushUi(8);
      expect(host.querySelector('[data-testid="conflict-name-input"]')).not.toBeNull();
      expect(host.querySelector('[data-testid="add-my-game-btn"]')).toBeNull();

      // Switch to signed-in account 2 with a distinct solo result in another group.
      mockAuthState = {
        ...mockAuthState,
        isAuthenticated: true,
        isLoading: false,
        user: { uid: "acc-2", email: "acc2@example.com", displayName: "Jordan" },
        getToken: jest.fn(async () => "tok-acc2"),
      };
      await act(async () => {
        root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupCode} />);
      });
      await flushUi(10);
      expect(host.querySelector('[data-testid="conflict-name-input"]')).toBeNull();
      expect(host.querySelector('[data-testid="add-my-game-btn"]')).not.toBeNull();

      // Cold reopen as account 2 keeps Add visible and conflict absent.
      await act(async () => {
        root.unmount();
      });
      root = createRoot(host);
      await act(async () => {
        root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupCode} />);
      });
      await flushUi(10);
      expect(host.querySelector('[data-testid="conflict-name-input"]')).toBeNull();
      expect(host.querySelector('[data-testid="add-my-game-btn"]')).not.toBeNull();
    } finally {
      nowSpy.mockRestore();
    }
  }, 30000);

  test("REFUSED_OWNER_UID_PERSISTS_AND_NO_CROSS_ACCOUNT_AUTOSAVE_OR_LATE_GUEST_409: preserves ownerUid in storage, blocks autosave during switch, discards late guest 409, and restores A conflict on return", async () => {
    const fixedNow = Date.parse(`${PACK_DAY.id}T12:00:00Z`);
    const nowSpy = jest.spyOn(Date, "now").mockReturnValue(fixedNow);
    try {
      const groupCode = "GRP-ISO-SWITCH";
      const p1 = makeCompletedEntry(PACK_DAY, "Maya");
      const p2 = makeCompletedEntry(PACK_DAY, "Devon");
      const accB = makeCompletedEntry(PACK_DAY, "You");
      accB.guesses = accB.guesses.map((g, i) => (i === 0 ? (typeof g === "number" ? (g === 0 ? 1 : 0) : 1) : g));
      const p1Ans = p1.guesses.map((g) => (typeof g === "number" ? g : 0));
      const times = PACK_DAY.steps.map(() => 5);

      // 1. Storage round-trip preserves refusedBoardName.ownerUid (both string and null).
      window.localStorage.clear();
      saveGame({
        packId: PACK_DAY.id,
        packVersion: "pv-a",
        phase: "results",
        index: PACK_DAY.cards.length - 1,
        turn: 0,
        here: [p1, p2],
        link: [],
        refusedBoardName: { groupCode, name: "Devon", error: "Taken", ownerUid: "acc-a" },
      });
      expect(loadGame(PACK_DAY)?.refusedBoardName?.ownerUid).toBe("acc-a");
      saveGame({
        packId: PACK_DAY.id,
        packVersion: "pv-a",
        phase: "results",
        index: PACK_DAY.cards.length - 1,
        turn: 0,
        here: [p1, p2],
        link: [],
        refusedBoardName: { groupCode, name: "Devon", error: "Taken", ownerUid: null },
      });
      expect(loadGame(PACK_DAY)?.refusedBoardName?.ownerUid).toBeNull();

      // 2. Guest Add 201 + held 2nd 409 -> switch to B (completed solo game) -> zero autosaves while held, late 409 discarded.
      window.localStorage.clear();
      saveBetCheckAnswer("no");
      saveGame({
        packId: PACK_DAY.id,
        packVersion: "pv-a",
        phase: "results",
        index: PACK_DAY.cards.length - 1,
        turn: 0,
        here: [p1, p2],
        link: [],
      });
      mockAuthState = {
        ...mockAuthState,
        isAuthenticated: false,
        isLoading: false,
        user: null,
        getToken: jest.fn(async () => null),
      };
      let rejectGuestSecond!: (res: Response) => void;
      let resolveAccBGet!: (res: Response) => void;
      const autoSavePostsForB: string[] = [];
      global.fetch = jest.fn((input: RequestInfo | URL, init?: RequestInit) => {
        const url = typeof input === "string" ? input : input.toString();
        const auth = new Headers(init?.headers).get("Authorization");
        if (url.includes("/api/guess/me/games") && init?.method === "POST") {
          autoSavePostsForB.push(`${auth ?? "guest"}:${String(init.body || "")}`);
          return Promise.resolve(mockJsonResponse(201, { saved: true }));
        }
        if (url.includes("/api/guess/me/games") && auth === "Bearer tok-b") {
          return new Promise<Response>((resolve) => {
            resolveAccBGet = resolve;
          });
        }
        if (url.includes(`/groups/${groupCode}/entries`) && init?.method === "POST") {
          const body = JSON.parse(String(init.body || "{}")) as { nickname: string };
          if (body.nickname === "Maya") {
            return Promise.resolve(
              mockJsonResponse(201, {
                group_code: groupCode,
                day: PACK_DAY.id,
                pack_version: "pv-a",
                entry_id: 951,
                entry_key: "key-951",
                entries: [
                  {
                    entry_id: 951,
                    nickname: "Maya",
                    answers: p1Ans,
                    step_times: times,
                    points: totalPoints(PACK_DAY, p1),
                    step_points: PACK_DAY.steps.map((_, s) => stepScore(PACK_DAY, p1, s).points),
                    total_time_seconds: 15,
                  },
                ],
              }),
            );
          }
          return new Promise<Response>((resolve) => {
            rejectGuestSecond = resolve;
          });
        }
        return Promise.resolve(mockJsonResponse(200, { ...makeBoard(PACK_DAY.id, groupCode), pack_version: "pv-a", entries: [] }));
      }) as unknown as typeof global.fetch;

      window.history.replaceState({}, "", `/guess?day=${PACK_DAY.id}&group=${groupCode}`);
      await act(async () => {
        root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupCode} />);
      });
      await flushUi(6);
      await act(async () => {
        (host.querySelector('[data-testid="add-my-game-btn"]') as HTMLButtonElement).click();
      });
      await flushUi(4);
      expect(rejectGuestSecond).toBeDefined();

      // Switch to B while B's account GET is held: ZERO autosave POSTs for B!
      mockAuthState = {
        ...mockAuthState,
        isAuthenticated: true,
        isLoading: false,
        user: { uid: "acc-b", email: "b@example.com", displayName: "Jordan" },
        getToken: jest.fn(async () => "tok-b"),
      };
      await act(async () => {
        root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" initialGroupCode={groupCode} />);
      });
      await flushUi(6);
      expect(autoSavePostsForB).toHaveLength(0);

      // Resolve B's GET with B's distinct solo game, then release guest's late 409.
      const syncB = buildDailySyncPayload(PACK_DAY, accB, {
        editionCode: PACK_DAY.code,
        packVersion: "pv-a",
        source: "live",
        groupCode: "GRP-B-OTHER",
        boardEntryId: 772,
      });
      await act(async () => {
        resolveAccBGet(
          mockJsonResponse(200, {
            day_pt: PACK_DAY.id,
            daily_played: true,
            daily_game: {
              id: 78,
              game_kind: "daily",
              day_pt: PACK_DAY.id,
              client_game_id: `web-daily-${PACK_DAY.id}`,
              edition_code: PACK_DAY.code,
              board_entry_id: 772,
              score: syncB.score,
              correct_count: syncB.correct_count,
              cards_count: syncB.cards_count,
              avg_miss: syncB.avg_miss,
              step_times: syncB.step_times,
              meta_json: { ...syncB.meta_json, group_code: "GRP-B-OTHER" },
              completed_at: "2020-05-12T12:00:00Z",
              answers: syncB.answers,
            },
            games: [],
            daily_days_played: 1,
            daily_streak: 1,
          }),
        );
      });
      await flushUi(8);
      await act(async () => {
        rejectGuestSecond(mockJsonResponse(409, { detail: "That name is already on this board.", reason: "nickname_refused" }));
      });
      await flushUi(8);
      // Late guest 409 must be discarded: no conflict input for B, Add stays visible for B.
      expect(host.querySelector('[data-testid="conflict-name-input"]')).toBeNull();
      expect(host.querySelector('[data-testid="add-my-game-btn"]')).not.toBeNull();
      // Any autosave for B must carry B's own answers, never Maya's entryId 951.
      for (const post of autoSavePostsForB) {
        expect(post).not.toContain("951");
      }
    } finally {
      nowSpy.mockRestore();
    }
  }, 30000);

  test("GUEST_CARRY_CLAIMS_OWNER_SO_EMPTY_ACCOUNT_B_NEVER_INHERITS: first transfer claims ownership across sign-out and cold reopen", async () => {
    const fixedNow = Date.parse(`${PACK_DAY.id}T12:00:00Z`);
    const nowSpy = jest.spyOn(Date, "now").mockReturnValue(fixedNow);
    try {
      const groupCode = "GRP-CARRY-CLAIM";
      const guestEntry = makeCompletedEntry(PACK_DAY, "You");
      const guestAns = guestEntry.guesses.map((g) => (typeof g === "number" ? g : 0));
      const times = PACK_DAY.steps.map(() => 5);
      const carryInCalls: string[] = [];
      const savePosts: string[] = [];

      window.localStorage.clear();
      saveBetCheckAnswer("no");
      saveGame({
        packId: PACK_DAY.id,
        packVersion: "pv-a",
        groupCode,
        joinedGroups: [groupCode],
        groupEntries: {
          [groupCode]: { entryId: 801, entryKey: "key-801", nickname: "Player 8011", answers: guestAns },
        },
        boardNickname: "Player 8011",
        boardEntryId: 801,
        boardEntryKey: "key-801",
        phase: "results",
        index: PACK_DAY.cards.length - 1,
        turn: 0,
        here: [{ ...guestEntry, entryId: 801 }],
        link: [],
      });
      // Step 2: sign into empty account A and let carry-in succeed.
      mockAuthState = {
        ...mockAuthState,
        isAuthenticated: true,
        isLoading: false,
        user: { uid: "acc-a-claim", email: "a@example.com", displayName: "Maya" },
        getToken: jest.fn(async () => "tok-a-claim"),
      };
      global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = typeof input === "string" ? input : input.toString();
        const auth = new Headers(init?.headers).get("Authorization");
        if (url.includes("/api/guess/me/games/carry-in") && init?.method === "POST") {
          carryInCalls.push(auth ?? "guest");
          return mockJsonResponse(200, { results: [{ status: "saved" }] });
        }
        if (url.includes("/api/guess/me/games") && init?.method === "POST") {
          savePosts.push(auth ?? "guest");
          return mockJsonResponse(201, { saved: true });
        }
        if (url.includes("/api/guess/me/games")) {
          return mockJsonResponse(200, {
            day_pt: PACK_DAY.id,
            daily_played: false,
            daily_game: null,
            games: [],
            daily_days_played: 0,
            daily_streak: 0,
          });
        }
        return mockJsonResponse(200, { ...makeBoard(PACK_DAY.id, groupCode), pack_version: "pv-a", entries: [] });
      }) as unknown as typeof global.fetch;

      window.history.replaceState({}, "", `/guess?day=${PACK_DAY.id}`);
      await act(async () => {
        root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" />);
      });
      await flushUi(10);
      expect(carryInCalls).toEqual(["Bearer tok-a-claim"]);
      expect(loadGame(PACK_DAY)?.resultOwnerUid).toBe("acc-a-claim");
      expect(loadGame(PACK_DAY)?.groupEntries?.[groupCode]?.ownerUid).toBe("acc-a-claim");

      // Step 3: sign out fully, cold reopen bare /guess as guest, then sign into empty account B.
      await act(async () => {
        root.unmount();
      });
      root = createRoot(host);
      mockAuthState = {
        ...mockAuthState,
        isAuthenticated: false,
        isLoading: false,
        user: null,
        getToken: jest.fn(async () => null),
      };
      await act(async () => {
        root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" />);
      });
      await flushUi(6);

      mockAuthState = {
        ...mockAuthState,
        isAuthenticated: true,
        isLoading: false,
        user: { uid: "acc-b-empty", email: "b@example.com", displayName: "Devon" },
        getToken: jest.fn(async () => "tok-b-empty"),
      };
      await act(async () => {
        root.render(<ChanceGame pack={PACK_DAY} packVersion="pv-a" />);
      });
      await flushUi(10);

      // Expected B to stay empty: NO carry-in or save POST sent for B!
      expect(carryInCalls).toEqual(["Bearer tok-a-claim"]);
      expect(savePosts).not.toContain("Bearer tok-b-empty");
      expect(host.querySelector('[data-testid="results-hero-summary"]')).toBeNull();
      expect(times.length).toBe(PACK_DAY.steps.length);
    } finally {
      nowSpy.mockRestore();
    }
  }, 30000);
});
