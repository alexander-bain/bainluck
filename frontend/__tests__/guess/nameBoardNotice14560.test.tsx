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

  it("renders short Call 192 notice on today's daily pack in primary ink and removes old notices", async () => {
    const todayPack: GamePack = { ...GUESS_PACK, id: "2026-12-04", code: "p145" };
    await act(async () => {
      root?.render(<ChanceGame pack={todayPack} />);
    });
    await flushUi();

    const noticeEl = host.querySelector('[data-testid="name-board-notice"]');
    const notice = noticeEl?.textContent?.trim();
    expect(notice).toBe("Your name and score show on today's board. Up to 12 characters. Add more names to pass one phone around.");
    expect(noticeEl?.className).toContain("text-text-primary");
    expect(noticeEl?.className).not.toContain("text-text-secondary");
    expect(notice).not.toContain("No name needed.");
    expect(notice).not.toContain("Add one to be on today's public board");
    expect(notice).not.toContain("Add one to be on");
  });

  it("keeps the short helper for non-today daily packs", async () => {
    const earlierPack: GamePack = { ...GUESS_PACK, id: "2026-12-03", code: "p144" };
    await act(async () => {
      root?.render(<ChanceGame pack={earlierPack} isToday={false} />);
    });
    await flushUi();

    const notice = host.querySelector('[data-testid="name-board-notice"]')?.textContent?.trim() ?? "";
    expect(notice).toBe("A nickname is fine. Add more names to pass one phone around.");
    expect(notice).not.toContain("No name needed.");
    expect(notice).not.toContain("Add one to be on");
  });

  it("uses take turns on desktop with the short helper", async () => {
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
      expect(notice).toBe("Your name and score show on today's board. Up to 12 characters. Add more names to take turns.");
      expect(notice).not.toContain("No name needed.");
      expect(notice).not.toContain("Add one to be on");
    } finally {
      window.matchMedia = origMatchMedia;
    }
  });

  it("names this group's board and notes finishing adds the guest's score on an invite (#14822)", async () => {
    window.history.replaceState({}, "", "/guess?group=mktdemo24");
    const todayPack: GamePack = { ...GUESS_PACK, id: "2026-12-04", code: "p145" };
    await act(async () => {
      root?.render(<ChanceGame pack={todayPack} initialGroupCode="mktdemo24" isToday={true} />);
    });
    await flushUi();

    const label = host.querySelector('label[for="guess-name"]')?.textContent?.trim() ?? "";
    const notice = host.querySelector('[data-testid="name-board-notice"]')?.textContent?.trim() ?? "";
    expect(label).toBe("Your name on this group's board (optional)");
    expect(notice).toBe("Finishing adds your score to this group's board. Your name and score show on today's board. Up to 12 characters. Add more names to pass one phone around.");
  });
});
