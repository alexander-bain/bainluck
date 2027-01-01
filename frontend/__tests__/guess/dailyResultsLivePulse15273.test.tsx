/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

const mockAuthState = {
  user: null,
  isAuthenticated: false,
  isLoading: false,
  isAuthAvailable: false,
  authError: null,
  signInWithGoogle: jest.fn(),
  signInWithApple: jest.fn(),
  getToken: jest.fn(async () => null),
};

jest.mock("@/components/AuthProvider", () => ({
  useOptionalAuthContext: () => mockAuthState,
}));

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

jest.mock("@/lib/analytics/core", () => ({
  trackEvent: jest.fn(),
}));

import ChanceGame from "@/app/guess/ChanceGame";
import { emptyEntry, fullGuess } from "@/lib/guess/engine";
import type { LivePulseResponse } from "@/lib/guess/livePulse";
import { GUESS_PACK } from "@/lib/guess/pack";
import { saveBetCheckAnswer, saveGame } from "@/lib/guess/storage";
import type { GamePack } from "@/lib/guess/types";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

function makePack(dayId = "2024-07-15"): GamePack {
  return {
    ...GUESS_PACK,
    id: dayId,
    code: `lp-${dayId}`,
    cards: GUESS_PACK.cards.map((c, idx) => ({
      ...c,
      id: `${dayId}-c${idx + 1}`,
      prompt: `Synthetic card ${idx + 1}`,
      short: `Card ${idx + 1}`,
      context: `Context ${idx + 1}`,
    })),
  };
}

function makeFinishedPlayer(pack: GamePack, name = "You") {
  const entry = emptyEntry(pack, name, "here");
  pack.cards.forEach((c, idx) => {
    entry.guesses[idx] = fullGuess(c);
  });
  entry.times = [10, 15, 20];
  return entry;
}

function makePulseResponse(day: string, marketId: number, title: string): LivePulseResponse {
  return {
    day,
    frozen_at: `${day}T12:00:00+00:00`,
    checked_at: `${day}T20:00:00+00:00`,
    items: [
      {
        card_id: `pulse-${day}-${marketId}`,
        market_id: marketId,
        outcome_name: "Yes",
        title,
        status: "moved",
        frozen_percent: 42,
        frozen_display: "42%",
        now_percent: 58,
        now_display: "58%",
        delta_pp: 16,
        closes_at: null,
        href: `/futures/${marketId}`,
      },
    ],
  };
}

function mockJsonResponse(status: number, body: unknown): Response {
  const text = JSON.stringify(body);
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
    text: async () => text,
    headers: new Headers({ "Content-Type": "application/json" }),
  } as Response;
}

async function flushUi(ticks = 10) {
  for (let i = 0; i < ticks; i += 1) {
    await act(async () => {
      await Promise.resolve();
    });
  }
}

