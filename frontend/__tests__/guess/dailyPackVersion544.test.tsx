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

import ChanceGame from "@/app/guess/ChanceGame";
import {
  DAILY_PACK_CHANGED_COPY,
  GuessApiError,
  readErrorInfo,
  readerSafeBoardError,
  submitGroupEntry,
} from "@/lib/guess/api";
import { emptyEntry, fullGuess } from "@/lib/guess/engine";
import { GUESS_PACK } from "@/lib/guess/pack";
import {
  loadGame,
  loadLastPlayerName,
  saveBetCheckAnswer,
  saveGame,
  saveLastPlayerName,
} from "@/lib/guess/storage";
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
          packVersion="pv-newer-2"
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
        <ChanceGame pack={PACK_DAY} packVersion="pv-newer-9" initialGroupCode={groupCode} />,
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
    saveGame({
      packId: PACK_DAY.id,
      packVersion: "pv-col-1",
      phase: "results",
      index: PACK_DAY.cards.length - 1,
      turn: 0,
      here: [makeCompletedEntry(PACK_DAY, "You")],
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
          entry_id: 77,
          entries: [
            {
              entry_id: 77,
              nickname: "Player 9999",
              answers: PACK_DAY.cards.map(() => 0),
              step_times: PACK_DAY.steps.map(() => 5),
              points: 0,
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
});
