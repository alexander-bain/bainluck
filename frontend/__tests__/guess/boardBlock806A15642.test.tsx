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
import {
  addBlockedBoardName,
  clearAllGuessDeviceData,
  loadBlockedBoardNames,
  removeBlockedBoardName,
  saveGame,
} from "@/lib/guess/storage";
import type { GamePack } from "@/lib/guess/types";

// On a loaded hosted machine these tests need longer than jest's own 5 seconds (#14722).
jest.setTimeout(30_000);

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const DAY_ONE_PACK: GamePack = { ...GUESS_PACK, id: "2025-06-15", code: "p097" };
const DAY_TWO_PACK: GamePack = { ...GUESS_PACK, id: "2025-06-16", code: "p098" };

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

describe("#15642 (Decision 806: A / Call 366) — device-only Block on board rows", () => {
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

  function seedFinishedPlayer(pack: GamePack, groupCode: string, answers: number[], times: number[]) {
    const mine = emptyEntry(pack, "Devon", "here");
    mine.entryId = 101;
    mine.guesses = answers;
    mine.times = times;
    saveGame({
      packId: pack.id,
      groupCode,
      joinedGroups: [groupCode],
      phase: "results",
      index: pack.cards.length - 1,
      turn: 0,
      here: [mine],
      link: [],
    });
  }

  it("persists blocked typed names on device only, ignores You/Pure Luck, and clears in clearAllGuessDeviceData", () => {
    expect(loadBlockedBoardNames()).toEqual([]);
    expect(addBlockedBoardName("You")).toEqual([]);
    expect(addBlockedBoardName("Pure Luck")).toEqual([]);

    expect(addBlockedBoardName("  Maya ")).toEqual(["Maya"]);
    expect(addBlockedBoardName("maya")).toEqual(["Maya"]);
    expect(loadBlockedBoardNames()).toEqual(["Maya"]);

    expect(removeBlockedBoardName("MAYA")).toEqual([]);
    expect(loadBlockedBoardNames()).toEqual([]);

    addBlockedBoardName("Maya");
    window.localStorage.setItem("bainluck_guess_player_name_v1", "Devon");
    clearAllGuessDeviceData();
    expect(loadBlockedBoardNames()).toEqual([]);
    expect(window.localStorage.getItem("bainluck_guess_blocked_names_v1")).toBeNull();
    expect(window.localStorage.getItem("bainluck_guess_player_name_v1")).toBeNull();
  });

  it("blocks a typed name with zero server calls, hides it across group and public boards and across days, and supports undo", async () => {
    const myAnswers = DAY_ONE_PACK.cards.map((c) => fullGuess(c));
    const times = DAY_ONE_PACK.cards.map(() => 3);
    const groupOne = "grp806a01";
    const groupTwo = "grp806a02";
    seedFinishedPlayer(DAY_ONE_PACK, groupOne, myAnswers, times);

    const fetchCalls: string[] = [];
    globalThis.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input instanceof URL ? input.toString() : input.url;
      fetchCalls.push(url);
      if (url.includes(`/api/guess/groups/${groupOne}`)) {
        return mockJsonResponse(200, {
          day: DAY_ONE_PACK.id,
          group_code: groupOne,
          entries: [
            { entry_id: 101, nickname: "Devon", answers: myAnswers, step_times: times },
            { entry_id: 202, nickname: "Maya", answers: myAnswers, step_times: times },
            { entry_id: 203, nickname: "Jordan", answers: myAnswers, step_times: times },
          ],
        });
      }
      if (url.includes(`/api/guess/groups/${groupTwo}`)) {
        return mockJsonResponse(200, {
          day: DAY_TWO_PACK.id,
          group_code: groupTwo,
          entries: [
            { entry_id: 101, nickname: "Devon", answers: myAnswers, step_times: times },
            { entry_id: 302, nickname: "maya", answers: myAnswers, step_times: times },
          ],
        });
      }
      if (url.includes("/api/guess/board?")) {
        const isDayTwo = url.includes(`day=${DAY_TWO_PACK.id}`);
        return mockJsonResponse(200, {
          day: isDayTwo ? DAY_TWO_PACK.id : DAY_ONE_PACK.id,
          total_count: 4,
          page: 1,
          per_page: 25,
          total_pages: 1,
          me: {
            entry_id: 101,
            rank: 1,
            nickname: "Devon",
            points: 300,
            is_signed_in: false,
            step_points: [100, 100, 100],
            step_labels: ["3/3", "3/3", "3/3"],
          },
          entries: [
            {
              entry_id: 101,
              rank: 1,
              nickname: "Devon",
              points: 300,
              is_signed_in: false,
              step_points: [100, 100, 100],
              step_labels: ["3/3", "3/3", "3/3"],
            },
            {
              entry_id: isDayTwo ? 302 : 202,
              rank: 2,
              nickname: isDayTwo ? "maya" : "Maya",
              points: 250,
              is_signed_in: false,
              step_points: [80, 90, 80],
              step_labels: ["2/3", "3/3", "2/3"],
            },
            {
              entry_id: 203,
              rank: 3,
              nickname: "Jordan",
              points: 210,
              is_signed_in: false,
              step_points: [70, 70, 70],
              step_labels: ["2/3", "2/3", "2/3"],
            },
            {
              entry_id: 204,
              rank: 4,
              nickname: "Taylor",
              points: 180,
              is_signed_in: false,
              step_points: [60, 60, 60],
              step_labels: ["2/3", "2/3", "2/3"],
            },
          ],
          pure_luck: null,
        });
      }
      if (url.includes("/api/guess/return-forecast")) {
        return mockJsonResponse(200, { shown: false, bucket: null });
      }
      return mockJsonResponse(200, {});
    }) as typeof fetch;

    await act(async () => {
      root!.render(
        <ChanceGame pack={DAY_ONE_PACK} isToday={false} initialGroupCode={groupOne} />,
      );
    });
    await waitForCondition(() => Boolean(host.querySelector('[data-testid="group-row-menu-202"]')));

    // Own row has no menu; Maya's group row has menu with Block.
    expect(host.querySelector('[data-testid="group-row-menu-101"]')).toBeNull();
    const callsBeforeBlock = fetchCalls.length;

    await act(async () => {
      (host.querySelector('[data-testid="group-row-menu-202"]') as HTMLButtonElement).click();
    });
    const blockBtn = host.querySelector('[data-testid="group-block-202"]') as HTMLButtonElement;
    expect(blockBtn).not.toBeNull();
    expect(blockBtn.textContent).toBe("Block");

    await act(async () => {
      blockBtn.click();
    });
    await flushUi();

    // Zero network requests on Block.
    expect(fetchCalls.length).toBe(callsBeforeBlock);
    expect(loadBlockedBoardNames()).toEqual(["Maya"]);

    // Hidden completely from group board and results context line, other rows preserved.
    const stepTable = host.querySelector('[data-testid="step-table"]')!;
    expect(stepTable.textContent).not.toContain("Maya");
    expect(host.querySelector('[data-testid="results-board-context"]')?.textContent ?? "").not.toContain("Maya");
    expect(stepTable.textContent).toContain("Jordan");
    expect(stepTable.textContent).toContain("Devon");
    expect(stepTable.textContent).toContain("1 name hidden on this device.");
    expect(host.querySelector('[data-testid="group-unblock"]')).not.toBeNull();

    // Also hidden in public board when expanded.
    await act(async () => {
      (host.querySelector('[data-testid="results-more-details-toggle"]') as HTMLElement).click();
    });
    await waitForCondition(() => Boolean(host.querySelector('[data-testid="public-board-table"]')));
    const pubTable = host.querySelector('[data-testid="public-board-table"]')!;
    expect(pubTable.textContent).not.toContain("Maya");
    expect(pubTable.textContent).toContain("Jordan");
    expect(pubTable.textContent).toContain("Taylor");

    // Block Taylor from the public board row menu as well.
    await act(async () => {
      (host.querySelector('[data-testid="public-row-menu-204"]') as HTMLButtonElement).click();
    });
    const pubBlockBtn = host.querySelector('[data-testid="public-block-204"]') as HTMLButtonElement;
    expect(pubBlockBtn).not.toBeNull();
    await act(async () => {
      pubBlockBtn.click();
    });
    await flushUi();
    expect(host.querySelector('[data-testid="public-board-table"]')!.textContent).not.toContain("Taylor");
    expect(loadBlockedBoardNames()).toEqual(["Maya", "Taylor"]);

    // Still hidden on a later day's boards even under different casing ("maya").
    seedFinishedPlayer(DAY_TWO_PACK, groupTwo, myAnswers, times);
    await act(async () => {
      root!.render(
        <ChanceGame pack={DAY_TWO_PACK} isToday={true} initialGroupCode={groupTwo} />,
      );
    });
    await waitForCondition(() => Boolean(host.querySelector('[data-testid="group-unblock"]')));
    expect(host.querySelector('[data-testid="step-table"]')!.textContent).not.toContain("maya");

    // Unblock restores Maya immediately without network calls (leaving Taylor blocked on device).
    const callsBeforeUndo = fetchCalls.length;
    await act(async () => {
      (host.querySelector('[data-testid="group-unblock"]') as HTMLButtonElement).click();
    });
    await flushUi();
    expect(fetchCalls.length).toBe(callsBeforeUndo);
    expect(loadBlockedBoardNames()).toEqual(["Taylor"]);
    expect(host.querySelector('[data-testid="step-table"]')!.textContent).toContain("maya");

    // Clean up Taylor via device-blocked undo strip inside More details.
    await act(async () => {
      (host.querySelector('[data-testid="results-more-details-toggle"]') as HTMLElement).click();
    });
    await waitForCondition(() => Boolean(host.querySelector('[data-testid="device-unblock"]')));
    await act(async () => {
      (host.querySelector('[data-testid="device-unblock"]') as HTMLButtonElement).click();
    });
    await flushUi();
    expect(loadBlockedBoardNames()).toEqual([]);
    expect(host.querySelector('[data-testid="public-board-table"]')!.textContent).toContain("Taylor");
  }, 20_000);

  it("plays a group game end to end with a blocked name present and prints it on no screen (Call 370 Rule 4)", async () => {
    addBlockedBoardName("Maya");
    const groupCode = "grp370rule4";
    window.history.replaceState(null, "", `/guess?group=${groupCode}&n=Maya`);
    const blockedAnswers = DAY_ONE_PACK.cards.map((c) => fullGuess(c));
    const friendAnswers = DAY_ONE_PACK.cards.map((c) => fullGuess(c));
    const times = DAY_ONE_PACK.cards.map(() => 3);

    globalThis.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input instanceof URL ? input.toString() : input.url;
      const method = (init?.method ?? "GET").toUpperCase();
      if (url.includes(`/api/guess/groups/${groupCode}`) && method === "GET") {
        return mockJsonResponse(200, {
          day: DAY_ONE_PACK.id,
          group_code: groupCode,
          entries: [
            { entry_id: 202, nickname: "Maya", answers: blockedAnswers, step_times: times },
            { entry_id: 203, nickname: "Jordan", answers: friendAnswers, step_times: times },
          ],
        });
      }
      if (url.includes("/api/guess/entries") && method === "POST") {
        return mockJsonResponse(201, {
          entry_id: 301,
          entry_key: "secret-k-301",
          day: DAY_ONE_PACK.id,
          group_code: groupCode,
          board: {
            day: DAY_ONE_PACK.id,
            steps: DAY_ONE_PACK.steps.map((s) => ({ name: s.name })),
            total_count: 3,
            page: 1,
            page_size: 20,
            total_pages: 1,
            entries: [
              { entry_id: 202, rank: 1, nickname: "Maya", points: 100, step_points: [40, 30, 30], step_labels: ["40", "30", "30"], total_time_seconds: 45 },
              { entry_id: 203, rank: 2, nickname: "Jordan", points: 90, step_points: [35, 30, 25], step_labels: ["35", "30", "25"], total_time_seconds: 45 },
              { entry_id: 301, rank: 3, nickname: "You", points: 80, step_points: [30, 25, 25], step_labels: ["30", "25", "25"], total_time_seconds: 45 },
            ],
            me: { entry_id: 301, rank: 3, nickname: "You", points: 80, step_points: [30, 25, 25], step_labels: ["30", "25", "25"], total_time_seconds: 45 },
            pure_luck: { nickname: "Pure Luck", is_pure_luck: true, points: 70, step_points: [25, 25, 20], step_labels: ["25", "25", "20"], total_time_seconds: 0 },
          },
        });
      }
      if (url.includes("/api/guess/board")) {
        return mockJsonResponse(200, {
          day: DAY_ONE_PACK.id,
          steps: DAY_ONE_PACK.steps.map((s) => ({ name: s.name })),
          total_count: 3,
          page: 1,
          page_size: 20,
          total_pages: 1,
          entries: [
            { entry_id: 202, rank: 1, nickname: "Maya", points: 100, step_points: [40, 30, 30], step_labels: ["40", "30", "30"], total_time_seconds: 45 },
            { entry_id: 203, rank: 2, nickname: "Jordan", points: 90, step_points: [35, 30, 25], step_labels: ["35", "30", "25"], total_time_seconds: 45 },
            { entry_id: 301, rank: 3, nickname: "You", points: 80, step_points: [30, 25, 25], step_labels: ["30", "25", "25"], total_time_seconds: 45 },
          ],
          me: { entry_id: 301, rank: 3, nickname: "You", points: 80, step_points: [30, 25, 25], step_labels: ["30", "25", "25"], total_time_seconds: 45 },
          pure_luck: { nickname: "Pure Luck", is_pure_luck: true, points: 70, step_points: [25, 25, 20], step_labels: ["25", "25", "20"], total_time_seconds: 0 },
        });
      }
      if (url.includes("/api/guess/return-forecast")) {
        return mockJsonResponse(200, { shown: false });
      }
      return mockJsonResponse(404, {});
    }) as typeof fetch;

    await act(async () => {
      root!.render(
        <ChanceGame pack={DAY_ONE_PACK} isToday={true} initialGroupCode={groupCode} />,
      );
    });
    const visibleUiText = (rootEl: HTMLElement): string => {
      const clone = rootEl.cloneNode(true) as HTMLElement;
      clone.querySelectorAll('[data-testid$="-send-game"], [data-testid="share"]').forEach((el) => el.remove());
      return (clone.textContent ?? "").toLowerCase();
    };

    await waitForCondition(
      () =>
        Boolean(host.querySelector('[data-testid="start-button"]')) &&
        (
          (
            host.querySelector('[data-testid="home-send-game-panel-text"]') as
              | HTMLTextAreaElement
              | null
          )?.value?.toLowerCase() ?? ""
        ).includes("maya"),
    );
    expect(
      (
        host.querySelector('[data-testid="home-send-game-panel-text"]') as HTMLTextAreaElement | null
      )?.value?.toLowerCase() ?? "",
    ).toContain("maya");
    expect(visibleUiText(host)).not.toContain("maya");

    await act(async () => {
      (host.querySelector('[data-testid="start-button"]') as HTMLButtonElement).click();
    });
    await flushUi();
    const betCheckNo = host.querySelector('[data-testid="bet-check-no"]') as HTMLButtonElement | null;
    if (betCheckNo) {
      await act(async () => {
        betCheckNo.click();
      });
      await flushUi();
    }

    let tapNoteCount = 0;
    let inPlayGraphsCount = 0;
    let stepEndGraphsCount = 0;

    for (let cardIdx = 0; cardIdx < DAY_ONE_PACK.cards.length; cardIdx += 1) {
      await waitForCondition(() => Boolean(host.querySelector('[data-testid="card"]')));
      expect(visibleUiText(host)).not.toContain("maya");

      if (cardIdx === 1) {
        const graphToggle = host.querySelector('[data-testid="board-chip-toggle"]') as HTMLButtonElement | null;
        if (graphToggle && !host.querySelector('[data-testid="board-graphs-panel"]')) {
          await act(async () => {
            graphToggle.click();
          });
          await flushUi();
        }
        if (host.querySelector('[data-testid="board-graphs-panel"]')) {
          inPlayGraphsCount += 1;
          expect(visibleUiText(host)).not.toContain("maya");
        }
      }

      const tapOption = host.querySelector('[data-testid="card"] button') as HTMLButtonElement | null;
      if (tapOption) {
        await act(async () => {
          tapOption.click();
        });
        await flushUi();
      }
      await act(async () => {
        (host.querySelector('[data-testid="lock-button"]') as HTMLButtonElement).click();
      });
      await waitForCondition(() => Boolean(host.querySelector('[data-testid="reveal"]')));
      if (host.querySelector('[data-testid="tap-note"]')) {
        tapNoteCount += 1;
      }
      expect(visibleUiText(host)).not.toContain("maya");

      await act(async () => {
        (host.querySelector('[data-testid="next-button"]') as HTMLButtonElement).click();
      });
      await flushUi();

      if (host.querySelector('[data-testid="step-end-screen"]')) {
        if (host.querySelector('[data-testid="step-end-graphs"]')) {
          stepEndGraphsCount += 1;
        }
        expect(visibleUiText(host)).not.toContain("maya");
        await act(async () => {
          (host.querySelector('[data-testid="round-button"]') as HTMLButtonElement).click();
        });
        await flushUi();
      }
    }

    await waitForCondition(() => Boolean(host.querySelector('[data-testid="step-table"]')));
    expect(visibleUiText(host)).not.toContain("maya");
    expect(host.querySelector('[data-testid="step-table"]')!.textContent).toContain("Jordan");

    const moreBtn = host.querySelector('[data-testid="results-more-details-toggle"]') as HTMLButtonElement | null;
    if (moreBtn) {
      await act(async () => {
        moreBtn.click();
      });
      await waitForCondition(() => Boolean(host.querySelector('[data-testid="public-board-table"]')));
    }
    expect(visibleUiText(host)).not.toContain("maya");
    expect(tapNoteCount).toBeGreaterThan(0);
    expect(inPlayGraphsCount).toBeGreaterThan(0);
    expect(stepEndGraphsCount).toBeGreaterThan(0);
  }, 20_000);
});
