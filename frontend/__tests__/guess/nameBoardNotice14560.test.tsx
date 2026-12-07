/** @jest-environment jsdom */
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
import { GUESS_PACK } from "@/lib/guess/pack";
import type { GamePack } from "@/lib/guess/types";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

async function flushUi(): Promise<void> {
  for (let i = 0; i < 3; i++) {
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
  }
}

describe("#14560 start screen name-board-notice copy (613: A)", () => {
  let host: HTMLDivElement;
  let root: Root | null = null;

  beforeEach(() => {
    jest.useFakeTimers({ now: new Date("2026-12-04T20:00:00Z") });
    localStorage.clear();
    window.history.replaceState({}, "", "/guess");
    globalThis.fetch = jest.fn(async () => ({
      ok: true,
      status: 200,
      json: async () => ({ entries: [] }),
    })) as unknown as typeof fetch;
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
  });

  it("renders updated #15024 No-name-needed notice on today's daily pack and removes the old public-board sentence", async () => {
    const todayPack: GamePack = { ...GUESS_PACK, id: "2026-12-04", code: "p145" };
    await act(async () => {
      root?.render(<ChanceGame pack={todayPack} />);
    });
    await flushUi();

    const notice = host.querySelector('[data-testid="name-board-notice"]')?.textContent?.trim();
    expect(notice).toBe(
      "No name needed. Add one to see it on today's board, or add several to pass one phone around. A nickname is fine.",
    );
    expect(notice).not.toContain("Add one to be on today's public board");
    expect(notice).not.toContain("Add one to be on");
  });

  it("substitutes dayPossessive for non-today daily packs", async () => {
    const earlierPack: GamePack = { ...GUESS_PACK, id: "2026-12-03", code: "p144" };
    await act(async () => {
      root?.render(<ChanceGame pack={earlierPack} isToday={false} />);
    });
    await flushUi();

    const notice = host.querySelector('[data-testid="name-board-notice"]')?.textContent?.trim() ?? "";
    expect(notice).toBe(
      "No name needed. Add one to see it on Dec 3's board, or add several to pass one phone around. A nickname is fine.",
    );
    expect(notice).not.toContain("Add one to be on");
  });

  it("uses take turns on desktop while keeping the updated board wording", async () => {
    const origMatchMedia = window.matchMedia;
    window.matchMedia = jest.fn().mockImplementation((query: string) => ({
      matches: query === "(min-width: 1024px)",
      media: query,
      onchange: null,
      addListener: jest.fn(),
      removeListener: jest.fn(),
      addEventListener: jest.fn(),
      removeEventListener: jest.fn(),
      dispatchEvent: jest.fn(),
    })) as unknown as typeof window.matchMedia;
    try {
      const todayPack: GamePack = { ...GUESS_PACK, id: "2026-12-04", code: "p145" };
      await act(async () => {
        root?.render(<ChanceGame pack={todayPack} />);
      });
      await flushUi();

      const notice = host.querySelector('[data-testid="name-board-notice"]')?.textContent?.trim() ?? "";
      expect(notice).toBe(
        "No name needed. Add one to see it on today's board, or add several to take turns. A nickname is fine.",
      );
      expect(notice).not.toContain("Add one to be on");
    } finally {
      window.matchMedia = origMatchMedia;
    }
  });
});
