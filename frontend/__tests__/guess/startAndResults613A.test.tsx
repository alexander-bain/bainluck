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
import {
  CONSENT_BANNER_DELAY_MS,
  GUESS_FIRST_RESULT_EVENT,
  isGuessLandingPath,
  startConsentBannerScheduler,
} from "@/lib/analytics/consentBanner";
import { emptyEntry, fullGuess } from "@/lib/guess/engine";
import { GUESS_PACK } from "@/lib/guess/pack";
import { loadGame, loadLastPlayerName, saveGame, saveLastPlayerName } from "@/lib/guess/storage";
import type { GamePack } from "@/lib/guess/types";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const DAILY_PACK: GamePack = { ...GUESS_PACK, id: "2026-12-04", code: "p145" };

function mockJsonResponse(status: number, body: unknown): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
  } as unknown as Response;
}

async function flushUi(rounds = 3): Promise<void> {
  for (let i = 0; i < rounds; i++) {
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
  }
}

function setInputValue(input: HTMLInputElement, value: string): void {
  const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set;
  setter?.call(input, value);
  input.dispatchEvent(new Event("input", { bubbles: true }));
}

describe("Decision 613: A — Start without name, deferred consent banner, saved name, Share above surveys", () => {
  let host: HTMLDivElement;
  let root: Root | null = null;
  const boardPosts: { url: string; body: Record<string, unknown> }[] = [];

  beforeEach(() => {
    jest.useFakeTimers({ now: new Date("2026-12-04T20:00:00Z") });
    localStorage.clear();
    boardPosts.length = 0;
    window.scrollTo = jest.fn();
    host = document.createElement("div");
    document.body.appendChild(host);
    root = createRoot(host);
    globalThis.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = (init?.method || "GET").toUpperCase();
      if (method === "POST" && url.includes("/api/guess/")) {
        const body = init?.body ? JSON.parse(String(init.body)) : {};
        boardPosts.push({ url, body });
        return mockJsonResponse(200, {
          ok: true,
          id: 101,
          day: DAILY_PACK.id,
          edition_code: DAILY_PACK.code,
          entries: [
            {
              entry_id: 101,
              nickname: String(body.nickname || "Sam"),
              answers: body.answers || [],
              step_times: body.step_times || [],
            },
          ],
        });
      }
      if (url.includes("/api/guess/board")) {
        return mockJsonResponse(200, {
          day: DAILY_PACK.id,
          edition_code: DAILY_PACK.code,
          steps: DAILY_PACK.steps.map((s) => ({ name: s.name })),
          total_count: 0,
          page: 1,
          page_size: 20,
          total_pages: 1,
          entries: [],
          me: null,
        });
      }
      return mockJsonResponse(200, { entries: [] });
    }) as unknown as typeof fetch;
  });

  afterEach(async () => {
    if (root) {
      await act(async () => {
        root?.unmount();
      });
      root = null;
    }
    host.remove();
    jest.useRealTimers();
  });

  it("enables Start with no name as You and holds consent banner until Card 1 result", async () => {
    expect(isGuessLandingPath("/guess")).toBe(true);
    expect(isGuessLandingPath("/guess/")).toBe(true);
    expect(isGuessLandingPath("/discover")).toBe(false);

    let bannerVisible = false;
    const stopBanner = startConsentBannerScheduler({
      getConsent: () => null,
      subscribe: () => () => {},
      setVisible: (v) => {
        bannerVisible = v;
      },
      deferUntilEngaged: isGuessLandingPath("/guess"),
      subscribeEngagement: (onEngage) => {
        const handler = () => {
          window.removeEventListener(GUESS_FIRST_RESULT_EVENT, handler);
          onEngage();
        };
        window.addEventListener(GUESS_FIRST_RESULT_EVENT, handler);
        return () => window.removeEventListener(GUESS_FIRST_RESULT_EVENT, handler);
      },
    });

    await act(async () => {
      root?.render(<ChanceGame pack={DAILY_PACK} />);
    });
    await flushUi();

    const startBtn = host.querySelector('[data-testid="start-button"]') as HTMLButtonElement;
    expect(startBtn.disabled).toBe(false);

    // Even past CONSENT_BANNER_DELAY_MS on the Start screen, banner stays hidden.
    await act(async () => {
      jest.advanceTimersByTime(CONSENT_BANNER_DELAY_MS + 1000);
    });
    expect(bannerVisible).toBe(false);

    await act(async () => {
      startBtn.click();
    });
    await flushUi();

    expect(host.querySelector('[data-testid="lock-button"]')).not.toBeNull();
    expect(loadLastPlayerName()).toBe("");
    const saved = loadGame(DAILY_PACK);
    expect(saved?.here.map((p) => p.name)).toEqual(["You"]);

    // Still hidden while choosing card 1.
    expect(bannerVisible).toBe(false);

    // Lock in card 1 -> reaches "reveal" (first result), releasing the banner.
    const tapZero = host.querySelector('[data-testid="tap-0"]') as HTMLButtonElement;
    await act(async () => {
      tapZero.click();
    });
    const lockBtn = host.querySelector('[data-testid="lock-button"]') as HTMLButtonElement;
    await act(async () => {
      lockBtn.click();
    });
    await flushUi();

    expect(host.querySelector('[data-testid="reveal"]')).not.toBeNull();
    await act(async () => {
      jest.advanceTimersByTime(CONSENT_BANNER_DELAY_MS + 50);
    });
    expect(bannerVisible).toBe(true);
    stopBanner();
  });

  it("pre-fills returning browser's last name on mount", async () => {
    saveLastPlayerName("Alex");
    await act(async () => {
      root?.render(<ChanceGame pack={DAILY_PACK} />);
    });
    await flushUi();

    const nameInput = host.querySelector('[data-testid="name-input"]') as HTMLInputElement;
    expect(nameInput.value).toBe("Alex");
  });

  it("defers board submission for unnamed You, places Share above surveys, and submits when player saves a name", async () => {
    const base = emptyEntry(DAILY_PACK, "You", "here");
    const finished = {
      ...base,
      guesses: DAILY_PACK.cards.map((c) => fullGuess(c)),
      times: DAILY_PACK.steps.map(() => 3),
    };
    saveGame({
      packId: DAILY_PACK.id,
      phase: "results",
      index: DAILY_PACK.cards.length - 1,
      turn: 0,
      here: [finished],
      link: [],
    });

    await act(async () => {
      root?.render(<ChanceGame pack={DAILY_PACK} />);
    });
    await flushUi();
    // Auto-carry-on happens for saved finished daily game — check results screen directly or click carry-on if shown.
    const carryBtn = host.querySelector('[data-testid="carry-on-button"]') as HTMLButtonElement | null;
    if (carryBtn) {
      await act(async () => {
        carryBtn.click();
      });
      await flushUi();
    }

    expect(host.querySelector('[data-testid="results"]')).not.toBeNull();
    // No board POST fired for unnamed "You".
    expect(boardPosts.filter((p) => p.url.includes("/board") || p.url.includes("/group"))).toHaveLength(0);

    // Winner grammar never prints "You wins."
    const winnerText = host.querySelector('[data-testid="winner"]')?.textContent ?? "";
    expect(winnerText).not.toContain("You wins");

    // Share section sits above both fun-vote and daily-check-in.
    const shareEl = host.querySelector('[data-testid="share"]') as HTMLElement;
    const funVoteEl = host.querySelector('[data-testid="fun-vote"]') as HTMLElement;
    const checkInEl = host.querySelector('[data-testid="daily-check-in"]') as HTMLElement;
    expect(Boolean(shareEl.compareDocumentPosition(funVoteEl) & Node.DOCUMENT_POSITION_FOLLOWING)).toBe(true);
    expect(Boolean(shareEl.compareDocumentPosition(checkInEl) & Node.DOCUMENT_POSITION_FOLLOWING)).toBe(true);

    // Enter a nickname in unnamed-board-save and save -> remembers name & posts to board.
    const boardInput = host.querySelector('[data-testid="board-name-input"]') as HTMLInputElement;
    const boardSaveBtn = host.querySelector('[data-testid="board-save-button"]') as HTMLButtonElement;
    expect(boardSaveBtn.disabled).toBe(true);

    await act(async () => {
      setInputValue(boardInput, "Sam");
    });
    expect(boardSaveBtn.disabled).toBe(false);
    await act(async () => {
      boardSaveBtn.click();
    });
    await flushUi(5);

    expect(loadLastPlayerName()).toBe("Sam");
    expect(boardPosts.some((p) => p.url.includes("/api/guess/"))).toBe(true);
    expect(host.querySelector('[data-testid="unnamed-board-save"]')).toBeNull();
  });
});
