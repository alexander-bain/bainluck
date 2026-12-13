/** @jest-environment jsdom */
import fs from "node:fs";
import path from "node:path";
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

const mockTrackEvent = jest.fn();

jest.mock("@/lib/analytics/core", () => ({
  trackEvent: (...args: unknown[]) => mockTrackEvent(...args),
}));

jest.mock("next/navigation", () => ({
  __esModule: true,
  useRouter: () => ({ push: jest.fn(), replace: jest.fn(), prefetch: jest.fn() }),
}));

jest.mock("@/hooks", () => ({
  __esModule: true,
  usePageTracking: () => undefined,
  useScrollDepth: () => undefined,
  useEngagementTime: () => undefined,
}));

const recordedSteps: string[] = [];

jest.mock("@/lib/funnelCount", () => ({
  __esModule: true,
  recordFunnelStep: (door: string, step: string) => {
    recordedSteps.push(`${door}:${step}`);
  },
  checkAndRecordFunnelReturn: () => undefined,
  recordGuessFirstDayFact: () => false,
  flushFunnelCounts: async () => undefined,
}));

jest.mock("@/lib/firebase", () => ({
  __esModule: true,
  preloadFirebaseAuth: jest.fn().mockResolvedValue(undefined),
  BACKEND_AUTH_KEY: "bainluck_backendAuth",
  getIdTokenAfterAuthReady: jest.fn().mockResolvedValue(null),
}));

const mockAuth = {
  user: null,
  isAuthenticated: false,
  isLoading: false,
  isAuthAvailable: true,
  authError: null,
  signInWithGoogle: jest.fn().mockResolvedValue(undefined),
  signInWithApple: jest.fn().mockResolvedValue(undefined),
  signOut: jest.fn().mockResolvedValue(undefined),
  getToken: jest.fn().mockResolvedValue(null),
};

jest.mock("@/components/AuthProvider", () => ({
  __esModule: true,
  useOptionalAuthContext: () => mockAuth,
}));

import ChanceGame from "@/app/guess/ChanceGame";
import {
  SHOW_WEBSITE_DAILY_EMAIL_REMINDER,
  SHOW_WEBSITE_GET_APP_ROW,
  canInstallAppleApp,
} from "@/app/guess/BackTomorrowChecklist";
import { KNOWN_EVENT_NAMES, sanitizeEvent } from "@/lib/analytics/sanitize";
import { APP_STORE_CAMPAIGNS, APP_STORE_PROVIDER_TOKEN, appStoreCampaignUrl } from "@/lib/brandCopy";
import { emptyEntry, fullGuess } from "@/lib/guess/engine";
import { dailyCheckInForBrowser } from "@/lib/guess/dailyCheckIn";
import { saveBetCheckAnswer, saveGame } from "@/lib/guess/storage";
import type { GamePack } from "@/lib/guess/types";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const IPHONE_UA =
  "Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Mobile/15E148 Safari/604.1";
const ANDROID_UA =
  "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36";

const SAMPLE_PACK: GamePack = {
  id: "2025-11-15",
  code: "t585",
  asOf: "Morning edition",
  perRound: 1,
  steps: [{ name: "Warm-up", how: "Tap above or below 50%." }],
  topics: ["Tech"],
  cards: [
    {
      id: "c-15585",
      kind: "side",
      flavor: "side",
      ours: false,
      topic: "Tech",
      emoji: "🚀",
      prompt: "Will Cedar Lab ship its open release before July?",
      short: "Cedar Lab ships",
      context: "Sample product milestone.",
      extras: [],
      answer: 58,
    },
  ],
};

async function flushUi(rounds = 8): Promise<void> {
  for (let i = 0; i < rounds; i += 1) {
    await act(async () => {
      await Promise.resolve();
    });
  }
}

function trackedEventsOf(name: string): Record<string, unknown>[] {
  return mockTrackEvent.mock.calls
    .filter(([evName]) => evName === name)
    .map(([, params]) => (params ?? {}) as Record<string, unknown>);
}

