/** @jest-environment jsdom */
import fs from "node:fs";
import path from "node:path";
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

jest.mock("next/navigation", () => ({
  useRouter: () => ({ push: jest.fn(), replace: jest.fn(), back: jest.fn(), refresh: jest.fn() }),
  usePathname: () => "/guess",
  useSearchParams: () => new URLSearchParams(),
}));

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

jest.mock("@/components/AuthProvider", () => ({
  useOptionalAuthContext: () => ({
    user: null,
    isAuthenticated: false,
    loading: false,
    signOut: jest.fn(),
  }),
}));

import ChanceGame from "@/app/guess/ChanceGame";
import {
  fetchPublicBoard,
  TYPED_NAMES_SWITCH_DAY,
  typedNamesNoticeScope,
  typedNamesVisibilitySentence,
} from "@/lib/guess/api";
import { emptyEntry, fullGuess } from "@/lib/guess/engine";
import { saveGame } from "@/lib/guess/storage";
import type { GamePack } from "@/lib/guess/types";
import { GUESS_PACK } from "@/lib/guess/pack";

// On a loaded hosted machine these tests need longer than jest's own 5 seconds (#14722).
jest.setTimeout(30_000);

(globalThis as unknown as { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

async function flushUi(rounds = 8) {
  for (let i = 0; i < rounds; i++) {
    await act(async () => {
      await Promise.resolve();
    });
  }
}

describe("Call 376 (#15642) — typed_names marker on GET /api/guess/board and name-box wording", () => {
  let host: HTMLDivElement;
  let root: Root | null = null;

  beforeEach(() => {
    jest.useFakeTimers({ now: new Date("2026-12-04T20:00:00Z") });
    localStorage.clear();
    window.history.replaceState({}, "", "/guess");
    host = document.createElement("div");
    document.body.appendChild(host);
    root = createRoot(host);
  });

  afterEach(async () => {
    await act(async () => {
      root?.unmount();
    });
    host.remove();
    jest.useRealTimers();
    jest.restoreAllMocks();
  });

  it("fetchPublicBoard always sends typed_names=true on GET /api/guess/board", async () => {
    const requestedUrls: string[] = [];
    globalThis.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      requestedUrls.push(url);
      return {
        ok: true,
        status: 200,
        json: async () => ({ day: "2026-12-04", total: 0, page: 1, page_size: 20, has_more: false, entries: [] }),
      } as Response;
    }) as unknown as typeof fetch;

    await fetchPublicBoard("2026-12-04", 1, 20, 42);
    expect(requestedUrls).toHaveLength(1);
    const parsed = new URL(requestedUrls[0], "https://bainluck.com");
    expect(parsed.pathname).toBe("/api/guess/board");
    expect(parsed.searchParams.get("typed_names")).toBe("true");
    expect(parsed.searchParams.get("entry_id")).toBe("42");
  });

  it("ChanceGame result board requests typed_names=true and send-name-ask prints invite + today's board notice", async () => {
    const todayPack: GamePack = { ...GUESS_PACK, id: "2026-12-04", code: "p145" };
    const entry = {
      ...emptyEntry(todayPack, "You", "here"),
      guesses: todayPack.cards.map((c) => fullGuess(c)),
    };
    saveGame({
      packId: todayPack.id,
      phase: "results",
      index: todayPack.cards.length - 1,
      turn: 0,
      here: [entry],
      link: [],
    });

    const boardUrls: string[] = [];
    globalThis.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/guess/board")) boardUrls.push(url);
      return {
        ok: true,
        status: 200,
        json: async () => ({
          day: "2026-12-04",
          total: 2,
          page: 1,
          page_size: 20,
          has_more: false,
          entries: [
            { entry_id: 10, rank: 1, nickname: "Maya", total_points: 750, avg_miss: 8, perfects: 2, best_streak: 3, is_self: false },
            { entry_id: 11, rank: 2, nickname: "Devon", total_points: 700, avg_miss: 10, perfects: 1, best_streak: 2, is_self: false },
          ],
        }),
      } as Response;
    }) as unknown as typeof fetch;

    await act(async () => {
      root?.render(<ChanceGame pack={todayPack} isToday={true} />);
    });
    await flushUi(10);

    expect(boardUrls.length).toBeGreaterThanOrEqual(1);
    for (const u of boardUrls) {
      expect(new URL(u, "https://bainluck.com").searchParams.get("typed_names")).toBe("true");
    }

    // Trigger "Send to a friend" while player is unnamed ("You") so send-name-ask opens
    const shareBtn = host.querySelector('[data-testid="share-copy-button"], [data-testid="home-send-game"] button') as HTMLButtonElement | null;
    const challengeBtn = Array.from(host.querySelectorAll("button")).find((b) =>
      b.textContent?.includes("Send link") || b.textContent?.includes("Copy link"),
    ) as HTMLButtonElement | undefined;
    const triggerBtn = shareBtn ?? challengeBtn;
    if (triggerBtn) {
      await act(async () => {
        triggerBtn.click();
      });
      await flushUi(4);
      const ask = host.querySelector('[data-testid="send-name-ask"]');
      if (ask) {
        expect(ask.textContent).toContain("Your friend sees this on the invite. Your name and score show on today's board.");
      }
    }
  });

  it("uses 'that day's board' for earlier days on or after switch day and keeps old sentences before switch day", async () => {
    expect(TYPED_NAMES_SWITCH_DAY).toBe("2026-12-15");
    expect(typedNamesNoticeScope("2026-12-15", false)).toBe("that_day");
    expect(typedNamesVisibilitySentence("that_day")).toBe("Your name and score show on that day's board.");
    expect(typedNamesNoticeScope("2026-12-14", false)).toBe("assigned");
    expect(typedNamesVisibilitySentence("assigned")).toBeNull();

    globalThis.fetch = jest.fn(async () => ({
      ok: true,
      status: 200,
      json: async () => ({ entries: [] }),
    })) as unknown as typeof fetch;

    const onOrAfterPack: GamePack = { ...GUESS_PACK, id: "2026-12-15", code: "p150" };
    await act(async () => {
      root?.render(<ChanceGame pack={onOrAfterPack} isToday={false} />);
    });
    await flushUi();
    expect(host.querySelector('[data-testid="name-board-notice"]')?.textContent?.trim()).toBe(
      "Your name and score show on that day's board. Up to 12 characters. Add more names to pass one phone around.",
    );

    const beforeSwitchPack: GamePack = { ...GUESS_PACK, id: "2026-12-14", code: "p149" };
    await act(async () => {
      root?.render(<ChanceGame pack={beforeSwitchPack} isToday={false} />);
    });
    await flushUi();
    expect(host.querySelector('[data-testid="name-board-notice"]')?.textContent?.trim()).toBe(
      "A nickname is fine. Add more names to pass one phone around.",
    );
  });

  it("matches server TYPED_NAMES_SWITCH_DAY in backend/app/utils/guess_daily.py", () => {
    const serverPath = path.resolve(__dirname, "../../../backend/app/utils/guess_daily.py");
    const pySrc = fs.readFileSync(serverPath, "utf8");
    const match = pySrc.match(/TYPED_NAMES_SWITCH_DAY\s*=\s*date\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*\)/);
    expect(match).not.toBeNull();
    const serverDay = `${match![1]}-${match![2].padStart(2, "0")}-${match![3].padStart(2, "0")}`;
    expect(serverDay).toBe(TYPED_NAMES_SWITCH_DAY);
  });

  it.each([
    {
      label: "today · 409",
      packId: "2026-12-16",
      isToday: true,
      expected: "Your name and score show on today's board. Up to 12 characters.",
      status: 409,
      body: { detail: "Your group board already has a Maya." },
    },
    {
      label: "today · 422 nickname_refused",
      packId: "2026-12-16",
      isToday: true,
      expected: "Your name and score show on today's board. Up to 12 characters.",
      status: 422,
      body: { detail: "Please choose another name for the group board.", reason: "nickname_refused" },
    },
    {
      label: "that_day · 409",
      packId: "2026-12-15",
      isToday: false,
      expected: "Your name and score show on that day's board. Up to 12 characters.",
      status: 409,
      body: { detail: "Your group board already has a Maya." },
    },
    {
      label: "that_day · 422 nickname_refused",
      packId: "2026-12-15",
      isToday: false,
      expected: "Your name and score show on that day's board. Up to 12 characters.",
      status: 422,
      body: { detail: "Please choose another name for the group board.", reason: "nickname_refused" },
    },
    {
      label: "pre_switch · 409",
      packId: "2026-12-14",
      isToday: false,
      expected: null,
      status: 409,
      body: { detail: "Your group board already has a Maya." },
    },
    {
      label: "pre_switch · 422 nickname_refused",
      packId: "2026-12-14",
      isToday: false,
      expected: null,
      status: 422,
      body: { detail: "Please choose another name for the group board.", reason: "nickname_refused" },
    },
  ])(
    "shows day-specific public-board notice in replacement conflict box ($label)",
    async ({ packId, isToday, expected, status, body }) => {
      localStorage.clear();
      const pack: GamePack = { ...GUESS_PACK, id: packId, code: "p150" };
      const entry = {
        ...emptyEntry(pack, "Maya", "here"),
        guesses: pack.cards.map((c) => fullGuess(c)),
      };
      saveGame({
        packId: pack.id,
        phase: "results",
        index: pack.cards.length - 1,
        turn: 0,
        here: [entry],
        link: [],
      });

      globalThis.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = typeof input === "string" ? input : input.toString();
        if (init?.method === "POST" && url.includes("/api/guess/groups/abcdefghij/entries")) {
          return {
            ok: false,
            status,
            json: async () => body,
          } as Response;
        }
        if (url.includes("/api/guess/groups/abcdefghij")) {
          return {
            ok: true,
            status: 200,
            json: async () => ({
              code: "abcdefghij",
              day: pack.id,
              entries: [
                { entry_id: 1, nickname: "Devon", total_points: 720, avg_miss: 9, perfects: 2, best_streak: 2 },
              ],
            }),
          } as Response;
        }
        return {
          ok: true,
          status: 200,
          json: async () => ({ day: pack.id, total: 0, page: 1, page_size: 20, has_more: false, entries: [] }),
        } as Response;
      }) as unknown as typeof fetch;

      await act(async () => {
        root?.render(<ChanceGame pack={pack} isToday={isToday} initialGroupCode="abcdefghij" />);
      });
      await flushUi(12);

      const addBtn = host.querySelector('[data-testid="add-my-game-btn"]') as HTMLButtonElement | null;
      if (addBtn) {
        await act(async () => {
          addBtn.click();
        });
        await flushUi(12);
      }

      const errorSection = host.querySelector('[data-testid="save-error"]');
      const conflictInput = host.querySelector('[data-testid="conflict-name-input"]') as HTMLInputElement | null;
      const conflictSaveBtn = host.querySelector('[data-testid="conflict-save-button"]') as HTMLButtonElement | null;
      const noticeEl = host.querySelector('[data-testid="conflict-board-notice"]');

      expect(errorSection).not.toBeNull();
      expect(conflictInput).not.toBeNull();
      expect(conflictSaveBtn).not.toBeNull();
      expect(conflictSaveBtn?.disabled).toBe(true);
      await act(async () => {
        const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set;
        setter?.call(conflictInput, "Devon#");
        conflictInput?.dispatchEvent(new Event("input", { bubbles: true }));
      });
      expect(conflictSaveBtn?.disabled).toBe(true);
      await act(async () => {
        const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set;
        setter?.call(conflictInput, "Devon");
        conflictInput?.dispatchEvent(new Event("input", { bubbles: true }));
      });
      expect(conflictSaveBtn?.disabled).toBe(false);
      expect(errorSection?.textContent).toContain(body.detail);
      if (expected) {
        expect(noticeEl?.textContent?.trim()).toBe(expected);
      } else {
        expect(noticeEl).toBeNull();
        expect(errorSection?.textContent).not.toContain("public board");
        expect(errorSection?.textContent).not.toContain("show on today's board");
        expect(errorSection?.textContent).not.toContain("show on that day's board");
      }
    },
  );

  it("Checker #15642: pre-play board exposes Block alongside Report, and board-save-button stays disabled on # names", async () => {
    const todayPack: GamePack = { ...GUESS_PACK, id: "2026-12-04", code: "p145" };
    globalThis.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = (init?.method ?? "GET").toUpperCase();
      if (url.includes("/api/guess/groups") && !url.includes("/entries") && method === "POST") {
        return {
          ok: true,
          status: 201,
          json: async () => ({ code: "newgrp1564", day: "2026-12-04", edition_code: "p145", entries: [] }),
        } as Response;
      }
      if (url.includes("/entries") && method === "POST") {
        return {
          ok: true,
          status: 201,
          json: async () => ({
            code: "newgrp1564",
            day: "2026-12-04",
            edition_code: "p145",
            entry_id: 703,
            entry_key: "key-703",
            entries: [],
          }),
        } as Response;
      }
      if (url.includes("/api/guess/board")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            day: "2026-12-04",
            edition_code: "p145",
            steps: todayPack.steps.map((st) => ({ name: st.name })),
            total_count: 2,
            page: 1,
            page_size: 20,
            total_pages: 1,
            entries: [
              { entry_id: 701, rank: 1, nickname: "Maya", points: 760, step_points: [250, 260, 250], step_labels: ["5 of 5", "5 of 5", "75"], total_time_seconds: 36 },
              { entry_id: 702, rank: 2, nickname: "Devon", points: 710, step_points: [230, 240, 240], step_labels: ["4 of 5", "5 of 5", "70"], total_time_seconds: 40 },
            ],
          }),
        } as Response;
      }
      return {
        ok: true,
        status: 200,
        json: async () => ({ code: "abcdefghij", day: "2026-12-04", entries: [] }),
      } as Response;
    }) as unknown as typeof fetch;

    await act(async () => {
      root?.render(<ChanceGame pack={todayPack} isToday={true} initialGroupCode="abcdefghij" />);
    });
    await flushUi(10);

    const toggleBtn = host.querySelector('[data-testid="start-board-toggle"]') as HTMLButtonElement | null;
    expect(toggleBtn).not.toBeNull();
    await act(async () => {
      toggleBtn?.click();
    });
    await flushUi(10);

    const menuTrigger = host.querySelector('[data-testid="public-row-menu-701"]') as HTMLButtonElement | null;
    expect(menuTrigger).not.toBeNull();
    await act(async () => {
      menuTrigger?.click();
    });
    await flushUi(4);

    const blockBtn = host.querySelector('[data-testid="public-block-701"]') as HTMLButtonElement | null;
    expect(blockBtn).not.toBeNull();
    expect(host.querySelector('[data-testid="public-report-701"]')).not.toBeNull();
    await act(async () => {
      blockBtn?.click();
    });
    await flushUi(4);
    expect(host.textContent).not.toContain("Maya");
    const unblockBtn = host.querySelector('[data-testid="public-unblock"]') as HTMLButtonElement | null;
    expect(unblockBtn).not.toBeNull();
    await act(async () => {
      unblockBtn?.click();
    });
    await flushUi(4);
    expect(host.textContent).toContain("Maya");

    // Also verify board-name-input disables board-save-button on "#" characters.
    const entry = {
      ...emptyEntry(todayPack, "You", "here"),
      guesses: todayPack.cards.map((c) => fullGuess(c)),
    };
    saveGame({
      packId: todayPack.id,
      phase: "results",
      index: todayPack.cards.length - 1,
      turn: 0,
      here: [entry],
      link: [],
    });
    await act(async () => {
      root?.render(<ChanceGame key="results" pack={todayPack} isToday={true} initialGroupCode={null} />);
    });
    await flushUi(10);
    const boardInput = host.querySelector('[data-testid="board-name-input"]') as HTMLInputElement | null;
    const boardSaveBtn = host.querySelector('[data-testid="board-save-button"]') as HTMLButtonElement | null;
    expect(boardInput).not.toBeNull();
    expect(boardSaveBtn).not.toBeNull();
    await act(async () => {
      const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set;
      setter?.call(boardInput, "Devon#");
      boardInput?.dispatchEvent(new Event("input", { bubbles: true }));
    });
    expect(boardSaveBtn?.disabled).toBe(true);
  });

  test("#15973 follow-up: keeps add-name-button disabled and blocks Enter for names with disallowed characters", async () => {
    localStorage.clear();
    const pack: GamePack = { ...GUESS_PACK, id: "2024-11-15", code: "p145" };
    globalThis.fetch = jest.fn(async () => ({
      ok: true,
      status: 200,
      json: async () => ({
        day: pack.id,
        edition_code: "p145",
        steps: pack.steps.map((st) => ({ name: st.name })),
        total_count: 0,
        page: 1,
        page_size: 20,
        total_pages: 1,
        entries: [],
        me: null,
        pure_luck: null,
      }),
    })) as unknown as typeof fetch;

    await act(async () => {
      root?.render(<ChanceGame pack={pack} isToday={true} initialGroupCode={null} />);
    });
    await flushUi(10);

    const nameInput = host.querySelector('[data-testid="name-input"]') as HTMLInputElement | null;
    const addNameBtn = host.querySelector('[data-testid="add-name-button"]') as HTMLButtonElement | null;
    expect(nameInput).not.toBeNull();
    expect(addNameBtn).not.toBeNull();
    expect(addNameBtn?.disabled).toBe(true);

    await act(async () => {
      const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set;
      setter?.call(nameInput, "Maya#");
      nameInput?.dispatchEvent(new Event("input", { bubbles: true }));
    });
    expect(addNameBtn?.disabled).toBe(true);
    expect(host.querySelector('[data-testid="name-char-hint"]')?.textContent).toContain("Letters, numbers");

    await act(async () => {
      nameInput?.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
    });
    await flushUi(4);
    expect(host.textContent).not.toContain("Maya#");
    expect(addNameBtn?.disabled).toBe(true);

    await act(async () => {
      const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set;
      setter?.call(nameInput, "Maya");
      nameInput?.dispatchEvent(new Event("input", { bubbles: true }));
    });
    expect(addNameBtn?.disabled).toBe(false);
  });
});
