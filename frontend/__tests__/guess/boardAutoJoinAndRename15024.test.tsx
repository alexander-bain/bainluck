/** @jest-environment jsdom */
/**
 * #15024 Promise 2 (Call 184) — Test-first:
 * Browser A finishes and shares; Browser B opens the link and finishes without
 * typing a name -> auto-joins as stable "Player NNNN", sees both entries on
 * one board with A marked as the sender, still reads results as "You", then
 * renames under the board via PATCH and sees the new name once, not twice.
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
import { emptyEntry, fullGuess, totalPoints } from "@/lib/guess/engine";
import { GUESS_PACK } from "@/lib/guess/pack";
import { loadLastPlayerName, saveBetCheckAnswer, saveGame } from "@/lib/guess/storage";
import type { GamePack } from "@/lib/guess/types";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const DAY_ONE: GamePack = { ...GUESS_PACK, id: "2026-12-04", code: "p145" };
const DAY_TWO: GamePack = { ...GUESS_PACK, id: "2026-12-05", code: "p146" };

function mockJsonResponse(status: number, body: unknown): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
  } as unknown as Response;
}

async function flushUi(rounds = 4): Promise<void> {
  for (let i = 0; i < rounds; i++) {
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

describe("#15024 promise 2 — auto-board Player NNNN, sender marking, and stateless rename", () => {
  let host: HTMLDivElement;
  let root: Root | null = null;
  let groups: Record<string, ServerRow[]> = {};
  let nextEntryId = 100;
  let fetchCalls: { method: string; url: string; body: Record<string, unknown> | null }[] = [];

  beforeEach(() => {
    jest.useFakeTimers({ now: new Date("2026-12-04T20:00:00Z") });
    localStorage.clear();
    saveBetCheckAnswer("no");
    groups = {};
    nextEntryId = 100;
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

    globalThis.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = (init?.method || "GET").toUpperCase();
      const body = init?.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : null;
      fetchCalls.push({ method, url, body });

      const renameMatch = /\/api\/guess\/groups\/([^/?#]+)\/entries\/(\d+)$/.exec(url);
      if (method === "PATCH" && renameMatch && body) {
        const groupCode = decodeURIComponent(renameMatch[1]);
        const entryId = Number(renameMatch[2]);
        const list = groups[groupCode] ?? [];
        const target = list.find((e) => e.entry_id === entryId);
        if (!target) {
          return mockJsonResponse(404, { detail: "Board entry not found." });
        }
        if (body.entry_key !== `key-${entryId}`) {
          return mockJsonResponse(403, { detail: "Invalid key for this board entry." });
        }
        const nextNick = String(body.nickname ?? "").trim();
        if (
          list.some(
            (e) => e.entry_id !== entryId && e.nickname.toLowerCase() === nextNick.toLowerCase(),
          )
        ) {
          return mockJsonResponse(409, {
            detail: "That nickname already finished in this group today.",
          });
        }
        target.nickname = nextNick;
        return mockJsonResponse(200, {
          day: DAY_ONE.id,
          edition_code: DAY_ONE.code,
          group_code: groupCode,
          entry_id: entryId,
          entry_key: `key-${entryId}`,
          entries: list,
        });
      }

      const postMatch = /\/api\/guess\/groups\/([^/?#]+)\/entries$/.exec(url);
      if (method === "POST" && postMatch && body) {
        const groupCode = decodeURIComponent(postMatch[1]);
        const list = (groups[groupCode] = groups[groupCode] ?? []);
        const nick = String(body.nickname ?? "").trim();
        const existing = list.find((e) => e.nickname.toLowerCase() === nick.toLowerCase());
        if (existing) {
          return mockJsonResponse(409, {
            detail: "That nickname already finished in this group today.",
          });
        }
        nextEntryId += 1;
        const entryId = nextEntryId;
        const answers = (body.answers as number[]) ?? [];
        const row: ServerRow = {
          day: String(body.day || DAY_ONE.id),
          entry_id: entryId,
          nickname: nick,
          answers,
          step_times: (body.step_times as number[]) ?? [5, 5, 5],
          points: 240,
          step_points: [60, 80, 100],
          total_time_seconds: 15,
        };
        list.push(row);
        return mockJsonResponse(201, {
          day: String(body.day || DAY_ONE.id),
          edition_code: DAY_ONE.code,
          group_code: groupCode,
          entry_id: entryId,
          entry_key: `key-${entryId}`,
          entries: list,
        });
      }

      const getMatch = /\/api\/guess\/groups\/([^/?#]+)/.exec(url);
      if (method === "GET" && getMatch) {
        const groupCode = decodeURIComponent(getMatch[1]);
        return mockJsonResponse(200, {
          day: DAY_ONE.id,
          edition_code: DAY_ONE.code,
          group_code: groupCode,
          entries: groups[groupCode] ?? [],
        });
      }

      if (url.includes("/api/guess/board")) {
        const parsed = new URL(url);
        const queryDay = parsed.searchParams.get("day") ?? DAY_ONE.id;
        const queryEntryId = Number(parsed.searchParams.get("entry_id") ?? "0");
        const all = Object.values(groups)
          .flat()
          .filter((row) => row.day === queryDay);
        const meIdx = queryEntryId > 0 ? all.findIndex((row) => row.entry_id === queryEntryId) : -1;
        const meRow = meIdx >= 0 ? all[meIdx] : all.length > 0 ? all[all.length - 1] : null;
        const meRank = meIdx >= 0 ? meIdx + 1 : all.length;
        return mockJsonResponse(200, {
          day: queryDay,
          edition_code: queryDay === DAY_TWO.id ? DAY_TWO.code : DAY_ONE.code,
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
            step_labels: ["3/5", "3/5", "100"],
            total_time_seconds: row.total_time_seconds,
          })),
          me: meRow
            ? {
                entry_id: meRow.entry_id,
                rank: meRank,
                nickname: meRow.nickname,
                points: meRow.points,
                step_points: meRow.step_points,
                step_labels: ["3/5", "3/5", "100"],
                total_time_seconds: meRow.total_time_seconds,
              }
            : null,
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

  it("Browser A shares link -> Browser B finishes unnamed as Player NNNN -> sees both with A as sender -> B renames once via PATCH", async () => {
    // 1. Browser A ("Maya") finishes and copies share URL.
    const answersA = DAY_ONE.cards.map((c) => fullGuess(c));
    const entryA = {
      ...emptyEntry(DAY_ONE, "Maya", "here"),
      guesses: answersA,
      times: DAY_ONE.steps.map(() => 3),
    };
    saveGame({
      packId: DAY_ONE.id,
      phase: "results",
      index: DAY_ONE.cards.length - 1,
      turn: 0,
      here: [entryA],
      link: [],
    });

    await act(async () => {
      root?.render(<ChanceGame pack={DAY_ONE} />);
    });
    await flushUi(6);

    await act(async () => {
      (host.querySelector('[data-testid="share-mode-all15"]') as HTMLButtonElement | null)?.click();
    });
    const shareTextarea = host.querySelector('[data-testid="share-panel-text"]') as HTMLTextAreaElement;
    const urlMatch = shareTextarea.value.match(/https?:\/\/\S+/);
    expect(urlMatch).not.toBeNull();
    const sentUrl = new URL(urlMatch![0]);
    const groupCode = sentUrl.searchParams.get("group") ?? "";
    expect(groupCode).toBeTruthy();
    expect(sentUrl.searchParams.get("n")).toBe("Maya");
    expect(sentUrl.searchParams.get("s")).toBe(String(totalPoints(DAY_ONE, entryA)));

    // 2. Switch to Browser B: fresh storage, open Maya's link, finish WITHOUT typing a name.
    const beforeBrowserBCalls = fetchCalls.length;
    await act(async () => {
      root?.unmount();
    });
    localStorage.clear();
    saveBetCheckAnswer("no");
    window.history.replaceState({}, "", `${sentUrl.pathname}${sentUrl.search}`);
    root = createRoot(host);

    await act(async () => {
      root?.render(<ChanceGame pack={DAY_ONE} initialGroupCode={groupCode} />);
    });
    await flushUi(6);

    const startBtn = host.querySelector('[data-testid="start-button"]') as HTMLButtonElement;
    expect(startBtn.disabled).toBe(false);
    await act(async () => {
      startBtn.click();
    });
    await flushUi();

    await finishAllCardsAsCurrentPlayer(host, DAY_ONE);
    await flushUi(8);

    // Unnamed B was automatically added as "Player NNNN".
    const browserBCalls = fetchCalls.slice(beforeBrowserBCalls);
    const groupPosts = browserBCalls.filter(
      (c) => c.method === "POST" && c.url.includes(`/api/guess/groups/${groupCode}/entries`),
    );
    expect(groupPosts).toHaveLength(1);
    const assignedNick = String(groupPosts[0].body?.nickname ?? "");
    expect(assignedNick).toMatch(/^Player \d{4}$/);

    // Results still speak to B as "You" (on the public board place summary and never "Player NNNN wins").
    const resultsEl = host.querySelector('[data-testid="results"]') as HTMLElement;
    expect(resultsEl.textContent ?? "").not.toContain(`${assignedNick} wins`);
    expect(resultsEl.textContent ?? "").not.toContain(`${assignedNick} beat Pure Luck`);
    expect(host.querySelector('[data-testid="group-day-rank-line"]')?.textContent ?? "").toBe("You are 2nd of 2 today.");
    expect(host.querySelector('[data-testid="public-board"]')).toBeNull();

    // One read of the board returns both entries, with Maya marked as the sender.
    // Fable #15650 item 4: own unnamed row in Your group displays "You" instead of stand-in "Player NNNN".
    const stepTable = host.querySelector('[data-testid="step-table"]') as HTMLElement;
    const rows = Array.from(stepTable.querySelectorAll("tbody tr"));
    const mayaRow = rows.find((r) => (r.textContent ?? "").includes("Maya"));
    const bRow = stepTable.querySelector('[data-testid="step-table-row-me"]') as HTMLElement | null;
    expect(mayaRow).toBeDefined();
    expect(bRow).not.toBeNull();
    expect(mayaRow?.getAttribute("data-sender")).toBe("yes");
    expect(mayaRow?.textContent).toContain("sent the link");
    // B appears only once on the board as "You" (never duplicated with stand-in assignedNick).
    expect(rows.filter((r) => (r.textContent ?? "").includes(assignedNick))).toHaveLength(0);
    expect(rows.filter((r) => (r.textContent ?? "").trim().startsWith("You"))).toHaveLength(1);

    // Rename card appears directly under StepTable (NOT hidden inside Share), reading "You are on this group's board as Player NNNN".
    const renameBox = host.querySelector('[data-testid="unnamed-board-rename"]') as HTMLElement;
    expect(renameBox).not.toBeNull();
    expect(renameBox.textContent).toContain(`You are on this group's board as ${assignedNick}`);
    expect(renameBox.textContent).toContain("Your name and score show on today's board. Up to 12 characters.");
    expect(renameBox.textContent).not.toContain("assigns a separate name");
    expect(Boolean(stepTable.compareDocumentPosition(renameBox) & Node.DOCUMENT_POSITION_FOLLOWING)).toBe(true);

    // 3. B renames to "Devon" -> calls PATCH with entry_key, remembers name, and board shows "Devon" once, not twice.
    const boardInput = renameBox.querySelector('[data-testid="board-name-input"]') as HTMLInputElement;
    const saveBtn = renameBox.querySelector('[data-testid="board-save-button"]') as HTMLButtonElement;
    await act(async () => {
      setInputValue(boardInput, "Devon");
    });
    await act(async () => {
      saveBtn.click();
    });
    await flushUi(8);

    const patchCalls = fetchCalls.filter((c) => c.method === "PATCH");
    expect(patchCalls).toHaveLength(1);
    expect(patchCalls[0].body).toEqual({
      entry_key: expect.stringMatching(/^key-\d+$/),
      nickname: "Devon",
    });
    expect(loadLastPlayerName()).toBe("Devon");
    expect(host.querySelector('[data-testid="unnamed-board-rename"]')).toBeNull();

    const rowsAfterRename = Array.from(
      (host.querySelector('[data-testid="step-table"]') as HTMLElement).querySelectorAll("tbody tr"),
    );
    expect(rowsAfterRename.filter((r) => (r.textContent ?? "").includes("Devon"))).toHaveLength(1);
    expect(rowsAfterRename.some((r) => (r.textContent ?? "").includes(assignedNick))).toBe(false);

    // 4. Tomorrow (DAY_TWO) on the same device without typing a name uses the exact same 4 digits and hero speaks as "You".
    await act(async () => {
      root?.unmount();
    });
    saveGame({
      packId: DAY_TWO.id,
      phase: "results",
      index: DAY_TWO.cards.length - 1,
      turn: 0,
      here: [
        {
          ...emptyEntry(DAY_TWO, "You", "here"),
          guesses: DAY_TWO.cards.map((c) => fullGuess(c)),
          times: DAY_TWO.steps.map(() => 4),
        },
      ],
      link: [],
    });
    window.history.replaceState({}, "", "/guess");
    root = createRoot(host);
    await act(async () => {
      root?.render(<ChanceGame pack={DAY_TWO} />);
    });
    await flushUi(8);

    const dayTwoPosts = fetchCalls.filter(
      (c) => c.method === "POST" && c.url.includes("/entries") && c.body?.day === DAY_TWO.id,
    );
    expect(dayTwoPosts).toHaveLength(1);
    expect(dayTwoPosts[0].body?.nickname).toBe(assignedNick);
    expect(host.querySelector('[data-testid="winner"]')?.textContent ?? "").toBe("You beat Pure Luck.");
    expect(host.querySelector('[data-testid="results"]')?.textContent ?? "").toContain("You beat Pure Luck");
  });

  it("picks a non-colliding Player NNNN automatically when the device's digits are already on the board", async () => {
    localStorage.setItem("bainluck_guess_device_player_v1", "Player 4821");
    groups["grpcollide1"] = [
      {
        day: DAY_ONE.id,
        entry_id: 99,
        nickname: "Player 4821",
        answers: DAY_ONE.cards.map((c) => fullGuess(c)),
        step_times: [4, 4, 4],
        points: 240,
        step_points: [60, 80, 100],
        total_time_seconds: 12,
      },
    ];
    window.history.replaceState({}, "", "/guess?group=grpcollide1&day=2026-12-04&n=Player+4821&s=240");
    await act(async () => {
      root?.render(<ChanceGame pack={DAY_ONE} initialGroupCode="grpcollide1" />);
    });
    await flushUi(6);

    const startBtn = host.querySelector('[data-testid="start-button"]') as HTMLButtonElement;
    await act(async () => {
      startBtn.click();
    });
    await flushUi();
    await finishAllCardsAsCurrentPlayer(host, DAY_ONE);
    await flushUi(8);

    const postCall = fetchCalls.find(
      (c) => c.method === "POST" && c.url.includes("/api/guess/groups/grpcollide1/entries"),
    );
    expect(postCall).toBeDefined();
    expect(String(postCall?.body?.nickname ?? "")).toMatch(/^Player \d{4}$/);
    expect(postCall?.body?.nickname).not.toBe("Player 4821");

    const stepTable = host.querySelector('[data-testid="step-table"]') as HTMLElement;
    const rows = Array.from(stepTable.querySelectorAll("tbody tr"));
    const senderRow = rows.find((r) => (r.textContent ?? "").includes("Player 4821"));
    expect(senderRow?.getAttribute("data-sender")).toBe("yes");
    expect(senderRow?.textContent).toContain("sent the link");
    expect(stepTable.querySelector('[data-testid="step-table-row-me"]')?.textContent ?? "").toContain("You");
    expect(host.querySelector('[data-testid="unnamed-board-rename"]')?.textContent ?? "").toContain(
      String(postCall?.body?.nickname),
    );
  });
});
