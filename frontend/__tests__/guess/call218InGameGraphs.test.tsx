/** @jest-environment jsdom */
/**
 * Call 218 on the website:
 *  1. The two between-step screens (after Easy card 5 and after Medium card 10)
 *     draw both LineChart graphs so far under the totals sentence, cut to the
 *     cards played (`card 5` and `card 10`). Hard's end screen does not draw
 *     them because "See how it ended" goes straight to Results.
 *  2. On any card after the first (`index > 0`), tapping either score chip
 *     above the card opens both graphs cut to `done` cards, and a second tap
 *     closes them. Card 1 (`index === 0`) has no toggle button and opens nothing.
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

jest.mock("@/components/AuthProvider", () => ({
  __esModule: true,
  useOptionalAuthContext: () => null,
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
import { emptyEntry, fullGuess } from "@/lib/guess/engine";
import { GUESS_PACK } from "@/lib/guess/pack";
import { saveBetCheckAnswer, saveGame } from "@/lib/guess/storage";
import type { GamePack } from "@/lib/guess/types";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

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
    });
  }
}

describe("Call 218 in-game and between-step graphs on website", () => {
  let host: HTMLDivElement;
  let root: Root | null = null;
  const pack: GamePack = { ...GUESS_PACK, id: "2025-11-15", code: "p145" };

  beforeEach(() => {
    window.localStorage.clear();
    host = document.createElement("div");
    document.body.appendChild(host);
    window.scrollTo = jest.fn();
    global.fetch = jest.fn(async () =>
      mockJsonResponse(200, { entries: [] }),
    ) as typeof fetch;
  });

  afterEach(async () => {
    if (root) {
      await act(async () => {
        root?.unmount();
      });
      root = null;
    }
    host.remove();
    jest.restoreAllMocks();
  });

  test("Card 1 has no score-chip toggle; Card 2+ toggles both graphs cut to cards played on tap", async () => {
    saveBetCheckAnswer("no");

    await act(async () => {
      root = createRoot(host);
      root.render(<ChanceGame pack={pack} initialGroupCode={null} isLegacyPack={false} isToday={true} />);
    });
    await flushUi();

    await act(async () => {
      (host.querySelector('[data-testid="start-button"]') as HTMLButtonElement).click();
    });
    await flushUi();

    // Card 1: no toggle button on score chips
    expect(host.querySelector('[data-testid="board-chip-toggle"]')).toBeNull();
    expect(host.querySelector('[data-testid="board-graphs-panel"]')).toBeNull();

    // Play card 1 -> advance to card 2
    await act(async () => {
      (host.querySelector('[data-testid="tap-0"]') as HTMLButtonElement).click();
    });
    await act(async () => {
      (host.querySelector('[data-testid="lock-button"]') as HTMLButtonElement).click();
    });
    await flushUi();
    await act(async () => {
      (host.querySelector('[data-testid="next-button"]') as HTMLButtonElement).click();
    });
    await flushUi();

    // Card 2 play phase (1 card played): score chip is a toggle button
    const toggleBtn = host.querySelector('[data-testid="board-chip-toggle"]') as HTMLButtonElement;
    expect(toggleBtn).not.toBeNull();
    expect(toggleBtn.getAttribute("aria-expanded")).toBe("false");
    expect(host.querySelector('[data-testid="board-graphs-panel"]')).toBeNull();

    // Tap opens both charts cut to 1 card played
    await act(async () => {
      toggleBtn.click();
    });
    await flushUi();

    const panel = host.querySelector('[data-testid="board-graphs-panel"]');
    expect(panel).not.toBeNull();
    expect(toggleBtn.getAttribute("aria-expanded")).toBe("true");
    expect(panel?.textContent).toContain("Points, card by card");
    expect(panel?.textContent).toContain("Chance of winning, card by card");
    expect(panel?.textContent).toContain("card 1");
    expect(panel?.textContent).not.toContain("card 2");

    // Second tap on any score chip closes them
    const secondChip = host.querySelector('[data-testid="board-chip-1"]') as HTMLButtonElement;
    expect(secondChip).not.toBeNull();
    await act(async () => {
      secondChip.click();
    });
    await flushUi();

    expect(host.querySelector('[data-testid="board-graphs-panel"]')).toBeNull();
    expect(toggleBtn.getAttribute("aria-expanded")).toBe("false");

    // Lock card 2 -> reveal phase (`done = 2`): tapping opens graphs up to `card 2`
    await act(async () => {
      (host.querySelector('[data-testid="tap-0"]') as HTMLButtonElement).click();
    });
    await act(async () => {
      (host.querySelector('[data-testid="lock-button"]') as HTMLButtonElement).click();
    });
    await flushUi();

    const revealToggle = host.querySelector('[data-testid="board-chip-toggle"]') as HTMLButtonElement;
    await act(async () => {
      revealToggle.click();
    });
    await flushUi();
    const revealPanel = host.querySelector('[data-testid="board-graphs-panel"]');
    expect(revealPanel?.textContent).toContain("card 2");
    expect(revealPanel?.textContent).not.toContain("card 3");
  });

  test("Between-step screens after Easy (5) and Medium (10) render both graphs under totals; Hard end (15) does not", async () => {
    saveBetCheckAnswer("no");

    const checkRoundGraphs = async (index: number, expectedCardLabel: string | null) => {
      if (root) {
        await act(async () => {
          root?.unmount();
        });
        root = null;
      }
      window.localStorage.clear();
      saveBetCheckAnswer("no");
      const entry = emptyEntry(pack, "You", "here");
      for (let i = 0; i <= index; i += 1) {
        entry.guesses[i] = fullGuess(pack.cards[i]);
      }
      saveGame({
        packId: pack.id,
        phase: "round",
        index,
        turn: 0,
        here: [entry],
        link: [],
      });

      await act(async () => {
        root = createRoot(host);
        root.render(<ChanceGame pack={pack} initialGroupCode={null} isLegacyPack={false} isToday={true} />);
      });
      await flushUi();

      const carryOn = host.querySelector('[data-testid="carry-on"]') as HTMLButtonElement | null;
      if (carryOn) {
        await act(async () => {
          carryOn.click();
        });
        await flushUi();
      }

      expect(host.querySelector('[data-testid="step-end"]')).not.toBeNull();
      const totals = host.querySelector('[data-testid="step-running-totals"]');
      const graphs = host.querySelector('[data-testid="step-end-graphs"]');
      if (expectedCardLabel === null) {
        expect(graphs).toBeNull();
      } else {
        expect(totals).not.toBeNull();
        expect(graphs).not.toBeNull();
        expect(graphs?.textContent).toContain("Points, card by card");
        expect(graphs?.textContent).toContain("Chance of winning, card by card");
        expect(graphs?.textContent).toContain(expectedCardLabel);
        expect(graphs?.textContent).not.toContain("card 15");
        // Button and instruction come straight after totals; graphs sit under them
        const roundBtn = host.querySelector('[data-testid="round-button"]');
        const nextInstruction = host.querySelector('[data-testid="next-round-instruction"]');
        expect(roundBtn).not.toBeNull();
        expect(nextInstruction).not.toBeNull();
        expect(
          Boolean(totals!.compareDocumentPosition(roundBtn!) & Node.DOCUMENT_POSITION_FOLLOWING),
        ).toBe(true);
        expect(
          Boolean(roundBtn!.compareDocumentPosition(nextInstruction!) & Node.DOCUMENT_POSITION_FOLLOWING),
        ).toBe(true);
        expect(
          Boolean(nextInstruction!.compareDocumentPosition(graphs!) & Node.DOCUMENT_POSITION_FOLLOWING),
        ).toBe(true);
      }
    };

    await checkRoundGraphs(4, "card 5");
    await checkRoundGraphs(9, "card 10");
    await checkRoundGraphs(14, null);
  });
});
