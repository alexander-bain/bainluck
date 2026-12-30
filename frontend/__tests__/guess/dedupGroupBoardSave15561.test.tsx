/** @jest-environment jsdom */
/**
 * #15561: A finished unnamed Daily game must save at most once per group from
 * one device across reloads and group-link arrivals, and must never replace
 * a held entry key with nothing.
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
import { GUESS_PACK } from "@/lib/guess/pack";
import { loadGame, saveBetCheckAnswer } from "@/lib/guess/storage";
import type { GamePack } from "@/lib/guess/types";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const DAY_ONE: GamePack = { ...GUESS_PACK, id: "2026-12-04", code: "p145" };

function mockJsonResponse(status: number, body: unknown): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
  } as unknown as Response;
}

async function flushUi(rounds = 4): Promise<void> {
  for (let i = 0; i < rounds; i += 1) {
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
  }
}

async function finishAllCardsAsCurrentPlayer(host: HTMLDivElement, pack: GamePack): Promise<void> {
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

interface ServerRow {
  day: string;
  entry_id: number;
  nickname: string;
  answers: number[];
  step_times: number[];
  points: number;
  step_points: number[];
  total_time_seconds: number;
}

describe("#15561 — finished unnamed game saves once per group across reloads and group-link arrivals", () => {
  let host: HTMLDivElement;
  let root: Root | null = null;
  let groups: Record<string, ServerRow[]> = {};
  let nextEntryId = 100;
  let omitEntryKeyOnPost = false;
  let fetchCalls: { method: string; url: string; body: Record<string, unknown> | null }[] = [];

  beforeEach(() => {
    jest.useFakeTimers({ now: new Date("2026-12-04T20:00:00Z") });
    localStorage.clear();
    saveBetCheckAnswer("no");
    groups = {};
    nextEntryId = 100;
    omitEntryKeyOnPost = false;
    fetchCalls = [];
    window.history.replaceState({}, "", "/guess");
    window.scrollTo = jest.fn();
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: { writeText: jest.fn(async () => {}) },
    });

    host = document.createElement("div");
    document.body.appendChild(host);
    root = createRoot(host);

    global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input instanceof URL ? input.toString() : input.url;
      const method = (init?.method ?? "GET").toUpperCase();
      const body = init?.body && typeof init.body === "string" ? (JSON.parse(init.body) as Record<string, unknown>) : null;
      fetchCalls.push({ method, url, body });

      const groupMatch = url.match(/\/api\/guess\/groups\/([^/?#]+)(?:\/entries(?:\/(\d+))?)?/);
      if (groupMatch) {
        const code = decodeURIComponent(groupMatch[1]);
        const entryIdParam = groupMatch[2] ? Number(groupMatch[2]) : null;

        if (method === "GET") {
          const rows = groups[code] ?? [];
          return mockJsonResponse(200, {
            day: DAY_ONE.id,
            group_code: code,
            steps: DAY_ONE.steps.map((s) => ({ name: s.name })),
            entries: rows,
          });
        }

        if (method === "POST" && url.includes("/entries")) {
          const rows = (groups[code] ??= []);
          const nick = String(body?.nickname ?? "");
          const existing = rows.find((r) => r.nickname.toLowerCase() === nick.toLowerCase());
          if (existing) {
            return mockJsonResponse(409, { detail: "That nickname already finished in this group today." });
          }
          nextEntryId += 1;
          const row: ServerRow = {
            day: DAY_ONE.id,
            entry_id: nextEntryId,
            nickname: nick,
            answers: Array.isArray(body?.answers) ? (body?.answers as number[]) : [],
            step_times: Array.isArray(body?.step_times) ? (body?.step_times as number[]) : [3, 3, 3],
            points: 200,
            step_points: [50, 70, 80],
            total_time_seconds: 9,
          };
          rows.push(row);
          return mockJsonResponse(201, {
            day: DAY_ONE.id,
            group_code: code,
            steps: DAY_ONE.steps.map((s) => ({ name: s.name })),
            entries: [...rows],
            entry_id: row.entry_id,
            ...(omitEntryKeyOnPost ? {} : { entry_key: `key-${row.entry_id}` }),
          });
        }

        if (method === "PATCH" && entryIdParam) {
          const rows = groups[code] ?? [];
          const row = rows.find((r) => r.entry_id === entryIdParam);
          if (!row) return mockJsonResponse(404, { detail: "Not found" });
          row.nickname = String(body?.nickname ?? row.nickname);
          return mockJsonResponse(200, {
            day: DAY_ONE.id,
            group_code: code,
            steps: DAY_ONE.steps.map((s) => ({ name: s.name })),
            entries: [...rows],
            entry_id: row.entry_id,
          });
        }
      }

      if (url.includes("/api/guess/public-board")) {
        const all = Object.values(groups).flat();
        return mockJsonResponse(200, {
          day: DAY_ONE.id,
          steps: DAY_ONE.steps.map((s) => ({ name: s.name })),
          total_count: all.length,
          page: 1,
          page_size: 20,
          total_pages: 1,
          entries: all.map((row, idx) => ({
            entry_id: row.entry_id,
            rank: idx + 1,
            nickname: row.nickname,
            points: row.points,
            step_points: row.step_points,
            step_labels: ["3/5", "3/5", "80"],
            total_time_seconds: row.total_time_seconds,
          })),
          me: null,
        });
      }

      return mockJsonResponse(200, { entries: [] });
    }) as unknown as typeof fetch;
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
  });

  it("five reloads and one arrival by a group link create exactly one entry when finished unnamed without a key", async () => {
    omitEntryKeyOnPost = true;

    await act(async () => {
      root?.render(<ChanceGame pack={DAY_ONE} autoStartFromDoor={true} />);
    });
    await flushUi(6);

    await finishAllCardsAsCurrentPlayer(host, DAY_ONE);
    await flushUi(8);

    const groupMatch = window.location.search.match(/[?&]group=([A-Za-z0-9]+)/);
    const groupCode = groupMatch ? groupMatch[1] : (loadGame(DAY_ONE)?.groupCode ?? null);
    expect(groupCode).not.toBeNull();
    expect(groups[groupCode!]).toHaveLength(1);

    // Reload the result page five times.
    for (let reload = 1; reload <= 5; reload += 1) {
      await act(async () => {
        root?.unmount();
      });
      root = createRoot(host);
      await act(async () => {
        root?.render(<ChanceGame pack={DAY_ONE} initialGroupCode={groupCode} />);
      });
      await flushUi(8);
    }

    // Arrive again via a group link carrying sender metadata on the URL.
    window.history.replaceState({}, "", `/guess?group=${groupCode}&n=Maya`);
    await act(async () => {
      root?.unmount();
    });
    root = createRoot(host);
    await act(async () => {
      root?.render(<ChanceGame pack={DAY_ONE} initialGroupCode={groupCode} />);
    });
    await flushUi(8);

    const postCalls = fetchCalls.filter((c) => c.method === "POST" && c.url.includes(`/api/guess/groups/${groupCode}/entries`));
    expect(postCalls).toHaveLength(1);
    expect(groups[groupCode!]).toHaveLength(1);
  });

  it("never replaces a held entry key with nothing when a follow-up response omits entry_key", async () => {
    await act(async () => {
      root?.render(<ChanceGame pack={DAY_ONE} autoStartFromDoor={true} />);
    });
    await flushUi(6);

    await finishAllCardsAsCurrentPlayer(host, DAY_ONE);
    await flushUi(8);

    const groupCode = window.location.search.match(/[?&]group=([A-Za-z0-9]+)/)?.[1] ?? loadGame(DAY_ONE)?.groupCode ?? "";
    expect(groupCode).toBeTruthy();
    const initialSaved = loadGame(DAY_ONE);
    const heldKey = initialSaved?.boardEntryKey;
    expect(heldKey).toBe("key-101");

    // Simulate a later server response without entry_key (e.g. idempotent retry on another group or reload without key).
    omitEntryKeyOnPost = true;
    // Open a friend's second group link with Maya already on it, click Add my game once, and verify the first group's key and entry are preserved and each group has 1 entry.
    groups["friendgrp2"] = [
      {
        day: DAY_ONE.id,
        entry_id: 50,
        nickname: "Maya",
        answers: DAY_ONE.cards.map(() => 50),
        step_times: [3, 3, 3],
        points: 180,
        step_points: [40, 60, 80],
        total_time_seconds: 9,
      },
    ];
    window.history.replaceState({}, "", "/guess?group=friendgrp2&n=Maya");
    await act(async () => {
      root?.unmount();
    });
    root = createRoot(host);
    await act(async () => {
      root?.render(<ChanceGame pack={DAY_ONE} initialGroupCode="friendgrp2" />);
    });
    await flushUi(8);

    const addBtn = host.querySelector('[data-testid="add-my-game-btn"]') as HTMLButtonElement | null;
    expect(addBtn).not.toBeNull();
    await act(async () => {
      addBtn?.click();
    });
    await flushUi(8);

    expect(groups["friendgrp2"]).toHaveLength(2);
    // Held entry key for the first group must never be wiped to null when another group omits entry_key.
    expect(loadGame(DAY_ONE)?.groupEntries?.[groupCode]?.entryKey).toBe("key-101");

    // Returning to the original group link restores its entry and held key without posting again.
    window.history.replaceState({}, "", `/guess?group=${groupCode}`);
    await act(async () => {
      root?.unmount();
    });
    root = createRoot(host);
    await act(async () => {
      root?.render(<ChanceGame pack={DAY_ONE} initialGroupCode={groupCode} />);
    });
    await flushUi(8);

    expect(groups[groupCode]).toHaveLength(1);
    expect(groups["friendgrp2"]).toHaveLength(2);
    expect(loadGame(DAY_ONE)?.boardEntryKey).toBe("key-101");

    // Same-group replay/reload without entry_key must keep the held key and let rename succeed.
    const postCountBeforeReplay = fetchCalls.filter((c) => c.method === "POST").length;
    window.history.replaceState({}, "", `/guess?group=${groupCode}`);
    await act(async () => {
      root?.unmount();
    });
    root = createRoot(host);
    await act(async () => {
      root?.render(<ChanceGame pack={DAY_ONE} initialGroupCode={groupCode} />);
    });
    await flushUi(8);
    expect(fetchCalls.filter((c) => c.method === "POST").length).toBe(postCountBeforeReplay);
    expect(loadGame(DAY_ONE)?.boardEntryKey).toBe("key-101");
  });

  it("does not save the same finished game again on reload or group visit when the device has lost its entry key", async () => {
    await act(async () => {
      root?.render(<ChanceGame pack={DAY_ONE} autoStartFromDoor={true} />);
    });
    await flushUi(6);

    await finishAllCardsAsCurrentPlayer(host, DAY_ONE);
    await flushUi(8);

    const groupCode = window.location.search.match(/[?&]group=([A-Za-z0-9]+)/)?.[1] ?? loadGame(DAY_ONE)?.groupCode ?? "";
    expect(groupCode).toBeTruthy();
    expect(groups[groupCode]).toHaveLength(1);
    const postsAfterInitialFinish = fetchCalls.filter((c) => c.method === "POST").length;
    // One save. The other POST adds the ten-card score to the day's average, with nothing about the player.
    const urls = fetchCalls.filter((c) => c.method === "POST").map((c) => c.url);
    expect(urls.filter((url) => !url.endsWith("/api/guess/crowd"))).toEqual([
      expect.stringContaining(`/api/guess/groups/${groupCode}/entries`),
    ]);
    expect(postsAfterInitialFinish).toBe(2);

    // Strip the held key/group-entry metadata from SavedGame while keeping the finished answers (lost-key simulation).
    // Also rotate the device's default random nickname so recovery cannot depend on matching `Player NNNN`.
    const slotKey = `bainluck_guess_v1:${DAY_ONE.id}`;
    const rawSaved = JSON.parse(localStorage.getItem(slotKey) ?? "{}");
    delete rawSaved.boardEntryKey;
    delete rawSaved.boardEntryId;
    delete rawSaved.boardNickname;
    delete rawSaved.groupEntries;
    delete rawSaved.joinedGroups;
    localStorage.setItem(slotKey, JSON.stringify(rawSaved));
    localStorage.setItem("bainluck_guess_device_player_v1", "Player 9998");

    // Revisit the group URL without the key: must adopt existing row by answers+times and emit 0 new POSTs.
    window.history.replaceState({}, "", `/guess?group=${groupCode}`);
    await act(async () => {
      root?.unmount();
    });
    root = createRoot(host);
    await act(async () => {
      root?.render(<ChanceGame pack={DAY_ONE} initialGroupCode={groupCode} />);
    });
    await flushUi(8);
    expect(fetchCalls.filter((c) => c.method === "POST").length).toBe(postsAfterInitialFinish);

    // Also simulate losing groupCode from SavedGame and opening /guess directly: must not mint a new group and re-POST.
    delete rawSaved.groupCode;
    localStorage.setItem(slotKey, JSON.stringify(rawSaved));
    window.history.replaceState({}, "", "/guess");
    await act(async () => {
      root?.unmount();
    });
    root = createRoot(host);
    await act(async () => {
      root?.render(<ChanceGame pack={DAY_ONE} />);
    });
    await flushUi(8);
    expect(fetchCalls.filter((c) => c.method === "POST").length).toBe(postsAfterInitialFinish);
  });
});
