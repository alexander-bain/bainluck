/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

const mockTrackEvent = jest.fn();
jest.mock("@/lib/analytics/core", () => ({
  trackEvent: (...args: unknown[]) => mockTrackEvent(...args),
}));

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

import ChanceGame from "@/app/guess/ChanceGame";
import { _resetFunnelQueueForTest } from "@/lib/funnelCount";
import { emptyEntry, stepScoreLabel, totalPoints } from "@/lib/guess/engine";
import { loadGame, saveBetCheckAnswer, saveGame } from "@/lib/guess/storage";
import type { GamePack } from "@/lib/guess/types";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

function makeFixturePack(): GamePack {
  const cards = Array.from({ length: 15 }, (_, i) => ({
    id: `fx-b11-${i + 1}`,
    kind: "side" as const,
    flavor: "side" as const,
    ours: false,
    topic: "Local",
    emoji: "⛴️",
    extras: ["🌊", "🔔"],
    prompt: `Harbor ferry schedule card ${i + 1} holds above 50%`,
    short: `Ferry ${i + 1}`,
    context: `Made-up ferry context ${i + 1}.`,
    answer: 75,
  }));
  return {
    id: "2024-11-15-fx-block11",
    code: "fb11",
    asOf: "Nov 15, 2024",
    perRound: 5,
    steps: [
      { name: "Easy", how: "Tap" },
      { name: "Medium", how: "Tap" },
      { name: "Hard", how: "Tap" },
    ],
    coinTaps: Array(15).fill(1),
    topics: ["Local"],
    cards,
  };
}

async function flushUi(rounds = 4): Promise<void> {
  for (let i = 0; i < rounds; i++) {
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
  }
}