describe("#15585 Ruling 778: C — website app ask on Apple devices and notify check-in", () => {
  let host: HTMLDivElement | null = null;
  let root: Root | null = null;
  const origFetch = globalThis.fetch;
  const origScrollTo = window.scrollTo;
  const origUA = navigator.userAgent;
  const origTouch = navigator.maxTouchPoints;

  function setDeviceUA(userAgent: string, maxTouchPoints = 0) {
    Object.defineProperty(navigator, "userAgent", { configurable: true, value: userAgent });
    Object.defineProperty(navigator, "maxTouchPoints", { configurable: true, value: maxTouchPoints });
  }

  function mockBoards(entriesCount: number) {
    const entries = Array.from({ length: entriesCount }, (_, i) => ({
      entry_id: 200 + i,
      rank: i + 1,
      nickname: i === 0 ? "Maya" : `Devon ${i + 1}`,
      points: 150 - i * 10,
      step_points: [150 - i * 10],
      step_labels: ["Warm"],
      total_time_seconds: 12 + i,
    }));
    globalThis.fetch = jest.fn(async (url: RequestInfo | URL) => {
      const s = String(url);
      if (s.includes("/api/guess/board")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            day: SAMPLE_PACK.id,
            edition_code: SAMPLE_PACK.code,
            steps: SAMPLE_PACK.steps.map((st) => ({ name: st.name })),
            page: 1,
            page_size: 20,
            total_count: entries.length,
            total_pages: 1,
            me: entries[0] ?? null,
            pure_luck: null,
            entries,
          }),
        };
      }
      return {
        ok: true,
        status: 200,
        json: async () => ({
          day: SAMPLE_PACK.id,
          mode: "session",
          stage: "first_session",
          pct: null,
          basis: "",
          asks_accepted: [],
        }),
      };
    }) as unknown as typeof fetch;
  }

  async function mountFinishedGame({ returning = false }: { returning?: boolean } = {}) {
    saveBetCheckAnswer("no");
    const me = {
      ...emptyEntry(SAMPLE_PACK, "Maya", "here"),
      entryId: 200,
      guesses: [fullGuess(SAMPLE_PACK.cards[0])],
      times: [10],
    };
    if (returning) {
      saveGame({
        packId: "2025-11-13",
        phase: "results",
        index: 0,
        turn: 0,
        here: [me],
        link: [],
        groupCode: null,
      });
    }
    saveGame({
      packId: SAMPLE_PACK.id,
      phase: "results",
      index: 0,
      turn: 0,
      here: [me],
      link: [],
      groupCode: null,
    });
    await act(async () => {
      root!.render(<ChanceGame pack={SAMPLE_PACK} isLegacyPack={false} isToday={true} />);
    });
    await flushUi();
  }

  beforeEach(() => {
    window.localStorage.clear();
    recordedSteps.length = 0;
    mockTrackEvent.mockReset();
    window.scrollTo = jest.fn();
    host = document.createElement("div");
    document.body.appendChild(host);
    root = createRoot(host);
  });

  afterEach(async () => {
    if (root) {
      await act(async () => {
        root!.unmount();
      });
      root = null;
    }
    host?.remove();
    host = null;
    globalThis.fetch = origFetch;
    window.scrollTo = origScrollTo;
    Object.defineProperty(navigator, "userAgent", { configurable: true, value: origUA });
    Object.defineProperty(navigator, "maxTouchPoints", { configurable: true, value: origTouch });
    window.localStorage.clear();
  });

  it("recognizes Apple devices that can install the app and excludes Android, Windows, Linux, and ChromeOS", () => {
    expect(canInstallAppleApp({ userAgent: IPHONE_UA })).toBe(true);
    expect(
      canInstallAppleApp({
        userAgent: "Mozilla/5.0 (iPad; CPU OS 17_6 like Mac OS X) AppleWebKit/605.1.15 Safari/604.1",
      }),
    ).toBe(true);
    expect(
      canInstallAppleApp({
        userAgent: "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 Safari/605.1.15",
      }),
    ).toBe(true);
    expect(canInstallAppleApp({ userAgent: ANDROID_UA })).toBe(false);
    expect(
      canInstallAppleApp({
        userAgent: "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36",
      }),
    ).toBe(false);
    expect(
      canInstallAppleApp({
        userAgent: "Mozilla/5.0 (X11; CrOS x86_64 14541.0.0) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36",
      }),
    ).toBe(false);
  });

  it("shows the Get the app ask on an iPhone before answering Back tomorrow?, keeps #15229 solo invite placement, and wires web-game-get-the-app", async () => {
    setDeviceUA(IPHONE_UA, 5);
    mockBoards(1);
    await mountFinishedGame({ returning: false });

    const expectedHref = appStoreCampaignUrl(APP_STORE_CAMPAIGNS.gameGetTheApp, APP_STORE_PROVIDER_TOKEN);
    const appCard = host!.querySelector('[data-testid="results-get-app-card"]');
    expect(appCard).not.toBeNull();
    expect(appCard?.textContent).toContain("It tells you when a new game is ready.");

    const appBtn = host!.querySelector('[data-testid="results-get-app-button"]') as HTMLAnchorElement;
    expect(appBtn).not.toBeNull();
    expect(appBtn.getAttribute("href")).toBe(expectedHref);
    expect(expectedHref).toContain("ct=web-game-get-the-app");

    // #15229 solo board invite still stays in place before Yes opens the checklist.
    expect(host!.querySelector('[data-testid="solo-board-invite"]')).not.toBeNull();

    // Tapping Get the app marks it done and counts it.
    appBtn.addEventListener("click", (e) => e.preventDefault());
    await act(async () => {
      appBtn.click();
    });
    await flushUi();

    expect(host!.querySelector('[data-testid="results-get-app-card"]')?.getAttribute("data-done")).toBe("yes");
    expect(host!.querySelector('[data-testid="results-get-app-button"]')).toBeNull();
    expect(recordedSteps).toContain("G:get_app_tap");
    expect(trackedEventsOf("guess_get_app_tap")).toEqual([
      {
        guess_day: SAMPLE_PACK.id,
        surface: "results_card",
        campaign: "web-game-get-the-app",
        has_group: true,
        is_legacy_pack: false,
      },
    ]);

    // Answering Yes expands the 3-row checklist (0 -> 1 of 3 already ticked) without duplicating Get the app or Challenge a friend.
    await act(async () => {
      host!.querySelector<HTMLButtonElement>('[data-testid="return-self-yes"]')!.click();
    });
    await flushUi();

    expect(host!.querySelector('[data-testid="results-get-app-card"]')).toBeNull();
    expect(host!.querySelector('[data-testid="solo-board-invite"]')).toBeNull();
    expect(host!.querySelector('[data-testid="solo-board-plain-note"]')).not.toBeNull();
    const checklist = host!.querySelector('[data-testid="back-tomorrow-checklist"]')!;
    expect(checklist.querySelector('[data-testid="back-tomorrow-checklist-count"]')?.textContent).toBe("1 of 3");
    expect(checklist.querySelector('[data-testid="checklist-row-get-app"]')?.getAttribute("data-done")).toBe("yes");
  });

  it("opens 3-row checklist on an iPhone when Yes is tapped first, and tapping Get the app checks off 1 of 3 and counts checklist surface", async () => {
    setDeviceUA(IPHONE_UA, 5);
    mockBoards(2);
    await mountFinishedGame({ returning: false });

    await act(async () => {
      host!.querySelector<HTMLButtonElement>('[data-testid="return-self-yes"]')!.click();
    });
    await flushUi();

    const checklist = host!.querySelector('[data-testid="back-tomorrow-checklist"]')!;
    expect(checklist.querySelector('[data-testid="back-tomorrow-checklist-count"]')?.textContent).toBe("0 of 3");
    const rowBtn = checklist.querySelector('[data-testid="checklist-btn-get-app"]') as HTMLAnchorElement;
    expect(rowBtn).not.toBeNull();
    expect(rowBtn.getAttribute("href")).toBe(
      appStoreCampaignUrl(APP_STORE_CAMPAIGNS.gameGetTheApp, APP_STORE_PROVIDER_TOKEN),
    );
    rowBtn.addEventListener("click", (e) => e.preventDefault());
    await act(async () => {
      rowBtn.click();
    });
    await flushUi();

    expect(checklist.querySelector('[data-testid="back-tomorrow-checklist-count"]')?.textContent).toBe("1 of 3");
    expect(checklist.querySelector('[data-testid="checklist-row-get-app"]')?.getAttribute("data-done")).toBe("yes");
    expect(checklist.querySelector('[data-testid="checklist-btn-get-app"]')).toBeNull();
    expect(recordedSteps).toContain("G:get_app_tap");
    expect(trackedEventsOf("guess_get_app_tap")).toEqual([
      {
        guess_day: SAMPLE_PACK.id,
        surface: "checklist",
        campaign: "web-game-get-the-app",
        has_group: true,
        is_legacy_pack: false,
      },
    ]);
  });

  it("shows the Get the app ask on an iPhone for a returning player who no longer sees Back tomorrow?", async () => {
    setDeviceUA(IPHONE_UA, 5);
    mockBoards(2);
    await mountFinishedGame({ returning: true });

    expect(host!.querySelector('[data-testid="return-self-forecast"]')).toBeNull();
    const appCard = host!.querySelector('[data-testid="results-get-app-card"]');
    expect(appCard).not.toBeNull();
    const appLink = appCard!.querySelector('[data-testid="results-get-app-button"]') as HTMLAnchorElement;
    expect(appLink.getAttribute("href")).toBe(
      appStoreCampaignUrl(APP_STORE_CAMPAIGNS.gameGetTheApp, APP_STORE_PROVIDER_TOKEN),
    );
  });

  it("treats Skip on notify_channel as asked so the next day's check-in resumes calendar rotation (#15589)", async () => {
    setDeviceUA(IPHONE_UA, 5);
    mockBoards(2);
    await mountFinishedGame({ returning: false });

    expect(host!.querySelector('[data-testid="daily-check-in"]')?.textContent).toContain(
      "How should we tell you when tomorrow's game is ready?",
    );
    await act(async () => {
      host!.querySelector<HTMLButtonElement>('[data-testid="daily-check-in-skip"]')!.click();
    });
    await flushUi();

    expect(dailyCheckInForBrowser("2025-11-14").topic).toBe("length");
    expect(dailyCheckInForBrowser("2025-11-17").topic).toBe("length");
  });

  it("leaves the result screen unchanged on non-Apple devices (Android / Windows) for both first-session and returning players", async () => {
    setDeviceUA(ANDROID_UA, 5);
    mockBoards(2);
    await mountFinishedGame({ returning: false });

    expect(host!.querySelector('[data-testid="results-get-app-card"]')).toBeNull();
    await act(async () => {
      host!.querySelector<HTMLButtonElement>('[data-testid="return-self-yes"]')!.click();
    });
    await flushUi();

    const checklist = host!.querySelector('[data-testid="back-tomorrow-checklist"]')!;
    expect(checklist.querySelector('[data-testid="checklist-row-get-app"]')).toBeNull();
    expect(checklist.querySelector('[data-testid="back-tomorrow-checklist-count"]')?.textContent).toBe("0 of 2");

    // Returning player on Android also sees no app ask.
    await act(async () => {
      root!.unmount();
    });
    host!.remove();
    host = document.createElement("div");
    document.body.appendChild(host);
    root = createRoot(host);
    window.localStorage.clear();
    await mountFinishedGame({ returning: true });
    expect(host!.querySelector('[data-testid="results-get-app-card"]')).toBeNull();
  });

  it("pins campaign budget, sanitize allowlist, email switch off, and /privacy untouched", () => {
    expect(SHOW_WEBSITE_GET_APP_ROW).toBe(true);
    expect(SHOW_WEBSITE_DAILY_EMAIL_REMINDER).toBe(false);
    expect(APP_STORE_CAMPAIGNS.gameGetTheApp).toBe("web-game-get-the-app");
    expect(Object.keys(APP_STORE_CAMPAIGNS).sort()).toEqual([
      "banner",
      "bannerCollectionPage",
      "bannerEventPage",
      "footerBadge",
      "footerGetTheApp",
      "gameGetTheApp",
    ]);

    expect(KNOWN_EVENT_NAMES.has("guess_get_app_tap")).toBe(true);
    const cleanGetApp = sanitizeEvent("guess_get_app_tap", {
      guess_day: "2025-11-15",
      surface: "results_card",
      campaign: "web-game-get-the-app",
      has_group: false,
      is_legacy_pack: false,
      nickname: "Maya",
      email: "maya@example.com",
    });
    expect(cleanGetApp?.params).toEqual({
      guess_day: "2025-11-15",
      surface: "results_card",
      campaign: "web-game-get-the-app",
      has_group: false,
      is_legacy_pack: false,
    });

    const cleanPrompt = sanitizeEvent("guess_daily_prompt", {
      guess_day: "2025-11-15",
      prompt_topic: "notify_channel",
      prompt_answer: "email",
      has_group: false,
      is_legacy_pack: false,
      email: "maya@example.com",
    });
    expect(cleanPrompt?.params).toEqual({
      guess_day: "2025-11-15",
      prompt_topic: "notify_channel",
      prompt_answer: "email",
      has_group: false,
      is_legacy_pack: false,
    });

    const privacySource = fs.readFileSync(
      path.resolve(__dirname, "../../app/privacy/page.tsx"),
      "utf8",
    );
    expect(privacySource).not.toContain("SHOW_WEBSITE_DAILY_EMAIL_REMINDER");
  });
});