describe("DailyResults Beat 4 LiveCallsPulseCard wiring (#15273, #17015)", () => {
  const origFetch = globalThis.fetch;
  let host: HTMLDivElement;
  let root: Root | null = null;

  beforeEach(() => {
    window.localStorage.clear();
    window.sessionStorage.clear();
    saveBetCheckAnswer("no");
    host = document.createElement("div");
    document.body.appendChild(host);
    root = createRoot(host);
    window.scrollTo = jest.fn();
  });

  afterEach(async () => {
    if (root) {
      await act(async () => {
        root!.unmount();
      });
      root = null;
    }
    host.remove();
    globalThis.fetch = origFetch;
    jest.restoreAllMocks();
  });

  test("renders LiveCallsPulseCard in Beat 4 while keeping BotsResult above it and ComeBackAskCard / More details below", async () => {
    const pack = makePack("2024-07-15");
    saveGame({
      packId: pack.id,
      groupCode: "lp1",
      boardEntryId: 901,
      boardEntryKey: "k-901",
      boardNickname: "Row One",
      phase: "results",
      index: pack.cards.length - 1,
      turn: 0,
      here: [makeFinishedPlayer(pack)],
      link: [],
    });
    window.history.replaceState({}, "", `/guess?day=${pack.id}&group=lp1`);

    const pulseUrls: string[] = [];
    globalThis.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input instanceof URL ? input.toString() : input.url;
      if (url.includes("/live-pulse")) {
        pulseUrls.push(url);
        return mockJsonResponse(
          200,
          makePulseResponse(pack.id, 9101, "Will Harbor Gulls win the 2024 Coastal Series?"),
        );
      }
      if (url.includes("/api/guess/board")) {
        return mockJsonResponse(200, {
          day: pack.id,
          edition_code: pack.code,
          steps: pack.steps.map((st) => ({ name: st.name })),
          page: 1,
          page_size: 20,
          total_pages: 1,
          total_count: 1,
          entries: [],
          score_curve: [],
        });
      }
      return mockJsonResponse(200, { entries: [], total_count: 0, items: [] });
    }) as typeof fetch;

    await act(async () => {
      root!.render(<ChanceGame pack={pack} isToday={false} />);
    });
    await flushUi();

    expect(pulseUrls.some((u) => u.includes("/api/guess/daily/2024-07-15/live-pulse"))).toBe(true);
    const pulseCard = host.querySelector('[data-testid="live-calls-pulse-card"]') as HTMLElement | null;
    expect(pulseCard).not.toBeNull();
    expect(pulseCard?.textContent).toContain("Will Harbor Gulls win the 2024 Coastal Series?");
    // Duplicate CTA buttons are intentionally omitted in DailyResults Beat 4.
    expect(host.querySelector('[data-testid="live-calls-pulse-actions"]')).toBeNull();

    const yourCards = host.querySelector('[data-testid="your-cards"]') as HTMLElement | null;
    const statsSlot = host.querySelector('[data-testid="you-over-time-slot"]') as HTMLElement | null;
    const comeBack = host.querySelector('[data-testid="come-back-ask"]') as HTMLElement | null;
    const details = host.querySelector('[data-testid="results-more-details"]') as HTMLElement | null;
    expect(statsSlot).not.toBeNull();
    expect(details).not.toBeNull();

    if (yourCards) {
      expect(yourCards.compareDocumentPosition(pulseCard!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    }
    expect(statsSlot!.compareDocumentPosition(pulseCard!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    if (comeBack) {
      expect(pulseCard!.compareDocumentPosition(comeBack) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    }
    expect(pulseCard!.compareDocumentPosition(details!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  test("stays absent cleanly when live-pulse returns empty or non-200", async () => {
    const pack = makePack("2024-07-16");
    saveGame({
      packId: pack.id,
      groupCode: null,
      phase: "results",
      index: pack.cards.length - 1,
      turn: 0,
      here: [makeFinishedPlayer(pack)],
      link: [],
    });
    window.history.replaceState({}, "", `/guess?day=${pack.id}`);
    globalThis.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input instanceof URL ? input.toString() : input.url;
      if (url.includes("/live-pulse")) {
        return mockJsonResponse(503, { detail: "unavailable" });
      }
      return mockJsonResponse(200, { entries: [], total_count: 0, items: [] });
    }) as typeof fetch;

    await act(async () => {
      root!.render(<ChanceGame pack={pack} isToday={false} />);
    });
    await flushUi();

    expect(host.querySelector('[data-testid="live-calls-pulse-card"]')).toBeNull();
    expect(host.querySelector('[data-testid="results-more-details"]')).not.toBeNull();
  });

  test("does not mount LiveCallsPulseCard or fetch live-pulse on a legacy pack", async () => {
    const legacyPack = makePack("legacy-2024-07-15");
    saveGame({
      packId: legacyPack.id,
      groupCode: null,
      phase: "results",
      index: legacyPack.cards.length - 1,
      turn: 0,
      here: [makeFinishedPlayer(legacyPack)],
      link: [],
    });
    window.history.replaceState({}, "", "/guess");
    const pulseUrls: string[] = [];
    globalThis.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input instanceof URL ? input.toString() : input.url;
      if (url.includes("/live-pulse")) {
        pulseUrls.push(url);
      }
      return mockJsonResponse(200, { entries: [], total_count: 0, items: [] });
    }) as typeof fetch;

    await act(async () => {
      root!.render(<ChanceGame pack={legacyPack} isToday={false} isLegacyPack />);
    });
    await flushUi();

    expect(pulseUrls).toEqual([]);
    expect(host.querySelector('[data-testid="live-calls-pulse-card"]')).toBeNull();
  });

  test("remounts LiveCallsPulseCard when pack.id changes so prior-day links never linger", async () => {
    const day1 = makePack("2024-07-15");
    const day2 = makePack("2024-07-16");
    saveGame({
      packId: day1.id,
      groupCode: null,
      phase: "results",
      index: day1.cards.length - 1,
      turn: 0,
      here: [makeFinishedPlayer(day1)],
      link: [],
    });
    window.history.replaceState({}, "", `/guess?day=${day1.id}`);

    let resolveDay2: ((res: Response) => void) | null = null;
    globalThis.fetch = jest.fn((input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input instanceof URL ? input.toString() : input.url;
      if (url.includes("/2024-07-15/live-pulse")) {
        return Promise.resolve(
          mockJsonResponse(200, makePulseResponse("2024-07-15", 9201, "Day One Synthetic Card")),
        );
      }
      if (url.includes("/2024-07-16/live-pulse")) {
        return new Promise<Response>((resolve) => {
          resolveDay2 = resolve;
        });
      }
      return Promise.resolve(mockJsonResponse(200, { entries: [], total_count: 0, items: [] }));
    }) as typeof fetch;

    await act(async () => {
      root!.render(<ChanceGame pack={day1} isToday={false} />);
    });
    await flushUi();

    expect(host.querySelector('[data-testid="live-pulse-item-9201"]')).not.toBeNull();

    // Switch day while day 2's live-pulse fetch is still pending.
    saveGame({
      packId: day2.id,
      groupCode: null,
      phase: "results",
      index: day2.cards.length - 1,
      turn: 0,
      here: [makeFinishedPlayer(day2)],
      link: [],
    });
    window.history.replaceState({}, "", `/guess?day=${day2.id}`);
    await act(async () => {
      root!.render(<ChanceGame pack={day2} isToday={false} />);
    });
    await flushUi();

    expect(host.querySelector('[data-testid="live-pulse-item-9201"]')).toBeNull();
    expect(host.querySelector('[data-testid="live-calls-pulse-card"]')).toBeNull();

    await act(async () => {
      resolveDay2!(
        mockJsonResponse(200, makePulseResponse("2024-07-16", 9202, "Day Two Synthetic Card")),
      );
    });
    await flushUi();

    expect(host.querySelector('[data-testid="live-pulse-item-9201"]')).toBeNull();
    expect(host.querySelector('[data-testid="live-pulse-item-9202"]')).not.toBeNull();
  });
});
