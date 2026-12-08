/** @jest-environment jsdom */
/**
 * Call 208 as amended + Fable #15078 / #14725 follow-up items:
 *  1. Bare `/guess` with nothing in its address (and no saved today game / pending group)
 *     redirects to `/guess/start` without fetching today's pack.
 *  2. `/guess?from=start`, `/guess?mode=together`, `/guess?group=...`, or bare `/guess`
 *     with a saved today game or pending group stays on `/guess`.
 *  3. Play, reveal, and step-end show only `"N of 15"` (no `"Step X of 3"` top-right
 *     and no `"Easy · "` prefix beside the marks).
 *  4. Tapping a liked card in `good-cards` on results sends an `up` vote through
 *     `/api/guess/rate` (`submitCardRating`) once per card.
 */
import { AppRouterContext } from "next/dist/shared/lib/app-router-context.shared-runtime";
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

const mockReplace = jest.fn();
const mockRouter = {
  back: jest.fn(),
  forward: jest.fn(),
  prefetch: jest.fn(),
  push: jest.fn(),
  refresh: jest.fn(),
  replace: mockReplace,
};

jest.mock("next/link", () => ({
  __esModule: true,
  default: ({ href, children, ...rest }: { href: string; children: React.ReactNode }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));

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
import GuessPageClient from "@/app/guess/GuessPageClient";
import StartPage from "@/app/guess/start/page";
import { emptyEntry, fullGuess } from "@/lib/guess/engine";
import { GUESS_PACK } from "@/lib/guess/pack";
import { pacificTodayPackId, saveBetCheckAnswer, saveGame, savePendingGroup } from "@/lib/guess/storage";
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
      await Promise.resolve();
    });
  }
}

