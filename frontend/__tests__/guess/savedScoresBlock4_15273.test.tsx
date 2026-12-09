/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

import ChanceGame from "@/app/guess/ChanceGame";
import { summarizeScoreCurve } from "@/app/guess/ScoreCurveCard";
import { emptyEntry, fullGuess } from "@/lib/guess/engine";
import { GUESS_PACK } from "@/lib/guess/pack";
import { saveBetCheckAnswer, saveGame } from "@/lib/guess/storage";
import type { GamePack } from "@/lib/guess/types";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const INVENTED_PACK: GamePack = {
  ...GUESS_PACK,
  id: "2024-11-15",
  code: "t401",
  cards: GUESS_PACK.cards.map((card, i) => ({
    ...card,
    id: `c401-${i + 1}`,
    prompt: `Invented question ${i + 1} for harbor forecast?`,
    short: `Harbor ${i + 1}`,
  })),
};

function mockJsonResponse(status: number, body: unknown): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
  } as unknown as Response;
}

async function flushUi(ms = 40) {
  await act(async () => {
    await new Promise((r) => setTimeout(r, ms));
  });
}

function makeFinishedLocalEntry(name = "Maya", entryId?: number) {
  return {
    ...emptyEntry(INVENTED_PACK, name, "here"),
    entryId,
    guesses: INVENTED_PACK.cards.map((c) => fullGuess(c)),
    times: INVENTED_PACK.steps.map(() => 10),
  };
}

