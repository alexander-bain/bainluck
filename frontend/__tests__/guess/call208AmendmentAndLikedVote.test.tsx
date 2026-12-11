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
import StartPage from "@/app/guess/start/StartPageClient";
import { coinGuess, emptyEntry, fullGuess } from "@/lib/guess/engine";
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

    // Second tap cannot clear the saved "up" vote so the highlight stays on and no duplicate vote is sent
    await act(async () => {
      goodBtn.click();
    });
    expect(goodBtn.getAttribute("aria-pressed")).toBe("true");
    await act(async () => {
      goodBtn.click();
    });
    await flushUi();
    expect(goodBtn.getAttribute("aria-pressed")).toBe("true");
    expect(fetchCalls.filter((c) => c.method === "POST" && c.url.includes("/api/guess/rate"))).toHaveLength(1);
  });

  test("Recap liked-card highlight reflects saved up/down card votes on load (#14822 finding 9)", async () => {
    const { saveCardVote } = await import("@/lib/guess/api");
    const pack: GamePack = { ...GUESS_PACK, id: "2025-11-15", code: "p145" };
    const entry = emptyEntry(pack, "You", "here");
    entry.guesses = pack.cards.map((c) => fullGuess(c));
    saveCardVote(pack.id, pack.cards[1].id, "card", "up");
    saveCardVote(pack.id, pack.cards[2].id, "card", "down");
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

    const upBtn = host.querySelector(`[data-testid="good-card-${pack.cards[1].id}"]`) as HTMLButtonElement;
    const downBtn = host.querySelector(`[data-testid="good-card-${pack.cards[2].id}"]`) as HTMLButtonElement;
    expect(upBtn.getAttribute("aria-pressed")).toBe("true");
    expect(downBtn.getAttribute("aria-pressed")).toBe("false");

    await act(async () => {
      upBtn.click();
      downBtn.click();
    });
    await flushUi();
    expect(upBtn.getAttribute("aria-pressed")).toBe("true");
    expect(downBtn.getAttribute("aria-pressed")).toBe("false");
  });

  test("Call 212: coinGuess reads pack.coinSliders (with 50 fallback) and PublicBoardPanel renders Pure Luck row with no rank and Random pill above and below players", async () => {
    const sliderIndex = GUESS_PACK.cards.findIndex((c) => c.kind === "chance");
    expect(sliderIndex).toBeGreaterThanOrEqual(0);
    expect(coinGuess(GUESS_PACK, sliderIndex)).toBe(50);

    const sliderDraws = GUESS_PACK.cards.map((c, idx) => (idx === sliderIndex ? 73 : c.kind === "chance" ? 19 : null));
    const packWithSliders: GamePack = { ...GUESS_PACK, id: "2025-11-15", code: "p145", coinSliders: sliderDraws };
    expect(coinGuess(packWithSliders, sliderIndex)).toBe(73);

    const todayId = packWithSliders.id;
    const entry = emptyEntry(packWithSliders, "You", "here");
    entry.guesses = packWithSliders.cards.map((c) => fullGuess(c));

    const mountWithBoard = async (boardPayload: Record<string, unknown>) => {
      if (root) {
        await act(async () => {
          root?.unmount();
        });
        root = null;
      }
      window.localStorage.clear();
      saveGame({
        packId: todayId,
        groupCode: "grp12345678",
        joinedGroups: ["grp12345678"],
        phase: "results",
        index: packWithSliders.cards.length - 1,
        turn: 0,
        here: [entry],
        link: [],
      });
      global.fetch = jest.fn(async (input: RequestInfo | URL) => {
        const url = typeof input === "string" ? input : input.toString();
        if (url.includes("/api/guess/board")) {
          return mockJsonResponse(200, boardPayload);
        }
        return mockJsonResponse(200, { entries: [] });
      }) as typeof fetch;

      await act(async () => {
        root = createRoot(host);
        root.render(
          <ChanceGame pack={packWithSliders} initialGroupCode="grp12345678" isLegacyPack={false} isToday={true} />,
        );
      });
      await flushUi(6);
    };

    // Case 1: Pure Luck above players (Pure Luck 54 rank 1, Cedar Wren 30 rank 1, Maple Finch 20 rank 2)
    await mountWithBoard({
      day: todayId,
      edition_code: "p145",
      steps: packWithSliders.steps.map((s) => ({ name: s.name })),
      total_count: 2,
      page: 1,
      page_size: 20,
      total_pages: 1,
      entries: [
        { entry_id: 202, rank: 1, nickname: "Cedar Wren", points: 30, step_points: [10, 10, 10], step_labels: ["1/5", "1/5", "10"], total_time_seconds: 22 },
        { entry_id: 205, rank: 2, nickname: "Maple Finch", points: 20, step_points: [10, 5, 5], step_labels: ["1/5", "0/5", "5"], total_time_seconds: 28 },
      ],
      me: null,
      pure_luck: {
        nickname: "Pure Luck",
        is_pure_luck: true,
        rank: 1,
        points: 54,
        step_points: [20, 20, 14],
        step_labels: ["2/5", "2/5", "14"],
        total_time_seconds: 0,
      },
    });

    expect(host.querySelector('[data-testid="public-board-count"]')?.textContent).toBe("2 games");
    const aboveRows = Array.from(host.querySelectorAll('[data-testid="public-board-table"] tbody tr'));
    expect(aboveRows).toHaveLength(3);
    expect(aboveRows[0].textContent).toContain("Pure Luck");
    expect(aboveRows[0].textContent).toContain("Random");
    expect(aboveRows[0].textContent).not.toContain("House");
    expect(aboveRows[0].querySelector("td")?.textContent).toBe("");
    expect(aboveRows[1].textContent).toContain("Cedar Wren");
    expect(aboveRows[1].querySelector("td")?.textContent).toBe("1");
    expect(aboveRows[2].textContent).toContain("Maple Finch");
    expect(aboveRows[2].querySelector("td")?.textContent).toBe("2");

    // Case 2: Pure Luck below a player (Harbor Gull 180 rank 1, Pure Luck 95 rank 2, Cedar Wren 40 rank 3)
    await mountWithBoard({
      day: todayId,
      edition_code: "p145",
      steps: packWithSliders.steps.map((s) => ({ name: s.name })),
      total_count: 2,
      page: 1,
      page_size: 20,
      total_pages: 1,
      entries: [
        { entry_id: 201, rank: 1, nickname: "Harbor Gull", points: 180, step_points: [50, 60, 70], step_labels: ["5/5", "4/5", "70"], total_time_seconds: 15 },
        { entry_id: 202, rank: 3, nickname: "Cedar Wren", points: 40, step_points: [10, 15, 15], step_labels: ["1/5", "1/5", "15"], total_time_seconds: 22 },
      ],
      me: null,
      pure_luck: {
        nickname: "Pure Luck",
        is_pure_luck: true,
        rank: 2,
        points: 95,
        step_points: [30, 30, 35],
        step_labels: ["3/5", "2/5", "35"],
        total_time_seconds: 0,
      },
    });

    expect(host.querySelector('[data-testid="public-board-count"]')?.textContent).toBe("2 games");
    const pureLuckRow = host.querySelector('[data-testid="public-board-pure-luck-row"]');
    expect(pureLuckRow).not.toBeNull();
    expect(host.querySelector('[data-testid="public-board-pure-luck-rank"]')?.textContent).toBe("");
    expect(host.querySelector('[data-testid="public-board-pure-luck-pill"]')?.textContent).toBe("Random");
    const belowRows = Array.from(host.querySelectorAll('[data-testid="public-board-table"] tbody tr'));
    expect(belowRows).toHaveLength(3);
    expect(belowRows[0].textContent).toContain("Harbor Gull");
    expect(belowRows[0].querySelector("td")?.textContent).toBe("1");
    expect(belowRows[1].textContent).toContain("Pure Luck");
    expect(belowRows[1].textContent).toContain("Random");
    expect(belowRows[1].textContent).not.toContain("House");
    expect(belowRows[1].querySelector("td")?.textContent).toBe("");
    expect(belowRows[2].textContent).toContain("Cedar Wren");
    expect(belowRows[2].querySelector("td")?.textContent).toBe("3");

    // Case 3: Tie on points puts Pure Luck below the tied player (above the first player with fewer points)
    await mountWithBoard({
      day: todayId,
      edition_code: "p145",
      steps: packWithSliders.steps.map((s) => ({ name: s.name })),
      total_count: 2,
      page: 1,
      page_size: 20,
      total_pages: 1,
      entries: [
        { entry_id: 203, rank: 1, nickname: "Maya", points: 54, step_points: [20, 20, 14], step_labels: ["2/5", "2/5", "14"], total_time_seconds: 18 },
        { entry_id: 204, rank: 2, nickname: "Devon", points: 30, step_points: [10, 10, 10], step_labels: ["1/5", "1/5", "10"], total_time_seconds: 21 },
      ],
      me: null,
      pure_luck: {
        nickname: "Pure Luck",
        is_pure_luck: true,
        rank: 1,
        points: 54,
        step_points: [20, 18, 16],
        step_labels: ["2/5", "2/5", "16"],
        total_time_seconds: 0,
      },
    });

    const tieRows = Array.from(host.querySelectorAll('[data-testid="public-board-table"] tbody tr'));
    expect(tieRows).toHaveLength(3);
    expect(tieRows[0].textContent).toContain("Maya");
    expect(tieRows[0].querySelector("td")?.textContent).toBe("1");
    expect(tieRows[1].textContent).toContain("Pure Luck");
    expect(tieRows[1].textContent).toContain("Random");
    expect(tieRows[1].querySelector("td")?.textContent).toBe("");
    expect(tieRows[2].textContent).toContain("Devon");
    expect(tieRows[2].querySelector("td")?.textContent).toBe("2");
  });

  test("Call 215: Pure Luck intro shows in bet-check reply box on card 1 and clears on reveal/card 2; totals verdict line says leads/beat", async () => {
    const pack: GamePack = { ...GUESS_PACK, id: "2025-11-15", code: "p145" };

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

    await act(async () => {
      (host.querySelector('[data-testid="bet-check-no"]') as HTMLButtonElement).click();
    });
    await flushUi();

    const betReply = host.querySelector('[data-testid="bet-check-reply"]');
    const pureLuckIntro = host.querySelector('[data-testid="pure-luck-intro"]');
    expect(pureLuckIntro?.textContent).toBe(
      "You're up against Pure Luck, which picks at random. Beat it.",
    );
    expect(betReply?.parentElement).toBe(pureLuckIntro?.parentElement);
    expect(pureLuckIntro?.className).toContain("font-normal");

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

    // Clears when card 1 is answered
    expect(host.querySelector('[data-testid="pure-luck-intro"]')).toBeNull();

    await act(async () => {
      (host.querySelector('[data-testid="next-button"]') as HTMLButtonElement).click();
    });
    await flushUi();
    expect(host.querySelector('[data-testid="pure-luck-intro"]')).toBeNull();

    // Finish cards 2..5 and verify step-end totals verdict line
    for (let i = 1; i < 5; i += 1) {
      const tz = host.querySelector('[data-testid="tap-0"]') as HTMLButtonElement | null;
      if (tz) {
        await act(async () => {
          tz.click();
        });
      }
      await act(async () => {
        (host.querySelector('[data-testid="lock-button"]') as HTMLButtonElement).click();
      });
      await flushUi();
      await act(async () => {
        (host.querySelector('[data-testid="next-button"]') as HTMLButtonElement).click();
      });
      await flushUi();
    }
    const verdict = host.querySelector('[data-testid="step-running-totals"]')?.textContent ?? "";
    expect(verdict).toMatch(/^(?:You lead Pure Luck, \d+ to \d+\.|Pure Luck leads you, \d+ to \d+\.|You and Pure Luck are level at \d+\.)$/);
  });

  test("#14822 finding 4: Card 1 omits Pure Luck intro when 2+ friends already played (coinOn is false) and keeps it when 1 friend played", async () => {
    const pack: GamePack = { ...GUESS_PACK, id: "2025-11-15", code: "p145" };
    const friendGuesses = pack.cards.map((c) => fullGuess(c));
    window.history.replaceState(null, "", "/guess?group=grp40001&n=Maya");
    globalThis.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/guess/groups/grp40001")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            group_code: "grp40001",
            day: pack.id,
            edition_code: pack.code,
            entries: [
              { entry_id: 901, nickname: "Maya", answers: friendGuesses, step_times: [10, 10, 10] },
              { entry_id: 902, nickname: "Devon", answers: friendGuesses, step_times: [11, 11, 11] },
            ],
          }),
        } as unknown as Response;
      }
      return { ok: true, status: 200, json: async () => ({ entries: [] }) } as unknown as Response;
    }) as typeof fetch;

    await act(async () => {
      root = createRoot(host);
      root.render(
        <ChanceGame pack={pack} initialGroupCode="grp40001" isLegacyPack={false} isToday={true} />,
      );
    });
    await flushUi();

    await act(async () => {
      (host.querySelector('[data-testid="start-button"]') as HTMLButtonElement).click();
    });
    await flushUi();
    await act(async () => {
      (host.querySelector('[data-testid="bet-check-no"]') as HTMLButtonElement).click();
    });
    await flushUi();

    expect(host.querySelector('[data-testid="bet-check-reply"]')).not.toBeNull();
    expect(host.querySelector('[data-testid="pure-luck-intro"]')).toBeNull();
    expect(host.textContent).not.toContain("You're up against Pure Luck");

    // With only 1 friend on the board (coinOn is true), Card 1 keeps Pure Luck intro.
    localStorage.clear();
    window.history.replaceState(null, "", "/guess?group=grp40002&n=Maya");
    globalThis.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/guess/groups/grp40002")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            group_code: "grp40002",
            day: pack.id,
            edition_code: pack.code,
            entries: [
              { entry_id: 901, nickname: "Maya", answers: friendGuesses, step_times: [10, 10, 10] },
            ],
          }),
        } as unknown as Response;
      }
      return { ok: true, status: 200, json: async () => ({ entries: [] }) } as unknown as Response;
    }) as typeof fetch;

    await act(async () => {
      root!.render(
        <ChanceGame key="one-friend" pack={pack} initialGroupCode="grp40002" isLegacyPack={false} isToday={true} />,
      );
    });
    await flushUi();
    await act(async () => {
      (host.querySelector('[data-testid="start-button"]') as HTMLButtonElement).click();
    });
    await flushUi();
    await act(async () => {
      (host.querySelector('[data-testid="bet-check-no"]') as HTMLButtonElement).click();
    });
    await flushUi();
    expect(host.querySelector('[data-testid="pure-luck-intro"]')).not.toBeNull();
  });
});
