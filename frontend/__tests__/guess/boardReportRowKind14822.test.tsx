/** @jest-environment jsdom */
/**
 * #14822 Row 09 — Report is decided by what kind of row it is (human vs house),
 * never by the name on it:
 *  - A human row carrying the house name ("Pure Luck") gets Report (unless it is
 *    the viewer's own row; Ruling 666: A stays) and renders a dot rather than
 *    PureLuckFace.
 *  - The house's own row never shows Report.
 *  - A group with one player still renders that player's row in StepTable.
 */
import React, { act } from "react";
import { createRoot } from "react-dom/client";

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

import ChanceGame from "@/app/guess/ChanceGame";
import { COIN_NAME, emptyEntry, fullGuess } from "@/lib/guess/engine";
import { GUESS_PACK } from "@/lib/guess/pack";
import { saveGame } from "@/lib/guess/storage";
import type { GamePack } from "@/lib/guess/types";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const DAILY_PACK: GamePack = { ...GUESS_PACK, id: "2025-06-15", code: "p14822" };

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

describe("#14822 Row 09 — Report by kind of row, never by name", () => {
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

  it("shows Report on another human row named Pure Luck (group + public), never on house or own row, and keeps a 1-player group row visible", async () => {
    const groupCode = "grp14822r9";
    const mine = emptyEntry(DAILY_PACK, "Maya", "here");
    mine.entryId = 201;
    mine.guesses = DAILY_PACK.cards.map((c) => fullGuess(c));
    mine.times = DAILY_PACK.steps.map((_, idx) => idx + 9.5);
    saveGame({
      packId: DAILY_PACK.id,
      groupCode,
      joinedGroups: [groupCode],
      phase: "results",
      index: DAILY_PACK.cards.length - 1,
      turn: 0,
      here: [mine],
      link: [],
    });

    const otherGuesses = DAILY_PACK.cards.map((c) => fullGuess(c));

    globalThis.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes(`/api/guess/groups/${groupCode}`)) {
        return mockJsonResponse(200, {
          day: DAILY_PACK.id,
          edition_code: DAILY_PACK.code,
          group_code: groupCode,
          entries: [
            {
              entry_id: 201,
              nickname: "Maya",
              answers: mine.guesses,
              step_times: mine.times,
              points: 80,
              step_points: [26, 27, 27],
              total_time_seconds: 31.5,
            },
            {
              entry_id: 202,
              nickname: COIN_NAME,
              answers: otherGuesses,
              step_times: mine.times,
              points: 75,
              step_points: [25, 25, 25],
              total_time_seconds: 31.5,
            },
          ],
        });
      }
      if (url.includes("/api/guess/board")) {
        return mockJsonResponse(200, {
          day: DAILY_PACK.id,
          edition_code: DAILY_PACK.code,
          steps: DAILY_PACK.steps.map((s) => ({ name: s.name })),
          page: 1,
          page_size: 20,
          total_pages: 1,
          total_count: 3,
          me: {
            entry_id: 201,
            nickname: "Maya",
            points: 80,
            rank: 1,
            step_points: [26, 27, 27],
            step_labels: ["26", "27", "27"],
            total_time_seconds: 31.5,
          },
          entries: [
            {
              entry_id: 201,
              nickname: "Maya",
              points: 80,
              rank: 1,
              step_points: [26, 27, 27],
              step_labels: ["26", "27", "27"],
              total_time_seconds: 31.5,
            },
            {
              entry_id: 202,
              nickname: COIN_NAME,
              points: 75,
              rank: 2,
              step_points: [25, 25, 25],
              step_labels: ["25", "25", "25"],
              total_time_seconds: 31.5,
            },
            {
              entry_id: 203,
              nickname: "Sam",
              points: 70,
              rank: 3,
              step_points: [20, 25, 25],
              step_labels: ["20", "25", "25"],
              total_time_seconds: 35,
            },
          ],
          pure_luck: {
            nickname: COIN_NAME,
            is_pure_luck: true,
            points: 60,
            rank: 3,
            step_points: [20, 20, 20],
            step_labels: ["20", "20", "20"],
          },
        });
      }
      return mockJsonResponse(200, {});
    }) as unknown as typeof fetch;

    await act(async () => {
      root?.render(<ChanceGame pack={DAILY_PACK} initialGroupCode={groupCode} isLegacyPack={false} isToday={true} />);
    });
    await flushUi(8);

    const stepTable = host.querySelector('[data-testid="step-table"]');
    expect(stepTable).not.toBeNull();
    expect(stepTable!.querySelectorAll(`button[aria-label="Report ${COIN_NAME}"]`)).toHaveLength(0);
    await act(async () => {
      stepTable!.querySelector<HTMLButtonElement>(`button[aria-label="More options for ${COIN_NAME}"]`)?.click();
    });
    const reportBtnsInGroup = stepTable!.querySelectorAll(`button[aria-label="Report ${COIN_NAME}"]`);
    // Human "Pure Luck" row gets Report behind its menu; the house's own row does not -> exactly 1 menu + Report button.
    expect(reportBtnsInGroup).toHaveLength(1);
    expect(stepTable!.querySelector('button[aria-label="More options for Maya"]')).toBeNull();
    // Human "Pure Luck" renders a colored dot, while only the house row renders PureLuckFace inside StepTable.
    expect(stepTable!.querySelectorAll("span.rounded-full")).toHaveLength(2);
    expect(stepTable!.querySelectorAll("img")).toHaveLength(1);

    const publicBoard = host.querySelector('[data-testid="public-board"]');
    expect(publicBoard).not.toBeNull();
    expect(publicBoard!.querySelectorAll(`button[aria-label="Report ${COIN_NAME}"]`)).toHaveLength(0);
    await act(async () => {
      publicBoard!.querySelector<HTMLButtonElement>(`button[aria-label="More options for ${COIN_NAME}"]`)?.click();
    });
    const reportBtnsInPublic = publicBoard!.querySelectorAll(`button[aria-label="Report ${COIN_NAME}"]`);
    // Human "Pure Luck" row gets Report behind its menu; public Pure Luck house row does not -> exactly 1.
    expect(reportBtnsInPublic).toHaveLength(1);
    expect(publicBoard!.querySelector('button[aria-label="More options for Maya"]')).toBeNull();
  });

  it("still shows the player's own row in a group with one player", async () => {
    const groupCode = "grp14822one";
    const mine = emptyEntry(DAILY_PACK, "Devon", "here");
    mine.entryId = 301;
    mine.guesses = DAILY_PACK.cards.map((c) => fullGuess(c));
    mine.times = DAILY_PACK.steps.map((_, idx) => idx + 10);
    saveGame({
      packId: DAILY_PACK.id,
      groupCode,
      joinedGroups: [groupCode],
      phase: "results",
      index: DAILY_PACK.cards.length - 1,
      turn: 0,
      here: [mine],
      link: [],
    });

    globalThis.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes(`/api/guess/groups/${groupCode}`)) {
        return mockJsonResponse(200, {
          code: groupCode,
          pack_id: DAILY_PACK.id,
          entries: [
            {
              entry_id: 301,
              nickname: "Devon",
              guesses: mine.guesses,
              times: mine.times,
              points: 80,
              created_at: "2024-11-15T12:00:00Z",
            },
          ],
        });
      }
      if (url.includes("/api/guess/board?")) {
        return mockJsonResponse(200, {
          pack_id: DAILY_PACK.id,
          page: 1,
          total_pages: 1,
          total_count: 1,
          me: { entry_id: 301, nickname: "Devon", points: 80, rank: 1, step_points: [10, 10, 10] },
          entries: [{ entry_id: 301, nickname: "Devon", points: 80, rank: 1, step_points: [10, 10, 10] }],
          pure_luck: null,
        });
      }
      return mockJsonResponse(200, {});
    }) as unknown as typeof fetch;

    await act(async () => {
      root?.render(<ChanceGame pack={DAILY_PACK} initialGroupCode={groupCode} isLegacyPack={false} isToday={true} />);
    });
    await flushUi(8);

    const stepTable = host.querySelector('[data-testid="step-table"]');
    expect(stepTable).not.toBeNull();
    expect(stepTable!.textContent).toContain("Devon");
    expect(stepTable!.querySelector('tr[data-testid="step-table-row-me"]')).not.toBeNull();
    expect(stepTable!.querySelector('button[aria-label="Report Devon"]')).toBeNull();
  });
});
