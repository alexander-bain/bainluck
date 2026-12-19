/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot } from "react-dom/client";

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

import ChanceGame from "@/app/guess/ChanceGame";
import { emptyEntry, fullGuess } from "@/lib/guess/engine";
import { GUESS_PACK } from "@/lib/guess/pack";
import { loadGame, pacificTodayPackId, saveGame } from "@/lib/guess/storage";
import type { GamePack } from "@/lib/guess/types";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const DAILY_PACK: GamePack = { ...GUESS_PACK, id: pacificTodayPackId(new Date()), code: "p097" };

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
      await Promise.resolve();
    });
  }
}

async function waitForCondition(predicate: () => boolean, maxRounds = 30): Promise<void> {
  for (let i = 0; i < maxRounds; i++) {
    if (predicate()) return;
    await flushUi(1);
  }
}

describe("15330 Step 1: own public-board rows matched by entry_id under assigned names", () => {
  const origFetch = globalThis.fetch;
  const origScrollTo = window.scrollTo;
  let host: HTMLDivElement;
  let root: ReturnType<typeof createRoot> | null = null;

  beforeEach(() => {
    window.localStorage.clear();
    window.history.replaceState(null, "", "/guess");
    window.scrollTo = jest.fn();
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
  });

  it("marks a finished named player's public-board row You and hides Report using resp.entry_id even when nickname differs", async () => {
    const maya = {
      ...emptyEntry(DAILY_PACK, "Maya", "here"),
      guesses: DAILY_PACK.cards.map((c) => fullGuess(c)),
      times: [10, 12, 14],
    };
    saveGame({
      packId: DAILY_PACK.id,
      phase: "results",
      index: 14,
      turn: 0,
      here: [maya],
      link: [],
    });

    const seenBoardEntryIds: string[] = [];
    globalThis.fetch = jest.fn(async (url: RequestInfo | URL, init?: RequestInit) => {
      const s = String(url);
      const method = (init?.method ?? "GET").toUpperCase();
      if (s.includes("/api/guess/groups") && !s.includes("/entries") && method === "POST") {
        return mockJsonResponse(201, {
          day: DAILY_PACK.id,
          edition_code: DAILY_PACK.code,
          group_code: "grp_15330_1",
          entries: [],
        });
      }
      if (s.includes("/entries") && method === "POST") {
        return mockJsonResponse(201, {
          day: DAILY_PACK.id,
          edition_code: DAILY_PACK.code,
          group_code: "grp_15330_1",
          entry_id: 42,
          entry_key: "k42",
          entries: [
            {
              entry_id: 42,
              nickname: "Maya",
              answers: maya.guesses,
              step_times: [10, 12, 14],
              points: 200,
              step_points: [50, 75, 75],
              step_labels: ["5 of 5", "5 of 5", "75"],
              total_time_seconds: 36,
            },
          ],
        });
      }
      if (s.includes("/api/guess/board")) {
        const u = new URL(s, "http://localhost");
        seenBoardEntryIds.push(u.searchParams.get("entry_id") ?? "");
        const meRow = {
          entry_id: 42,
          rank: 1,
          nickname: "Bright Otter",
          points: 200,
          step_points: [50, 75, 75],
          step_labels: ["5 of 5", "5 of 5", "75"],
          total_time_seconds: 36,
        };
        const otherRow = {
          entry_id: 43,
          rank: 2,
          nickname: "Quiet Fox",
          points: 175,
          step_points: [50, 60, 65],
          step_labels: ["5 of 5", "4 of 5", "65"],
          total_time_seconds: 40,
        };
        return mockJsonResponse(200, {
          day: DAILY_PACK.id,
          edition_code: DAILY_PACK.code,
          steps: DAILY_PACK.steps.map((st) => ({ name: st.name })),
          total_count: 2,
          page: 1,
          page_size: 20,
          total_pages: 1,
          entries: [meRow, otherRow],
          me: u.searchParams.get("entry_id") === "42" ? meRow : null,
        });
      }
      return mockJsonResponse(200, {
        day: DAILY_PACK.id,
        edition_code: DAILY_PACK.code,
        group_code: "grp_15330_1",
        entries: [
          {
            entry_id: 42,
            nickname: "Maya",
            answers: maya.guesses,
            step_times: [10, 12, 14],
            points: 200,
            step_points: [50, 75, 75],
            step_labels: ["5 of 5", "5 of 5", "75"],
            total_time_seconds: 36,
          },
        ],
      });
    }) as typeof fetch;

    await act(async () => {
      root?.render(<ChanceGame pack={DAILY_PACK} />);
    });
    await waitForCondition(() => host.querySelector('[data-testid="public-board-row-me"]') !== null);

    const meRowEl = host.querySelector('[data-testid="public-board-row-me"]');
    expect(meRowEl?.textContent).toContain("Bright Otter");
    expect(meRowEl?.querySelector('[data-testid="public-board-you-badge"]')?.textContent).toBe("You");
    expect(host.querySelector('[data-testid="public-row-menu-42"]')).toBeNull();
    expect(host.querySelector('[data-testid="public-report-42"]')).toBeNull();
    await act(async () => {
      host.querySelector<HTMLButtonElement>('[data-testid="public-row-menu-43"]')?.click();
    });
    expect(host.querySelector('[data-testid="public-report-43"]')).not.toBeNull();
    expect(seenBoardEntryIds).toContain("42");
    expect(loadGame(DAILY_PACK)?.here[0]?.entryId).toBe(42);
  });

  it("preserves entryId across saveGame/loadGame reload even when group board lookup fails", async () => {
    const maya = {
      ...emptyEntry(DAILY_PACK, "Maya", "here"),
      entryId: 42,
      guesses: DAILY_PACK.cards.map((c) => fullGuess(c)),
      times: [10, 12, 14],
    };
    saveGame({
      packId: DAILY_PACK.id,
      groupCode: "grp_15330_reload",
      joinedGroups: ["grp_15330_reload"],
      phase: "results",
      index: 14,
      turn: 0,
      here: [maya],
      link: [],
    });

    const reloaded = loadGame(DAILY_PACK);
    expect(reloaded?.here[0]?.entryId).toBe(42);

    globalThis.fetch = jest.fn(async (url: RequestInfo | URL) => {
      const s = String(url);
      if (s.includes("/api/guess/groups/grp_15330_reload")) {
        return mockJsonResponse(500, { detail: "group board unavailable" });
      }
      if (s.includes("/api/guess/board")) {
        const meRow = {
          entry_id: 42,
          rank: 1,
          nickname: "Bright Otter",
          points: 200,
          step_points: [50, 75, 75],
          step_labels: ["5 of 5", "5 of 5", "75"],
          total_time_seconds: 36,
        };
        const otherRow = {
          entry_id: 43,
          rank: 2,
          nickname: "Quiet Fox",
          points: 175,
          step_points: [50, 60, 65],
          step_labels: ["5 of 5", "4 of 5", "65"],
          total_time_seconds: 40,
        };
        return mockJsonResponse(200, {
          day: DAILY_PACK.id,
          edition_code: DAILY_PACK.code,
          steps: DAILY_PACK.steps.map((st) => ({ name: st.name })),
          total_count: 2,
          page: 1,
          page_size: 20,
          total_pages: 1,
          entries: [meRow, otherRow],
          me: null,
        });
      }
      return mockJsonResponse(200, {});
    }) as typeof fetch;

    await act(async () => {
      root?.render(<ChanceGame pack={DAILY_PACK} />);
    });
    await waitForCondition(() => host.querySelector('[data-testid="public-board-row-me"]') !== null);

    const meRowEl = host.querySelector('[data-testid="public-board-row-me"]');
    expect(meRowEl?.textContent).toContain("Bright Otter");
    expect(meRowEl?.querySelector('[data-testid="public-board-you-badge"]')?.textContent).toBe("You");
    expect(host.querySelector('[data-testid="public-row-menu-42"]')).toBeNull();
    expect(host.querySelector('[data-testid="public-report-42"]')).toBeNull();
    await act(async () => {
      host.querySelector<HTMLButtonElement>('[data-testid="public-row-menu-43"]')?.click();
    });
    expect(host.querySelector('[data-testid="public-report-43"]')).not.toBeNull();
  });

  it("uses readyBoard.me.entry_id as a fallback if local entryId was missing on reload", async () => {
    const devon = {
      ...emptyEntry(DAILY_PACK, "Devon", "here"),
      guesses: DAILY_PACK.cards.map((c) => fullGuess(c)),
      times: [11, 12, 13],
    };
    saveGame({
      packId: DAILY_PACK.id,
      groupCode: "grp_15330_fallback",
      joinedGroups: ["grp_15330_fallback"],
      phase: "results",
      index: 14,
      turn: 0,
      here: [devon],
      link: [],
    });

    globalThis.fetch = jest.fn(async (url: RequestInfo | URL) => {
      const s = String(url);
      if (s.includes("/api/guess/groups/grp_15330_fallback")) {
        return mockJsonResponse(500, { detail: "group board unavailable" });
      }
      if (s.includes("/api/guess/board")) {
        const meRow = {
          entry_id: 91,
          rank: 1,
          nickname: "Warm Finch",
          points: 200,
          step_points: [50, 75, 75],
          step_labels: ["5 of 5", "5 of 5", "75"],
          total_time_seconds: 36,
        };
        const otherRow = {
          entry_id: 92,
          rank: 2,
          nickname: "Steady Elk",
          points: 170,
          step_points: [50, 60, 60],
          step_labels: ["5 of 5", "4 of 5", "60"],
          total_time_seconds: 41,
        };
        return mockJsonResponse(200, {
          day: DAILY_PACK.id,
          edition_code: DAILY_PACK.code,
          steps: DAILY_PACK.steps.map((st) => ({ name: st.name })),
          total_count: 2,
          page: 1,
          page_size: 20,
          total_pages: 1,
          entries: [meRow, otherRow],
          me: meRow,
        });
      }
      return mockJsonResponse(200, {});
    }) as typeof fetch;

    await act(async () => {
      root?.render(<ChanceGame pack={DAILY_PACK} />);
    });
    await waitForCondition(() => host.querySelector('[data-testid="public-board-row-me"]') !== null);

    const meRowEl = host.querySelector('[data-testid="public-board-row-me"]');
    expect(meRowEl?.textContent).toContain("Warm Finch");
    expect(meRowEl?.querySelector('[data-testid="public-board-you-badge"]')?.textContent).toBe("You");
    expect(host.querySelector('[data-testid="public-row-menu-91"]')).toBeNull();
    expect(host.querySelector('[data-testid="public-report-91"]')).toBeNull();
    await act(async () => {
      host.querySelector<HTMLButtonElement>('[data-testid="public-row-menu-92"]')?.click();
    });
    expect(host.querySelector('[data-testid="public-report-92"]')).not.toBeNull();
  });

  it("marks an unnamed solo player's row You and hides Report using boardEntryId under an assigned public name", async () => {
    const you = {
      ...emptyEntry(DAILY_PACK, "You", "here"),
      guesses: DAILY_PACK.cards.map((c) => fullGuess(c)),
      times: [10, 12, 14],
    };
    saveGame({
      packId: DAILY_PACK.id,
      groupCode: "grp_15330_2",
      joinedGroups: ["grp_15330_2"],
      boardNickname: "Player 1234",
      boardEntryId: 77,
      boardEntryKey: "k77",
      phase: "results",
      index: 14,
      turn: 0,
      here: [you],
      link: [],
    });

    globalThis.fetch = jest.fn(async (url: RequestInfo | URL) => {
      const s = String(url);
      if (s.includes("/api/guess/board")) {
        const meRow = {
          entry_id: 77,
          rank: 1,
          nickname: "Calm Heron",
          points: 200,
          step_points: [50, 75, 75],
          step_labels: ["5 of 5", "5 of 5", "75"],
          total_time_seconds: 36,
        };
        const otherRow = {
          entry_id: 78,
          rank: 2,
          nickname: "Bold Finch",
          points: 180,
          step_points: [50, 60, 70],
          step_labels: ["5 of 5", "4 of 5", "70"],
          total_time_seconds: 38,
        };
        return mockJsonResponse(200, {
          day: DAILY_PACK.id,
          edition_code: DAILY_PACK.code,
          steps: DAILY_PACK.steps.map((st) => ({ name: st.name })),
          total_count: 2,
          page: 1,
          page_size: 20,
          total_pages: 1,
          entries: [meRow, otherRow],
          me: meRow,
        });
      }
      return mockJsonResponse(200, {
        day: DAILY_PACK.id,
        edition_code: DAILY_PACK.code,
        group_code: "grp_15330_2",
        entries: [
          {
            entry_id: 77,
            nickname: "Player 1234",
            answers: you.guesses,
            step_times: [10, 12, 14],
            points: 200,
            step_points: [50, 75, 75],
            step_labels: ["5 of 5", "5 of 5", "75"],
            total_time_seconds: 36,
          },
        ],
      });
    }) as typeof fetch;

    await act(async () => {
      root?.render(<ChanceGame pack={DAILY_PACK} />);
    });
    await waitForCondition(() => host.querySelector('[data-testid="public-board-row-me"]') !== null);

    const meRowEl = host.querySelector('[data-testid="public-board-row-me"]');
    expect(meRowEl?.textContent).toContain("Calm Heron");
    expect(meRowEl?.querySelector('[data-testid="public-board-you-badge"]')?.textContent).toBe("You");
    expect(host.querySelector('[data-testid="public-row-menu-77"]')).toBeNull();
    expect(host.querySelector('[data-testid="public-report-77"]')).toBeNull();
    await act(async () => {
      host.querySelector<HTMLButtonElement>('[data-testid="public-row-menu-78"]')?.click();
    });
    expect(host.querySelector('[data-testid="public-report-78"]')).not.toBeNull();
  });
});
