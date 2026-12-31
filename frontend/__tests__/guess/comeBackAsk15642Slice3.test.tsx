/** @jest-environment jsdom */
/**
 * #15642 Slice 3 — The one come-back ask, More to play side-by-side, What Bain Luck is:
 *  - Renders ComeBackAskCard ("Tomorrow's game, on your phone.") directly after
 *    "Your 15 cards" (and above "More to play"), with 3 app reasons and
 *    "Get the app", "Email me instead", and "No thanks".
 *  - Renders "More to play" with Rodeo and Showdown in a 2-column side-by-side grid.
 *  - Renders "What Bain Luck is" right below "More to play" with link to `/discover`
 *    counting `guess_results_tap` (`what_bain_luck_is_discover`).
 *  - Bottom one-tap question (`daily-check-in`) renders set questions without repeating
 *    the notification question.
 */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

const mockTrackEvent = jest.fn();
const mockRecordFunnelStep = jest.fn();

jest.mock("@/lib/analytics/core", () => ({
  trackEvent: (...args: unknown[]) => mockTrackEvent(...args),
}));

jest.mock("@/lib/funnelCount", () => ({
  __esModule: true,
  recordFunnelStep: (...args: unknown[]) => mockRecordFunnelStep(...args),
  checkAndRecordFunnelReturn: () => undefined,
  recordGuessFirstDayFact: () => false,
  flushFunnelCounts: async () => undefined,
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
import { COME_BACK_ASK_COPY } from "@/app/guess/BackTomorrowChecklist";
import { saveNotifyChannelState } from "@/lib/guess/dailyCheckIn";
import { sanitizeEvent } from "@/lib/analytics/sanitize";
import { emptyEntry, fullGuess } from "@/lib/guess/engine";
import { GUESS_PACK } from "@/lib/guess/pack";
import { saveBetCheckAnswer, saveGame } from "@/lib/guess/storage";
import type { GamePack } from "@/lib/guess/types";

function mockJsonResponse(status: number, body: unknown): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
    text: async () => JSON.stringify(body),
  } as unknown as Response;
}

async function flushUi(rounds = 8): Promise<void> {
  for (let i = 0; i < rounds; i += 1) {
    await act(async () => {
      await new Promise((r) => setTimeout(r, 0));
    });
  }
}

describe("#15642 Slice 3 — Come-back ask, More to play side-by-side, What Bain Luck is", () => {
  let host: HTMLDivElement;
  let root: Root | null = null;

  beforeEach(() => {
    localStorage.clear();
    sessionStorage.clear();
    mockTrackEvent.mockClear();
    mockRecordFunnelStep.mockClear();
    (globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true;
    saveBetCheckAnswer("no");

    global.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/guess/day/") && url.includes("/board")) {
        return mockJsonResponse(200, {
          day: "2024-01-15",
          entry_count: 1,
          players: [],
          score_curve: [],
        });
      }
      return mockJsonResponse(200, { ok: true });
    }) as typeof fetch;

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
  });

  it("orders Your 15 cards -> ComeBackAskCard -> More to play (grid-cols-2) -> What Bain Luck is -> fun-vote -> daily-check-in -> details", async () => {
    const pack: GamePack = { ...GUESS_PACK, id: "2024-01-15", code: "s3a" };
    const me = emptyEntry(pack, "Maya", "here");
    me.guesses = pack.cards.map((c) => fullGuess(c));
    saveGame({
      packId: pack.id,
      phase: "results",
      index: pack.cards.length - 1,
      turn: 0,
      here: [me],
      link: [],
    });

    await act(async () => {
      root = createRoot(host);
      root.render(<ChanceGame pack={pack} initialGroupCode={null} isLegacyPack={false} isToday={true} />);
    });
    await flushUi();

    const yourCards = host.querySelector('[data-testid="your-cards-panel"]') as HTMLElement;
    const comeBack = host.querySelector('[data-testid="come-back-ask-card"]') as HTMLElement;
    const moreToPlay = host.querySelector('[data-testid="results-more-ways"]') as HTMLElement;
    const whatIs = host.querySelector('[data-testid="what-bain-luck-is"]') as HTMLElement;
    const funVote = host.querySelector('[data-testid="fun-vote"]') as HTMLElement;
    const checkIn = host.querySelector('[data-testid="daily-check-in"]') as HTMLElement;
    const details = host.querySelector('[data-testid="results-more-details"]') as HTMLElement;

    expect(yourCards).not.toBeNull();
    expect(comeBack).not.toBeNull();
    expect(moreToPlay).not.toBeNull();
    expect(whatIs).not.toBeNull();
    expect(funVote).not.toBeNull();
    expect(checkIn).not.toBeNull();
    expect(details).not.toBeNull();

    // Strict top-to-bottom order (Beat 4: fun-vote sits inside folded details so at most 1 optional survey sits above it).
    expect(yourCards.compareDocumentPosition(comeBack) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(comeBack.compareDocumentPosition(moreToPlay) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(moreToPlay.compareDocumentPosition(whatIs) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(whatIs.compareDocumentPosition(checkIn) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(checkIn.compareDocumentPosition(details) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(details.contains(funVote)).toBe(true);

    // Old separate get-the-app row is gone
    expect(host.querySelector('[data-testid="results-get-app-card"]')).toBeNull();

    // More to play puts Rodeo & Showdown side-by-side
    const moreGrid = moreToPlay.querySelector(".grid.grid-cols-2");
    expect(moreGrid).not.toBeNull();
    expect(moreGrid?.querySelector('[data-testid="results-way-rodeo"]')).not.toBeNull();
    expect(moreGrid?.querySelector('[data-testid="results-way-showdown"]')).not.toBeNull();

    // Dark panel styling, white button, two 44px underlined links
    expect(comeBack.className).toContain("bg-text-primary");
    expect(comeBack.className).toContain("text-white");
    const appLink = comeBack.querySelector('[data-testid="come-back-get-app-button"]') as HTMLAnchorElement;
    const emailLink = comeBack.querySelector('[data-testid="come-back-email-button"]') as HTMLButtonElement;
    const dontLink = comeBack.querySelector('[data-testid="come-back-no-thanks-button"]') as HTMLButtonElement;
    expect(appLink.className).toContain("bg-surface-card");
    expect(appLink.className).toContain("text-text-primary");
    expect(emailLink.className).toContain("underline");
    expect(emailLink.className).toContain("min-h-[44px]");
    expect(dontLink.className).toContain("underline");
    expect(dontLink.className).toContain("min-h-[44px]");

    // What Bain Luck is uses ruled copy, links to /discover, and counts tap cleanly
    expect(whatIs.textContent).toContain("Every card was a live number");
    expect(whatIs.textContent).toContain(
      "Bain Luck shows what the world thinks will happen, as one clear percentage. Nothing to bet, nothing to buy.",
    );
    const discoverLink = whatIs.querySelector('[data-testid="results-discover-link"]') as HTMLAnchorElement;
    expect(discoverLink.textContent).toBe("See what is moving today");
    expect(discoverLink.getAttribute("href")).toBe("/discover");
    discoverLink.addEventListener("click", (e) => e.preventDefault());
    await act(async () => {
      discoverLink.click();
    });
    expect(mockTrackEvent).toHaveBeenCalledWith(
      "guess_results_tap",
      expect.objectContaining({
        guess_day: "2024-01-15",
        tap_target: "open_discover",
      }),
    );

    const sanitized = sanitizeEvent("guess_results_tap", {
      guess_day: "2024-01-15",
      tap_target: "open_discover",
      has_group: false,
      is_legacy_pack: false,
    });
    expect(sanitized?.params.tap_target).toBe("open_discover");

    // Copy ban check on all new Slice 3 copy
    for (const s of [
      COME_BACK_ASK_COPY.heading,
      ...COME_BACK_ASK_COPY.reasons,
      COME_BACK_ASK_COPY.getApp,
      COME_BACK_ASK_COPY.emailInstead,
      COME_BACK_ASK_COPY.noThanks,
      whatIs.textContent ?? "",
      moreToPlay.textContent ?? "",
    ]) {
      const stripped = s.replace(/Nothing to bet, nothing to buy\./g, "");
      expect(stripped).not.toMatch(/\b(bet|bets|betting|wager|wagers|sportsbook|bookmaker|oddsmaker|odds)\b/i);
      expect(s).not.toMatch(/[\u2014\u2013]|--/);
    }
  });

  it("keeps Get the app button on today's card when app_notification was stored on an earlier day and counts app_notification once", async () => {
    saveNotifyChannelState({ status: "answered", answer: "app_notification", day: "2024-01-14" });
    const pack: GamePack = { ...GUESS_PACK, id: "2024-01-15", code: "s3b" };
    const me = emptyEntry(pack, "Maya", "here");
    me.guesses = pack.cards.map((c) => fullGuess(c));
    saveGame({
      packId: pack.id,
      phase: "results",
      index: pack.cards.length - 1,
      turn: 0,
      here: [me],
      link: [],
    });

    await act(async () => {
      root = createRoot(host);
      root.render(<ChanceGame pack={pack} initialGroupCode={null} isLegacyPack={false} isToday={true} />);
    });
    await flushUi();

    expect(host.querySelector('[data-testid="come-back-ask-card"]')?.getAttribute("data-done")).toBe("no");
    expect(host.querySelector('[data-testid="come-back-get-app-mark"]')).toBeNull();
    expect(host.querySelector('[data-testid="come-back-ask-note"]')).toBeNull();
    const appLink = host.querySelector('[data-testid="come-back-get-app-button"]') as HTMLAnchorElement;
    expect(appLink).not.toBeNull();
    expect(appLink.textContent).toBe("Get the app");

    // Tapping Get the app today shows today's tick + note and tracks get-app tap without re-emitting app_notification
    appLink.addEventListener("click", (e) => e.preventDefault());
    await act(async () => {
      appLink.click();
    });
    await flushUi();

    expect(host.querySelector('[data-testid="come-back-ask-card"]')?.getAttribute("data-done")).toBe("yes");
    expect(host.querySelector('[data-testid="come-back-get-app-mark"]')).not.toBeNull();
    expect(host.querySelector('[data-testid="come-back-ask-note"]')?.textContent).toBe("Thanks, noted.");
    expect(host.querySelector('[data-testid="come-back-get-app-button"]')).not.toBeNull();
    expect(mockTrackEvent).toHaveBeenCalledWith(
      "guess_get_app_tap",
      expect.objectContaining({ guess_day: "2024-01-15", surface: "results_card" }),
    );
    expect(mockTrackEvent).not.toHaveBeenCalledWith(
      "guess_daily_prompt",
      expect.objectContaining({ prompt_topic: "notify_channel", prompt_answer: "app_notification" }),
    );
  });

  it("hides the come-back ask on the tap day and two days after, then shows it as unanswered on day 3 and restarts on a second No thanks (790: B)", async () => {
    const fetchMock = jest.fn(async (input: RequestInfo | URL, _init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/guess/day/") && url.includes("/board")) {
        return mockJsonResponse(200, {
          day: "2024-01-15",
          entry_count: 1,
          players: [],
          score_curve: [],
        });
      }
      return mockJsonResponse(200, { ok: true });
    });
    global.fetch = fetchMock as typeof fetch;

    const mountResultsForDay = async (dayId: string, code: string) => {
      if (root) {
        await act(async () => {
          root?.unmount();
        });
        root = null;
      }
      const dayPack: GamePack = { ...GUESS_PACK, id: dayId, code };
      const player = emptyEntry(dayPack, "Maya", "here");
      player.guesses = dayPack.cards.map((c) => fullGuess(c));
      saveGame({
        packId: dayPack.id,
        phase: "results",
        index: dayPack.cards.length - 1,
        turn: 0,
        here: [player],
        link: [],
      });
      await act(async () => {
        root = createRoot(host);
        root.render(
          <ChanceGame pack={dayPack} initialGroupCode={null} isLegacyPack={false} isToday={true} />,
        );
      });
      await flushUi();
    };

    const recordedTellNoneCalls = () =>
      mockRecordFunnelStep.mock.calls.filter(([door, step]) => door === "G" && step === "tell_none");

    // Day 0 (2024-01-15): tap "No thanks" -> hides immediately and counts tell_none
    await mountResultsForDay("2024-01-15", "s3c0");
    const firstDontBtn = host.querySelector('[data-testid="come-back-no-thanks-button"]') as HTMLButtonElement;
    expect(firstDontBtn).not.toBeNull();
    await act(async () => {
      firstDontBtn.click();
    });
    await flushUi();

    expect(host.querySelector('[data-testid="come-back-ask-card"]')).toBeNull();
    expect(recordedTellNoneCalls()).toHaveLength(1);
    expect(mockTrackEvent).toHaveBeenCalledWith(
      "guess_daily_prompt",
      expect.objectContaining({ guess_day: "2024-01-15", prompt_topic: "notify_channel", prompt_answer: "dont" }),
    );

    // Same day reload (2024-01-15) and two days later (2024-01-17): still hidden
    await mountResultsForDay("2024-01-15", "s3c0r");
    expect(host.querySelector('[data-testid="come-back-ask-card"]')).toBeNull();

    await mountResultsForDay("2024-01-17", "s3c2");
    expect(host.querySelector('[data-testid="come-back-ask-card"]')).toBeNull();

    // Three days later (2024-01-18): shown again as if unanswered
    await mountResultsForDay("2024-01-18", "s3c3");
    const resurfacedCard = host.querySelector('[data-testid="come-back-ask-card"]');
    expect(resurfacedCard).not.toBeNull();
    expect(resurfacedCard?.getAttribute("data-done")).toBe("no");
    expect(host.querySelector('[data-testid="come-back-ask-note"]')).toBeNull();
    const secondDontBtn = host.querySelector('[data-testid="come-back-no-thanks-button"]') as HTMLButtonElement;
    expect(secondDontBtn).not.toBeNull();

    // Tapping "No thanks" a second time counts tell_none again and starts another 3-day wait
    await act(async () => {
      secondDontBtn.click();
    });
    await flushUi();

    expect(host.querySelector('[data-testid="come-back-ask-card"]')).toBeNull();
    expect(recordedTellNoneCalls()).toHaveLength(2);
    expect(mockTrackEvent).toHaveBeenCalledWith(
      "guess_daily_prompt",
      expect.objectContaining({ guess_day: "2024-01-18", prompt_topic: "notify_channel", prompt_answer: "dont" }),
    );

    // Two days after second tap (2024-01-20): hidden; three days after (2024-01-21): shown again
    await mountResultsForDay("2024-01-20", "s3c5");
    expect(host.querySelector('[data-testid="come-back-ask-card"]')).toBeNull();

    await mountResultsForDay("2024-01-21", "s3c6");
    expect(host.querySelector('[data-testid="come-back-ask-card"]')).not.toBeNull();
    expect(host.querySelector('[data-testid="come-back-get-app-button"]')).not.toBeNull();
  });
});
