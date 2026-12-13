/** @jest-environment jsdom */
/**
 * Guard tests for follow-up fixes:
 * (a) ChanceGame.tsx applyAccountDaily uses per-group `${groupCode}:you` marker,
 *     never the unread plain `"you"`.
 * (b) Showdown pass-and-play clears a waiting send button (`submitting`) when
 *     the signed-in account changes mid-send.
 * (c) A reader part-way through today's Daily who taps Play lands on the Play
 *     menu (/guess/start) and can resume where they stopped via Carry on.
 */
import { readFileSync } from "node:fs";
import { join } from "node:path";
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

let mockPathname = "/";
jest.mock("next/navigation", () => ({
  usePathname: () => mockPathname,
}));

jest.mock("@/lib/analytics/core", () => ({
  trackEvent: jest.fn(),
}));

jest.mock("@/components/Analytics", () => ({
  useAnalyticsContext: () => ({ track: jest.fn() }),
}));

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

const mockDeckCards = Array.from({ length: 12 }, (_, idx) => ({
  id: `srv-followup-${idx + 1}`,
  topic: "Science" as const,
  prompt: `Sample forecast ${idx + 1}: will Station ${idx + 1} clear 50%?`,
  sub: "Made-up card for follow-up guard test",
  answer: 40 + (idx % 5) * 10,
}));

jest.mock("@/lib/guess/rodeoServed", () => ({
  useRodeoDeck: () => ({
    ready: true,
    cards: mockDeckCards,
    readLabel: "Nov 15, 2024",
    served: true,
  }),
}));

import * as AuthProviderModule from "@/components/AuthProvider";
import ChanceGame from "@/app/guess/ChanceGame";
import StartPageClient from "@/app/guess/start/StartPageClient";
import ShowdownPage from "@/app/guess/showdown/page";
import BottomNav from "@/components/BottomNav";
import DesktopNav from "@/components/DesktopNav";
import { emptyEntry } from "@/lib/guess/engine";
import { GUESS_PACK } from "@/lib/guess/pack";
import { pacificTodayPackId, saveGame } from "@/lib/guess/storage";
import type { GamePack } from "@/lib/guess/types";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

async function flushUi(rounds = 4): Promise<void> {
  for (let i = 0; i < rounds; i += 1) {
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
  }
}

const PUBLIC_SHOWDOWN_CARDS = Array.from({ length: 10 }, (_, idx) => ({
  id: `srv-fu-card-${idx + 1}`,
  card_id: 9500 + idx,
  prompt: `Sample forecast ${idx + 1}: will Harbor ${idx + 1} finish early?`,
  sub: "Invented test card",
  topic: "Tech",
  emoji: "🔬",
}));