describe("#15273 Block 11 (Call 257) — card 15 reveal goes to results in one tap", () => {
  let host: HTMLDivElement | null = null;
  let root: Root | null = null;
  const origFetch = globalThis.fetch;
  const origScrollTo = window.scrollTo;

  beforeEach(() => {
    window.localStorage.clear();
    _resetFunnelQueueForTest();
    mockTrackEvent.mockReset();
    saveBetCheckAnswer("no");
    window.scrollTo = jest.fn();
    globalThis.fetch = (async () =>
      ({
        ok: true,
        status: 200,
        json: async () => ({
          entries: [],
          total_count: 0,
          page: 1,
          page_size: 20,
          total_pages: 1,
          me: null,
          score_curve: null,
        }),
      }) as unknown as Response) as typeof fetch;
    host = document.createElement("div");
    document.body.appendChild(host);
  });

  afterEach(async () => {
    if (root) {
      await act(async () => {
        root?.unmount();
      });
      root = null;
    }
    host?.remove();
    host = null;
    globalThis.fetch = origFetch;
    window.scrollTo = origScrollTo;
  });

  it("shows 'See today's result' on card 15 reveal and jumps straight to results with Hard points and single finish telemetry", async () => {
    const pack = makeFixturePack();
    const entry = emptyEntry(pack, "Devon", "here");
    // Deliberately score 0 on Easy/Medium (wrong tap 1 vs answer 75) and full points on Hard (cards 10..14 = tap 0).
    for (let i = 0; i < 10; i++) entry.guesses[i] = 1;
    for (let i = 10; i < 15; i++) entry.guesses[i] = 0;
    entry.times = [10, 12, 14];
    const expectedHardLabel = stepScoreLabel(pack, entry, 2);
    const expectedTotal = totalPoints(pack, entry);
    expect(expectedTotal).toBeGreaterThan(0);

    saveGame({
      packId: pack.id,
      phase: "reveal",
      index: 14,
      turn: 0,
      here: [entry],
      link: [],
    });

    root = createRoot(host!);
    await act(async () => {
      root!.render(<ChanceGame pack={pack} isToday />);
    });
    await flushUi();

    const carryOn = host!.querySelector('[data-testid="carry-on"]') as HTMLButtonElement | null;
    expect(carryOn).not.toBeNull();
    await act(async () => {
      carryOn!.click();
    });
    await flushUi();

    expect(host!.querySelector('[data-testid="reveal"]')).not.toBeNull();
    const nextBtn = host!.querySelector('[data-testid="next-button"]') as HTMLButtonElement | null;
    expect(nextBtn).not.toBeNull();
    expect(nextBtn!.textContent?.trim()).toBe("See today's result");

    mockTrackEvent.mockClear();

    await act(async () => {
      nextBtn!.click();
    });
    await flushUi();

    expect(host!.querySelector('[data-testid="step-end"]')).toBeNull();
    const results = host!.querySelector('[data-testid="results"]') as HTMLElement | null;
    expect(results).not.toBeNull();

    const table = host!.querySelector('[data-testid="step-table"]') as HTMLElement | null;
    expect(table).not.toBeNull();
    expect(table!.textContent).toContain("Hard");
    expect(table!.textContent).toContain(expectedHardLabel);
    expect(table!.textContent).toContain(String(expectedTotal));

    const finishEvents = mockTrackEvent.mock.calls.filter((c) => c[0] === "guess_game_finish");
    expect(finishEvents).toHaveLength(1);
    expect(finishEvents[0][1]).toMatchObject({
      guess_day: pack.id,
      total_cards: 15,
      score_points: expectedTotal,
      total_seconds: 36,
      player_count: 1,
    });

    expect(loadGame(pack)?.phase).toBe("results");
    expect(window.localStorage.getItem("bainluck_guess_finished_any_v1")).toBe("1");
    expect(host!.querySelector('[data-testid="share"]')).not.toBeNull();
    expect(host!.querySelector('[data-testid="share-highlight-panel"]')).not.toBeNull();
    await act(async () => {
      (host!.querySelector('[data-testid="share-mode-all15"]') as HTMLButtonElement).click();
    });
    expect(host!.querySelector('[data-testid="share-panel"]')).not.toBeNull();
  });

  it("preserves step-end summaries on Easy (card 5) and Medium (card 10)", async () => {
    const pack = makeFixturePack();

    for (const [cardIndex, expectedBtn, expectedStep] of [
      [4, "See how Easy went", "1"],
      [9, "See how Medium went", "2"],
    ] as const) {
      window.localStorage.clear();
      saveBetCheckAnswer("no");
      const entry = emptyEntry(pack, "Devon", "here");
      for (let i = 0; i <= cardIndex; i++) entry.guesses[i] = 75;
      saveGame({
        packId: pack.id,
        phase: "reveal",
        index: cardIndex,
        turn: 0,
        here: [entry],
        link: [],
      });

      root = createRoot(host!);
      await act(async () => {
        root!.render(<ChanceGame pack={pack} isToday />);
      });
      await flushUi();

      const carryOn = host!.querySelector('[data-testid="carry-on"]') as HTMLButtonElement | null;
      await act(async () => {
        carryOn?.click();
      });
      await flushUi();

      const nextBtn = host!.querySelector('[data-testid="next-button"]') as HTMLButtonElement | null;
      expect(nextBtn?.textContent?.trim()).toBe(expectedBtn);

      await act(async () => {
        nextBtn!.click();
      });
      await flushUi();

      const stepEnd = host!.querySelector('[data-testid="step-end"]') as HTMLElement | null;
      expect(stepEnd).not.toBeNull();
      expect(stepEnd!.getAttribute("data-step")).toBe(expectedStep);
      expect(host!.querySelector('[data-testid="results"]')).toBeNull();

      await act(async () => {
        root?.unmount();
      });
      root = null;
    }
  });

  it("still lets an older saved game sitting on round index 14 finish to results via 'See how it ended'", async () => {
    const pack = makeFixturePack();
    const entry = emptyEntry(pack, "Maya", "here");
    for (let i = 0; i < 15; i++) entry.guesses[i] = 75;
    entry.times = [5, 5, 5];

    saveGame({
      packId: pack.id,
      phase: "round",
      index: 14,
      turn: 0,
      here: [entry],
      link: [],
    });

    root = createRoot(host!);
    await act(async () => {
      root!.render(<ChanceGame pack={pack} isToday />);
    });
    await flushUi();

    const carryOn = host!.querySelector('[data-testid="carry-on"]') as HTMLButtonElement | null;
    expect(carryOn).not.toBeNull();
    await act(async () => {
      carryOn!.click();
    });
    await flushUi();

    expect(host!.querySelector('[data-testid="step-end"]')).not.toBeNull();
    const roundBtn = host!.querySelector('[data-testid="round-button"]') as HTMLButtonElement | null;
    expect(roundBtn).not.toBeNull();
    expect(roundBtn!.textContent?.trim()).toBe("See how it ended");

    mockTrackEvent.mockClear();
    await act(async () => {
      roundBtn!.click();
    });
    await flushUi();

    expect(host!.querySelector('[data-testid="results"]')).not.toBeNull();
    const finishEvents = mockTrackEvent.mock.calls.filter((c) => c[0] === "guess_game_finish");
    expect(finishEvents).toHaveLength(1);
  });
});
