/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

jest.mock("@/lib/analytics/core", () => ({
  trackEvent: jest.fn(),
}));

import ChanceGame from "@/app/guess/ChanceGame";
import { saveBetCheckAnswer } from "@/lib/guess/storage";
import type { GamePack } from "@/lib/guess/types";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

function makeFixturePack(): GamePack {
  const cards = Array.from({ length: 15 }, (_, i) => ({
    id: `fx-chip-${i + 1}`,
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
    id: "2026-12-08-fx-15130",
    code: "fx2",
    asOf: "Tue Dec 8, 5:20 AM PT",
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

async function flushUi(rounds = 3): Promise<void> {
  for (let i = 0; i < rounds; i++) {
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
  }
}

describe("#15130 two score chips keep one stable layout for the whole game", () => {
  let host: HTMLDivElement | null = null;
  let root: Root | null = null;
  const origFetch = globalThis.fetch;
  const origScrollTo = window.scrollTo;

  beforeEach(() => {
    window.localStorage.clear();
    saveBetCheckAnswer("no");
    window.scrollTo = jest.fn();
    globalThis.fetch = (async () =>
      ({
        ok: true,
        status: 200,
        json: async () => ({ entries: [], total_count: 0, page: 1, page_size: 20, total_pages: 1, me: null }),
      }) as unknown as Response) as typeof fetch;
    host = document.createElement("div");
    document.body.appendChild(host);
  });

  afterEach(() => {
    if (root) {
      act(() => {
        root?.unmount();
      });
      root = null;
    }
    host?.remove();
    host = null;
    globalThis.fetch = origFetch;
    window.scrollTo = origScrollTo;
  });

  it("uses a 2-column grid for 2-player boards on card 1 and keeps both chips toggling graphs after scores grow", async () => {
    const pack = makeFixturePack();
    root = createRoot(host!);
    await act(async () => {
      root!.render(<ChanceGame pack={pack} isToday />);
    });
    await flushUi();

    await act(async () => {
      host!.querySelector<HTMLButtonElement>('[data-testid="start-button"]')?.click();
    });
    await flushUi();

    const boardCard1 = host!.querySelector('[data-testid="board"]')!;
    expect(boardCard1).not.toBeNull();
    expect(boardCard1.className).toContain("flex-wrap");
    expect(boardCard1.children).toHaveLength(2);
    expect(boardCard1.children[0].className).toContain("flex-1 basis-0 min-w-0");
    expect(boardCard1.children[1].className).toContain("flex-1 basis-0 min-w-0");
    expect(boardCard1.textContent).toContain("You");
    expect(boardCard1.textContent).toContain("Pure Luck");

    // Play 2 cards so both toggle buttons are interactive and scores reach 2 digits.
    for (let i = 0; i < 2; i++) {
      await act(async () => {
        host!.querySelector<HTMLButtonElement>('[data-testid="tap-0"]')?.click();
      });
      await flushUi();
      await act(async () => {
        host!.querySelector<HTMLButtonElement>('[data-testid="lock-button"]')?.click();
      });
      await flushUi();
      await act(async () => {
        host!.querySelector<HTMLButtonElement>('[data-testid="next-button"]')?.click();
      });
      await flushUi();
    }

    const boardCard3 = host!.querySelector('[data-testid="board"]')!;
    expect(boardCard3.className).toContain("flex-wrap");
    expect(boardCard3.children[0].className).toContain("flex-1 basis-0 min-w-0");
    expect(boardCard3.children[1].className).toContain("flex-1 basis-0 min-w-0");
    const chip0 = host!.querySelector<HTMLButtonElement>('[data-testid="board-chip-toggle"]')!;
    const chip1 = host!.querySelector<HTMLButtonElement>('[data-testid="board-chip-1"]')!;
    expect(chip0).not.toBeNull();
    expect(chip1).not.toBeNull();
    expect(chip0.className).toContain("w-full");
    expect(chip1.className).toContain("w-full");

    // Tap first chip -> opens graphs panel; tap second chip -> closes graphs panel.
    await act(async () => {
      chip0.click();
    });
    await flushUi();
    expect(host!.querySelector('[data-testid="board-graphs-panel"]')).not.toBeNull();

    await act(async () => {
      host!.querySelector<HTMLButtonElement>('[data-testid="board-chip-1"]')!.click();
    });
    await flushUi();
    expect(host!.querySelector('[data-testid="board-graphs-panel"]')).toBeNull();
  });
});
