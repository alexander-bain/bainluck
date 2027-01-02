/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

jest.mock("@/lib/analytics/core", () => ({
  trackEvent: jest.fn(),
}));

import ChanceGame, { GAME_STICKY_CTA_CLASS } from "@/app/guess/ChanceGame";
import { saveBetCheckAnswer } from "@/lib/guess/storage";
import type { GamePack } from "@/lib/guess/types";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

function makeFixturePack(): GamePack {
  const cards = Array.from({ length: 15 }, (_, i) => ({
    id: `fx-cta-${i + 1}`,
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
    id: "2025-11-15-fx-15155",
    code: "fx155",
    asOf: "Nov 15, 2025",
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

describe("#15155 game pinned answer button clears privacy banner above tab bar", () => {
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

  it("exports GAME_STICKY_CTA_CLASS clearing tab bar, safe-area inset, and --consent-banner-height", () => {
    expect(GAME_STICKY_CTA_CLASS).toContain("sticky");
    expect(GAME_STICKY_CTA_CLASS).toContain("57px");
    expect(GAME_STICKY_CTA_CLASS).toContain("env(safe-area-inset-bottom)");
    expect(GAME_STICKY_CTA_CLASS).toContain("var(--consent-banner-height,0px)");
  });

  it("applies GAME_STICKY_CTA_CLASS to lock-button-sticky and renders lock, next, and step-end CTAs", async () => {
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

    const stickyWrap = host!.querySelector('[data-testid="lock-button-sticky"]');
    expect(stickyWrap).not.toBeNull();
    expect(stickyWrap?.getAttribute("class")).toBe(GAME_STICKY_CTA_CLASS);
    expect(stickyWrap?.querySelector('[data-testid="lock-button"]')).not.toBeNull();

    await act(async () => {
      host!.querySelector<HTMLButtonElement>('[data-testid="tap-0"]')?.click();
    });
    await flushUi();
    await act(async () => {
      host!.querySelector<HTMLButtonElement>('[data-testid="lock-button"]')?.click();
    });
    await flushUi();

    const nextWrap = host!.querySelector('[data-testid="next-button-sticky"]');
    expect(nextWrap).not.toBeNull();
    // This answer misses by a lot, so the row holds a send as well. It is pinned the same way.
    expect(nextWrap?.getAttribute("class")).toBe(`${GAME_STICKY_CTA_CLASS} flex gap-2 flex-wrap bg-surface-card`);
    expect(nextWrap?.querySelector('[data-testid="next-button"]')).not.toBeNull();

    // Advance cards 1..5 to reach step end.
    await act(async () => {
      host!.querySelector<HTMLButtonElement>('[data-testid="next-button"]')?.click();
    });
    await flushUi();

    for (let i = 1; i < 5; i++) {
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

    const roundWrap = host!.querySelector('[data-testid="round-button-sticky"]');
    expect(roundWrap).not.toBeNull();
    expect(roundWrap?.getAttribute("class")).toBe(GAME_STICKY_CTA_CLASS);
    expect(roundWrap?.querySelector('[data-testid="round-button"]')).not.toBeNull();
  });
});