describe("Follow-up account switch, marker cleanup, and mid-game resume", () => {
  const originalFetch = global.fetch;
  let host: HTMLDivElement;
  let root: Root | null = null;

  beforeEach(() => {
    mockPathname = "/";
    window.localStorage.clear();
    window.sessionStorage.clear();
    window.scrollTo = jest.fn();
    jest.spyOn(window.history, "replaceState").mockImplementation(() => {});
    jest.spyOn(window.history, "pushState").mockImplementation(() => {});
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
    host.remove();
    global.fetch = originalFetch;
    jest.restoreAllMocks();
    jest.useRealTimers();
  });

  it("(a) ChanceGame.tsx applyAccountDaily never adds the unread plain 'you' marker", () => {
    const src = readFileSync(join(process.cwd(), "app/guess/ChanceGame.tsx"), "utf8");
    const applyStart = src.indexOf("const applyAccountDaily =");
    expect(applyStart).toBeGreaterThan(-1);
    const applyEnd = src.indexOf("\n    };", applyStart);
    const applyBlock = src.slice(applyStart, applyEnd > applyStart ? applyEnd : applyStart + 1800);

    expect(applyBlock).not.toMatch(/savedKeysRef\.current\.add\(\s*["']you["']\s*\)/);
    expect(applyBlock).toContain(":you");
  });

  it("(b) Showdown pass-and-play clears the waiting send button when the account switches mid-send", async () => {
    let activeUser: string | null = "user-a";
    jest.spyOn(AuthProviderModule, "useOptionalAuthContext").mockImplementation(() => ({
      user: activeUser
        ? ({ uid: activeUser } as NonNullable<ReturnType<typeof AuthProviderModule.useOptionalAuthContext>>["user"])
        : null,
      isLoading: false,
      isAuthenticated: Boolean(activeUser),
      isAuthAvailable: true,
      authError: null,
      signInWithGoogle: async () => {},
      signInWithApple: async () => {},
      signOut: async () => {},
      getToken: async () => "test-token",
    }));

    let resolveSubmit: ((resp: Response) => void) | null = null;
    let submitCalls = 0;

    global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/api/guess/showdown/rounds") && init?.method === "POST") {
        return {
          ok: true,
          status: 201,
          json: async () => ({
            round_code: "midswitch123",
            share_path: "/guess/showdown/r/midswitch123",
            created_at: "2024-11-15T10:00:00Z",
            expires_at: "2024-11-22T10:00:00Z",
            seat_count: 0,
            seats_remaining: 6,
            cards: PUBLIC_SHOWDOWN_CARDS,
            seats: [],
          }),
        } as Response;
      }
      if (url.includes("/api/guess/showdown/rounds/midswitch123/entries") && init?.method === "POST") {
        submitCalls += 1;
        return new Promise<Response>((resolve) => {
          resolveSubmit = resolve;
        });
      }
      if (url.includes("/api/guess/my-games")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({ daily_played: false, daily_game: null, games: [] }),
        } as Response;
      }
      return { ok: true, status: 200, json: async () => ({}) } as Response;
    }) as jest.Mock;

    root = createRoot(host);
    await act(async () => {
      root?.render(<ShowdownPage />);
    });
    await flushUi();

    await act(async () => {
      (host.querySelector('[data-testid="showdown-start-link"]') as HTMLButtonElement).click();
    });
    await flushUi();

    for (let cardIdx = 0; cardIdx < 9; cardIdx += 1) {
      await act(async () => {
        (host.querySelector('[data-testid="showdown-next-card"]') as HTMLButtonElement).click();
      });
      await flushUi(2);
    }

    const submitBtnBefore = host.querySelector('[data-testid="showdown-submit"]') as HTMLButtonElement;
    expect(submitBtnBefore).not.toBeNull();
    expect(submitBtnBefore.textContent).toBe("See who won");
    expect(submitBtnBefore.disabled).toBe(false);

    // Tap "See who won" — request remains in-flight for user-a.
    await act(async () => {
      submitBtnBefore.click();
    });
    await flushUi(2);

    expect(submitCalls).toBe(1);
    const submitBtnWaiting = host.querySelector('[data-testid="showdown-submit"]') as HTMLButtonElement;
    expect(submitBtnWaiting.disabled).toBe(true);
    expect(submitBtnWaiting.textContent).toBe("Saving...");

    // Switch signed-in account while the submit request is still waiting.
    activeUser = "user-b";
    await act(async () => {
      root?.render(<ShowdownPage />);
    });
    await flushUi(2);

    // Neither a disabled "Saving..." button nor a waiting send remains visible.
    const buttonsAfterSwitch = Array.from(host.querySelectorAll("button"));
    expect(buttonsAfterSwitch.some((btn) => btn.textContent?.includes("Saving..."))).toBe(false);
    const submitBtnAfterSwitch = host.querySelector('[data-testid="showdown-submit"]') as HTMLButtonElement | null;
    if (submitBtnAfterSwitch) {
      expect(submitBtnAfterSwitch.disabled).toBe(false);
      expect(submitBtnAfterSwitch.textContent).toBe("See who won");
    }

    // Source guard: ShowdownGame's account-switch effect clears submitting unconditionally on change.
    const showdownSrc = readFileSync(join(process.cwd(), "app/guess/showdown/page.tsx"), "utf8");
    const authEffectMatch = showdownSrc.match(/const changed = prevAuthKeyRef\.current[\s\S]*?if \(changed && finalServerRound\)/);
    expect(authEffectMatch).not.toBeNull();
    expect(authEffectMatch![0]).toContain("setSubmitting(false)");

    // Late error from user-a must neither re-lock nor show stale error on user-b.
    await act(async () => {
      resolveSubmit?.({
        ok: false,
        status: 500,
        json: async () => ({ detail: "stale failure" }),
      } as Response);
    });
    await flushUi(2);

    const submitBtnAfterLateSettle = host.querySelector('[data-testid="showdown-submit"]') as HTMLButtonElement | null;
    if (submitBtnAfterLateSettle) {
      expect(submitBtnAfterLateSettle.disabled).toBe(false);
    }
    expect(host.querySelector('[data-testid="showdown-submit-error"]')).toBeNull();
  });

  it("(c) reader part-way through today's Daily taps Play -> lands on /guess/start menu -> resumes where stopped", async () => {
    jest.useFakeTimers({ now: new Date("2024-11-15T18:00:00Z") });
    jest.spyOn(AuthProviderModule, "useOptionalAuthContext").mockImplementation(() => null);

    const todayPack: GamePack = { ...GUESS_PACK, id: pacificTodayPackId() };
    const inProgressEntry = emptyEntry(todayPack, "You", "here");
    for (let i = 0; i < 4; i += 1) {
      inProgressEntry.guesses[i] = 50;
    }

    // Stopped part-way through today's Daily on Card 5 (index 4).
    saveGame({
      packId: todayPack.id,
      phase: "play",
      index: 4,
      turn: 0,
      here: [inProgressEntry],
      link: [],
    });

    root = createRoot(host);

    // 1. Tapping Play while mid-game on /guess or any tab targets /guess/start.
    for (const currentPath of ["/guess", "/"]) {
      mockPathname = currentPath;
      await act(async () => {
        root?.render(
          <div>
            <DesktopNav />
            <BottomNav />
          </div>,
        );
      });
      await flushUi(2);

      const playLinks = Array.from(host.querySelectorAll("a")).filter((a) =>
        a.textContent?.includes("Play"),
      );
      expect(playLinks.length).toBeGreaterThanOrEqual(2);
      for (const link of playLinks) {
        expect(link.getAttribute("href")).toBe("/guess/start");
      }
    }

    // 2. The /guess/start menu offers Play today's game (/guess?from=start).
    mockPathname = "/guess/start";
    await act(async () => {
      root?.render(<StartPageClient />);
    });
    await flushUi(2);

    const startDoor = host.querySelector('[data-testid="start-today"]') as HTMLAnchorElement;
    expect(startDoor).not.toBeNull();
    expect(startDoor.getAttribute("href")).toBe("/guess?from=start");
    expect(startDoor.textContent).toBe("Play today's game");

    // 3. Opening /guess?from=start offers Carry on and resumes at Card 5 where stopped.
    mockPathname = "/guess";
    await act(async () => {
      root?.render(<ChanceGame pack={todayPack} autoStartFromDoor={true} />);
    });
    await flushUi(2);

    const carryOnBtn = host.querySelector('[data-testid="carry-on"]') as HTMLButtonElement;
    expect(carryOnBtn).not.toBeNull();

    await act(async () => {
      carryOnBtn.click();
    });
    await flushUi(2);

    expect(host.textContent).toContain(`5 of ${todayPack.cards.length}`);
    expect(host.textContent).toContain(todayPack.cards[4].prompt);
  });
});