describe("#15273 Block 4 — saved scores only when the board confirms them", () => {
  const origFetch = globalThis.fetch;
  let host: HTMLDivElement;
  let root: Root | null = null;

  beforeEach(() => {
    localStorage.clear();
    sessionStorage.clear();
    host = document.createElement("div");
    document.body.appendChild(host);
    root = createRoot(host);
  });

  afterEach(async () => {
    jest.restoreAllMocks();
    if (root) {
      await act(async () => {
        root?.unmount();
      });
      root = null;
    }
    host.remove();
    globalThis.fetch = origFetch;
  });

  it("shows 'Your score is on today's board.' and 'Today's saved scores' when confirmed", async () => {
    saveGame({
      packId: INVENTED_PACK.id,
      phase: "results",
      index: INVENTED_PACK.cards.length - 1,
      turn: 0,
      here: [makeFinishedLocalEntry("Maya", 501)],
      link: [],
      groupCode: null,
    });

    globalThis.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/entries")) {
        return mockJsonResponse(201, {
          day: INVENTED_PACK.id,
          edition_code: INVENTED_PACK.code,
          group_code: "grp1",
          entry_id: 501,
          entry_key: "key-501",
          entries: [
            {
              entry_id: 501,
              nickname: "Maya",
              points: 225,
              answers: INVENTED_PACK.cards.map((c) => fullGuess(c)),
              step_times: [10, 10, 10],
            },
          ],
        });
      }
      if (url.includes("/api/guess/board")) {
        return mockJsonResponse(200, {
          day: INVENTED_PACK.id,
          edition_code: INVENTED_PACK.code,
          steps: INVENTED_PACK.steps.map((s) => ({ name: s.name })),
          page: 1,
          page_size: 20,
          total_count: 1,
          total_pages: 1,
          me: {
            entry_id: 501,
            rank: 1,
            nickname: "Maya",
            points: 225,
            step_points: [50, 75, 100],
            step_labels: ["5 of 5", "5 of 5", "100"],
            total_time_seconds: 30,
          },
          entries: [],
        });
      }
      return mockJsonResponse(200, { ok: true });
    }) as typeof fetch;

    await act(async () => {
      root?.render(<ChanceGame pack={INVENTED_PACK} isLegacyPack={false} isToday={true} />);
    });
    await flushUi(80);

    expect(host.querySelector('[data-testid="results-board-context"]')?.textContent).toBe(
      "Your score is on today's board.",
    );
    expect(host.querySelector('[data-testid="public-board"]')?.textContent).toContain(
      "Today's saved scores",
    );
  });

  it("hides 'Your score is on today's board.' during pending, conflict, and failed saves and prevents duplicate retry posts", async () => {
    saveGame({
      packId: INVENTED_PACK.id,
      phase: "results",
      index: INVENTED_PACK.cards.length - 1,
      turn: 0,
      here: [makeFinishedLocalEntry("Devon")],
      link: [],
      groupCode: null,
    });

    let resolvePendingPost!: (resp: Response) => void;
    let postCalls = 0;
    let mode: "pending" | "conflict" | "error" | "second-pending" = "pending";

    globalThis.fetch = jest.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/entries")) {
        postCalls += 1;
        if (mode === "pending" || mode === "second-pending") {
          return new Promise<Response>((resolve) => {
            resolvePendingPost = resolve;
          });
        }
        if (mode === "conflict") {
          return Promise.resolve(
            mockJsonResponse(409, { detail: { reason: "nickname_refused", message: "That nickname is already taken." } }),
          );
        }
        return Promise.resolve(mockJsonResponse(500, { detail: "Server error" }));
      }
      if (url.includes("/api/guess/board")) {
        return Promise.resolve(
          mockJsonResponse(200, {
            day: INVENTED_PACK.id,
            edition_code: INVENTED_PACK.code,
            steps: INVENTED_PACK.steps.map((s) => ({ name: s.name })),
            page: 1,
            page_size: 20,
            total_count: 0,
            total_pages: 1,
            me: null,
            entries: [],
          }),
        );
      }
      return Promise.resolve(mockJsonResponse(200, { ok: true }));
    }) as typeof fetch;

    await act(async () => {
      root?.render(<ChanceGame pack={INVENTED_PACK} isLegacyPack={false} isToday={true} />);
    });
    await flushUi(50);

    // Pending: local result stays visible, board confirmation stays absent.
    expect(host.querySelector('[data-testid="results"]')).not.toBeNull();
    expect(host.querySelector('[data-testid="save-status"]')).not.toBeNull();
    expect(host.textContent).not.toContain("Your score is on today's board.");

    // Resolve pending request as a failure -> shows error UI, still no board claim.
    mode = "error";
    await act(async () => {
      resolvePendingPost(mockJsonResponse(500, { detail: "Server error" }));
    });
    await flushUi(50);
    expect(host.querySelector('[data-testid="save-error"]')).not.toBeNull();
    expect(host.textContent).not.toContain("Your score is on today's board.");

    // Double-clicking Retry while in flight sends only one request.
    const callsBeforeRetry = postCalls;
    mode = "second-pending";
    const retryBtn = host.querySelector('[data-testid="save-retry-button"]') as HTMLButtonElement | null;
    expect(retryBtn).not.toBeNull();
    await act(async () => {
      retryBtn?.click();
      retryBtn?.click();
    });
    await flushUi(40);
    expect(postCalls).toBe(callsBeforeRetry + 1);
    expect(host.textContent).not.toContain("Your score is on today's board.");

    // Resolve retry as name conflict -> conflict input shown, still no board claim.
    await act(async () => {
      resolvePendingPost(
        mockJsonResponse(409, { detail: "That nickname is already taken." }),
      );
    });
    await flushUi(50);
    expect(host.querySelector('[data-testid="conflict-name-input"]')).not.toBeNull();
    expect(host.textContent).not.toContain("Your score is on today's board.");
  });

  it("shows browser-resume note once when storage succeeds and omits it when localStorage throws", async () => {
    saveBetCheckAnswer("no");
    globalThis.fetch = jest.fn(async () => mockJsonResponse(200, { ok: true })) as typeof fetch;

    const setItemSpy = jest.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("QuotaExceededError");
    });

    await act(async () => {
      root?.render(<ChanceGame pack={INVENTED_PACK} isLegacyPack={false} isToday={true} />);
    });
    await flushUi(30);

    const startBtn = host.querySelector('[data-testid="start-button"]') as HTMLButtonElement | null;
    await act(async () => {
      startBtn?.click();
    });
    await flushUi(30);

    const optBtn = host.querySelector('[data-testid="card"] button') as HTMLButtonElement | null;
    await act(async () => {
      optBtn?.click();
    });
    await flushUi(20);
    const lockBtn = host.querySelector('[data-testid="lock-button"]') as HTMLButtonElement | null;
    await act(async () => {
      lockBtn?.click();
    });
    await flushUi(30);

    expect(host.querySelector('[data-testid="in-progress-browser-save-note"]')).toBeNull();

    setItemSpy.mockRestore();
    localStorage.clear();
    saveBetCheckAnswer("no");

    await act(async () => {
      root?.unmount();
      root = createRoot(host);
      root.render(<ChanceGame pack={INVENTED_PACK} isLegacyPack={false} isToday={true} />);
    });
    await flushUi(30);
    const startBtn2 = host.querySelector('[data-testid="start-button"]') as HTMLButtonElement | null;
    await act(async () => {
      startBtn2?.click();
    });
    await flushUi(30);
    const optBtn2 = host.querySelector('[data-testid="card"] button') as HTMLButtonElement | null;
    await act(async () => {
      optBtn2?.click();
    });
    await flushUi(20);
    const lockBtn2 = host.querySelector('[data-testid="lock-button"]') as HTMLButtonElement | null;
    await act(async () => {
      lockBtn2?.click();
    });
    await flushUi(30);

    const saveNotes = host.querySelectorAll('[data-testid="in-progress-browser-save-note"]');
    expect(saveNotes).toHaveLength(1);
    expect(saveNotes[0].textContent).toContain("Your answers are saved in this browser.");
  });

  it("keeps score-curve branches accurate for excluded own score, strictly-higher random count, and no data", () => {
    expect(summarizeScoreCurve(null, 150, 150)).toBeNull();

    const playersSummary = summarizeScoreCurve(
      {
        source: "players",
        sample_count: 3,
        player_count: 3,
        player_threshold: 2,
        player_counts: { "120": 1, "150": 1, "180": 1 },
        random_games_count: 1000,
        random_counts: {},
      },
      150,
      150,
    );
    // Excludes player's own 150 -> only [120, 180] remain -> beat 1 of 2 = 50%
    expect(playersSummary?.headline).toBe("You beat 50% of today's players");

    const randomSummary = summarizeScoreCurve(
      {
        source: "random_games",
        sample_count: 100,
        player_count: 1,
        player_threshold: 20,
        player_counts: {},
        random_games_count: 100,
        random_counts: { "140": 50, "150": 48, "160": 2 },
      },
      150,
      null,
    );
    // Strictly higher = 2 (150 ties do not count)
    expect(randomSummary?.headline).toBe(
      "Pure Luck played today's game 100 times. It beat your score 2 times.",
    );
  });
});