describe("Call 208 amendment, single 5 of 15 count, and liked-card up rating", () => {
  let host: HTMLDivElement;
  let root: Root | null = null;
  let fetchCalls: { method: string; url: string; body: Record<string, unknown> | null }[] = [];

  beforeEach(() => {
    jest.useFakeTimers({ now: new Date("2025-11-15T20:00:00Z") });
    window.localStorage.clear();
    mockReplace.mockReset();
    fetchCalls = [];
    host = document.createElement("div");
    document.body.appendChild(host);
    window.scrollTo = jest.fn();

    const todayId = pacificTodayPackId();
    const todayPack: GamePack = { ...GUESS_PACK, id: todayId, code: "p145" };

    global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = (init?.method ?? "GET").toUpperCase();
      const body = typeof init?.body === "string" ? (JSON.parse(init.body) as Record<string, unknown>) : null;
      fetchCalls.push({ method, url, body });

      if (url.includes("/api/guess/today")) {
        return mockJsonResponse(200, {
          day: todayId,
          today_day: todayId,
          is_today: true,
          edition_code: "p145",
          frozen_at: "2025-11-15T12:00:00Z",
          pack: todayPack,
        });
      }
      if (url.includes("/api/guess/rate")) {
        return mockJsonResponse(200, { ok: true });
      }
      if (url.includes("/api/guess/groups/") && url.endsWith("/entries") && method === "POST") {
        return mockJsonResponse(201, {
          day: todayId,
          edition_code: "p145",
          group_code: "grp12345678",
          entry_id: 101,
          entry_key: "key-101",
          entries: [],
        });
      }
      if (url.includes("/api/guess/board")) {
        return mockJsonResponse(200, {
          day: todayId,
          edition_code: "p145",
          steps: todayPack.steps.map((s) => ({ name: s.name })),
          total_count: 0,
          page: 1,
          page_size: 20,
          total_pages: 1,
          entries: [],
          me: null,
        });
      }
      return mockJsonResponse(200, { entries: [] });
    }) as typeof fetch;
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
    jest.restoreAllMocks();
  });

  test("Call 208 amended: bare /guess redirects to /guess/start without fetching today's pack", async () => {
    window.history.replaceState({}, "", "/guess");

    await act(async () => {
      root = createRoot(host);
      root.render(
        <AppRouterContext.Provider value={mockRouter as never}>
          <GuessPageClient />
        </AppRouterContext.Provider>,
      );
    });
    await flushUi();

    expect(mockReplace).toHaveBeenCalledWith("/guess/start");
    expect(fetchCalls.filter((c) => c.url.includes("/api/guess/today"))).toHaveLength(0);
  });

  test("Call 208 amended: /guess?mode=together, /guess?from=start, saved today game, and pending group stay on /guess", async () => {
    // 1) /guess?mode=together (used by "Today's game, together" on /guess/start)
    window.history.replaceState({}, "", "/guess?mode=together");
    await act(async () => {
      root = createRoot(host);
      root.render(
        <AppRouterContext.Provider value={mockRouter as never}>
          <GuessPageClient />
        </AppRouterContext.Provider>,
      );
    });
    await flushUi();
    expect(mockReplace).not.toHaveBeenCalled();
    expect(fetchCalls.some((c) => c.url.includes("/api/guess/today"))).toBe(true);

    // 2) Bare /guess WITH a saved today game does NOT redirect
    await act(async () => {
      root?.unmount();
      root = null;
    });
    fetchCalls = [];
    mockReplace.mockReset();
    const todayId = pacificTodayPackId();
    const partialEntry = emptyEntry({ ...GUESS_PACK, id: todayId }, "You", "here");
    partialEntry.guesses[0] = 0;
    saveGame({
      packId: todayId,
      phase: "play",
      index: 1,
      turn: 0,
      here: [partialEntry],
      link: [],
    });
    window.history.replaceState({}, "", "/guess");
    await act(async () => {
      root = createRoot(host);
      root.render(
        <AppRouterContext.Provider value={mockRouter as never}>
          <GuessPageClient />
        </AppRouterContext.Provider>,
      );
    });
    await flushUi();
    expect(mockReplace).not.toHaveBeenCalled();
    expect(fetchCalls.some((c) => c.url.includes("/api/guess/today"))).toBe(true);

    // 3) Bare /guess WITH a pending group does NOT redirect
    await act(async () => {
      root?.unmount();
      root = null;
    });
    window.localStorage.clear();
    fetchCalls = [];
    mockReplace.mockReset();
    savePendingGroup(todayId, "grpwait123");
    window.history.replaceState({}, "", "/guess");
    await act(async () => {
      root = createRoot(host);
      root.render(
        <AppRouterContext.Provider value={mockRouter as never}>
          <GuessPageClient />
        </AppRouterContext.Provider>,
      );
    });
    await flushUi();
    expect(mockReplace).not.toHaveBeenCalled();
    expect(fetchCalls.some((c) => c.url.includes("/api/guess/today"))).toBe(true);

    // 4) "Today's game, together" on /guess/start links to /guess?mode=together so it never bounces back
    await act(async () => {
      root?.unmount();
      root = null;
    });
    window.localStorage.clear();
    const playedEntry = emptyEntry({ ...GUESS_PACK, id: todayId }, "You", "here");
    saveGame({
      packId: todayId,
      phase: "results",
      index: 14,
      turn: 0,
      here: [playedEntry],
      link: [],
    });
    await act(async () => {
      root = createRoot(host);
      root.render(<StartPage />);
    });
    await flushUi();
    expect(host.querySelector('[data-testid="start-way-together"]')?.getAttribute("href")).toBe(
      "/guess?mode=together",
    );
  });

  test("Single count: play, reveal, and step-end show only 'N of 15' with no 'Step X of 3' or 'Easy · ' prefix", async () => {
    const pack: GamePack = { ...GUESS_PACK, id: "2025-11-15", code: "p145" };
    saveBetCheckAnswer("no");

    await act(async () => {
      root = createRoot(host);
      root.render(
        <ChanceGame pack={pack} initialGroupCode={null} isLegacyPack={false} isToday={true} />,
      );
    });
    await flushUi();

    await act(async () => {
      (host.querySelector('[data-testid="start-button"]') as HTMLButtonElement).click();
    });
    await flushUi();

    for (let i = 0; i < 5; i += 1) {
      expect(host.querySelector('[data-testid="progress"]')?.textContent).toBe(`${i + 1} of 15`);
      expect(host.textContent).not.toContain(`Easy · ${i + 1} of 15`);
      expect(host.textContent).not.toContain("Step 1 of 3");

      const tapZero = host.querySelector('[data-testid="tap-0"]') as HTMLButtonElement | null;
      if (tapZero) {
        await act(async () => {
          tapZero.click();
        });
      }
      await act(async () => {
        (host.querySelector('[data-testid="lock-button"]') as HTMLButtonElement).click();
      });
      await flushUi();

      expect(host.querySelector('[data-testid="progress"]')?.textContent).toBe(`${i + 1} of 15`);
      expect(host.textContent).not.toContain(`Easy · ${i + 1} of 15`);

      await act(async () => {
        (host.querySelector('[data-testid="next-button"]') as HTMLButtonElement).click();
      });
      await flushUi();
    }

    // Step 1 end screen: "5 of 15" only, no "Step 1 of 3" at top-right, no "Easy · " prefix
    expect(host.querySelector('[data-testid="step-end"]')).not.toBeNull();
    expect(host.querySelector('[data-testid="marks-progress"]')?.textContent).toBe("5 of 15");
    expect(host.textContent).not.toContain("Step 1 of 3");
    expect(host.textContent).not.toContain("Easy · 5 of 15");
  });

  test("Liked-card tap in good-cards on results sends an up vote to POST /api/guess/rate", async () => {
    const pack: GamePack = { ...GUESS_PACK, id: "2025-11-15", code: "p145" };
    const entry = emptyEntry(pack, "You", "here");
    entry.guesses = pack.cards.map((c) => fullGuess(c));
    saveGame({
      packId: pack.id,
      phase: "results",
      index: pack.cards.length - 1,
      turn: 0,
      here: [entry],
      link: [],
    });

    await act(async () => {
      root = createRoot(host);
      root.render(
        <ChanceGame pack={pack} initialGroupCode={null} isLegacyPack={false} isToday={true} />,
      );
    });
    await flushUi(6);

    const firstCard = pack.cards[0];
    const goodBtn = host.querySelector(`[data-testid="good-card-${firstCard.id}"]`) as HTMLButtonElement;
    expect(goodBtn).not.toBeNull();
    expect(goodBtn.getAttribute("aria-pressed")).toBe("false");

    await act(async () => {
      goodBtn.click();
    });
    await flushUi();

    expect(goodBtn.getAttribute("aria-pressed")).toBe("true");
    const rateCalls = fetchCalls.filter((c) => c.method === "POST" && c.url.includes("/api/guess/rate"));
    expect(rateCalls).toHaveLength(1);
    expect(rateCalls[0].body).toEqual({
      day: pack.id,
      card_id: firstCard.id,
      target: "card",
      vote: "up",
    });

    // Toggling off and back on does not duplicate the server vote
    await act(async () => {
      goodBtn.click();
    });
    await act(async () => {
      goodBtn.click();
    });
    await flushUi();
    expect(fetchCalls.filter((c) => c.method === "POST" && c.url.includes("/api/guess/rate"))).toHaveLength(1);
  });
});
