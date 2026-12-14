/** @jest-environment jsdom */
import React, { StrictMode, act } from "react";
import { createRoot } from "react-dom/client";

const mockTrackEvent = jest.fn();
const recordedSteps: string[] = [];

jest.mock("@/lib/analytics/core", () => ({
  trackEvent: (...args: unknown[]) => mockTrackEvent(...args),
}));

jest.mock("@/lib/funnelCount", () => ({
  __esModule: true,
  recordFunnelStep: (door: string, step: string) => {
    recordedSteps.push(`${door}:${step}`);
  },
  checkAndRecordFunnelReturn: () => undefined,
  recordGuessFirstDayFact: () => false,
  flushFunnelCounts: async () => undefined,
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
import { emptyEntry, fullGuess } from "@/lib/guess/engine";
import {
  DAILY_CHECK_INS,
  dailyCheckInForBrowser,
  dailyCheckInForPack,
  dailyQuestionForPack,
  loadDailyCheckInState,
  markNotifyChannelCheckInAnswered,
} from "@/lib/guess/dailyCheckIn";
import { GUESS_PACK } from "@/lib/guess/pack";
import { saveGame } from "@/lib/guess/storage";
import { KNOWN_EVENT_NAMES, sanitizeEvent } from "@/lib/analytics/sanitize";
import type { GamePack, PlayerEntry } from "@/lib/guess/types";

(
  globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }
).IS_REACT_ACT_ENVIRONMENT = true;

function makeFinishedPlayers(pack: GamePack): PlayerEntry[] {
  return [
    {
      ...emptyEntry(pack, "Alex", "here"),
      guesses: pack.cards.map((c) => fullGuess(c)),
      times: [12, 14, 18],
    },
  ];
}

function mockJsonResponse(status: number, body: unknown): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
  } as unknown as Response;
}

async function flushUi(): Promise<void> {
  for (let i = 0; i < 16; i += 1) {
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

describe("Daily Guess post-result check-in rotation (471: A, #12619 Item 2)", () => {
  it("asks how to notify under a new topic without offering an email form", async () => {
    const notify = DAILY_CHECK_INS.find((item) => item.topic === "notify_channel");
    expect(notify?.prompt).toBe("How should we tell you when tomorrow's game is ready?");
    expect(notify?.options.map((option) => option.value)).toEqual([
      "app_notification",
      "email",
      "dont",
    ]);
    expect(DAILY_CHECK_INS.some((item) => (item.topic as string) === "reminder")).toBe(false);
  });

  it("contains the exact three prompt wordings and option sets", () => {
    expect(DAILY_CHECK_INS).toEqual([
      {
        topic: "length",
        prompt: "How long did today's set feel?",
        options: [
          { value: "too_short", label: "Too short" },
          { value: "about_right", label: "About right" },
          { value: "too_long", label: "Too long" },
        ],
      },
      {
        topic: "difficulty",
        prompt: "How hard was today's set?",
        options: [
          { value: "too_easy", label: "Too easy" },
          { value: "about_right", label: "About right" },
          { value: "too_hard", label: "Too hard" },
        ],
      },
      {
        topic: "notify_channel",
        prompt: "How should we tell you when tomorrow's game is ready?",
        options: [
          { value: "app_notification", label: "App notification" },
          { value: "email", label: "Email" },
          { value: "dont", label: "Don't" },
        ],
      },
    ]);
  });

  it("picks a different prompt on consecutive calendar days including month rollover", () => {
    const days = ["2026-11-28", "2026-11-29", "2026-11-30", "2026-12-01"];
    const specs = days.map((d) => dailyCheckInForPack(d));

    for (let i = 1; i < specs.length; i += 1) {
      expect(specs[i].topic).not.toBe(specs[i - 1].topic);
    }
    expect(new Set(specs.slice(0, 3).map((s) => s.topic))).toEqual(
      new Set(["length", "difficulty", "notify_channel"]),
    );
    expect(specs[3].topic).toBe(specs[0].topic);
  });

  it("survives real analytics sanitizeEvent intact while stripping unknown PII", () => {
    expect(KNOWN_EVENT_NAMES.has("guess_daily_prompt")).toBe(true);
    const clean = sanitizeEvent("guess_daily_prompt", {
      guess_day: "2026-11-28",
      prompt_topic: "length",
      prompt_answer: "about_right",
      has_group: true,
      is_legacy_pack: false,
      nickname: "Alex",
      user_id: "should-strip",
      email: "user@example.com",
    });
    expect(clean).not.toBeNull();
    expect(clean!.name).toBe("guess_daily_prompt");
    expect(clean!.params).toEqual({
      guess_day: "2026-11-28",
      prompt_topic: "length",
      prompt_answer: "about_right",
      has_group: true,
      is_legacy_pack: false,
    });
  });
});

describe("ChanceGame post-result one-tap check-in UI (471: A)", () => {
  const origFetch = globalThis.fetch;
  const origScrollTo = window.scrollTo;
  let host: HTMLDivElement;
  let root: ReturnType<typeof createRoot> | null = null;

  beforeEach(() => {
    mockTrackEvent.mockReset();
    recordedSteps.length = 0;
    window.localStorage.clear();
    window.scrollTo = jest.fn();
    host = document.createElement("div");
    document.body.appendChild(host);
    root = createRoot(host);
  });

  afterEach(async () => {
    if (root) {
      await act(async () => {
        root?.unmount();
      });
      root = null;
    }
    host.remove();
    globalThis.fetch = origFetch;
    window.scrollTo = origScrollTo;
    window.localStorage.clear();
  });

  function setupResultsPack(dayId: string): { pack: GamePack; postUrls: string[] } {
    const pack: GamePack = { ...GUESS_PACK, id: dayId, code: "p099" };
    const players = makeFinishedPlayers(pack);
    const groupCode = "grp1234567";
    window.history.replaceState(null, "", `/guess?group=${groupCode}&day=${dayId}`);
    saveGame({
      packId: dayId,
      groupCode,
      joinedGroups: [groupCode],
      phase: "results",
      index: pack.cards.length - 1,
      turn: 0,
      here: players,
      link: [],
    });

    const postUrls: string[] = [];
    globalThis.fetch = jest.fn(async (url: RequestInfo | URL, init?: RequestInit) => {
      const method = (init?.method ?? "GET").toUpperCase();
      if (method !== "GET") {
        postUrls.push(String(url));
        return mockJsonResponse(201, { entries: [] });
      }
      if (String(url).includes("/api/guess/board")) {
        return mockJsonResponse(200, {
          day: dayId,
          edition_code: pack.code,
          page: 1,
          page_size: 25,
          total_players: 1,
          total_pages: 1,
          entries: [],
        });
      }
      return mockJsonResponse(200, {
        day: dayId,
        edition_code: pack.code,
        group_code: groupCode,
        entries: [
          {
            entry_id: 1,
            nickname: "Alex",
            answers: players[0].guesses.map((g) => (typeof g === "number" ? g : 0)),
            step_times: players[0].times.map((t) => Math.round(t)),
            points: 200,
            step_points: [60, 70, 70],
            total_time_seconds: 44,
          },
        ],
      });
    }) as typeof fetch;

    return { pack, postUrls };
  }

  async function mountGame(pack: GamePack, groupCode = "grp1234567", isToday = true): Promise<void> {
    if (root) {
      await act(async () => {
        root?.unmount();
      });
      root = null;
    }
    root = createRoot(host);
    await act(async () => {
      root?.render(
        <StrictMode>
          <ChanceGame pack={pack} initialGroupCode={groupCode} isToday={isToday} />
        </StrictMode>,
      );
    });
    await flushUi();
  }

  function optionButtons(): HTMLButtonElement[] {
    return Array.from(
      host.querySelectorAll('[data-testid="daily-check-in"] button[aria-pressed]'),
    ) as HTMLButtonElement[];
  }

  it("keeps result & fun-vote unblocked, persists one-tap answer across reload, and blocks any second count", async () => {
    const dayId = "2026-11-28";
    markNotifyChannelCheckInAnswered();
    const expected = dailyCheckInForPack(dayId);
    const { pack, postUrls } = setupResultsPack(dayId);

    await mountGame(pack);

    expect(host.querySelector('[data-testid="results"]')).not.toBeNull();
    expect(host.querySelector('[data-testid="fun-vote"]')?.textContent).toContain(
      "Which step was the most fun?",
    );
    const panel = host.querySelector('[data-testid="daily-check-in"]');
    expect(panel?.textContent).toContain(expected.prompt);

    const opt0 = expected.options[0];
    const opt1 = expected.options[1];
    const btn0 = host.querySelector(
      `[data-testid="daily-check-in-${opt0.value}"]`,
    ) as HTMLButtonElement;
    const btn1 = host.querySelector(
      `[data-testid="daily-check-in-${opt1.value}"]`,
    ) as HTMLButtonElement;
    expect(btn0).not.toBeNull();
    expect(btn1).not.toBeNull();

    await act(async () => {
      btn0.click();
    });
    await flushUi();

    expect(btn0.getAttribute("aria-pressed")).toBe("true");
    expect(host.querySelector('[data-testid="daily-check-in-skip"]')).toBeNull();
    expect(optionButtons().every((b) => b.disabled)).toBe(true);
    expect(host.querySelector('[data-testid="daily-check-in-note"]')?.textContent).toContain(
      "Thanks — noted for today.",
    );

    // Second tap — both disabled and even with disabled stripped — must not count again
    await act(async () => {
      btn0.click();
      btn1.click();
    });
    await flushUi();
    await act(async () => {
      btn1.removeAttribute("disabled");
      btn1.click();
    });
    await flushUi();

    expect(trackedEventsOf("guess_daily_prompt")).toHaveLength(1);

    // Remount fresh page against same browser storage -> answer persists, buttons disabled, no second count
    await mountGame(pack);

    const btn0After = host.querySelector(
      `[data-testid="daily-check-in-${opt0.value}"]`,
    ) as HTMLButtonElement;
    const btn1After = host.querySelector(
      `[data-testid="daily-check-in-${opt1.value}"]`,
    ) as HTMLButtonElement;
    expect(btn0After.getAttribute("aria-pressed")).toBe("true");
    expect(btn1After.getAttribute("aria-pressed")).toBe("false");
    expect(optionButtons().every((b) => b.disabled)).toBe(true);
    expect(host.querySelector('[data-testid="daily-check-in-skip"]')).toBeNull();
    expect(host.querySelector('[data-testid="daily-check-in-note"]')?.textContent).toContain(
      "Thanks — noted for today.",
    );

    await act(async () => {
      btn0After.click();
      btn1After.removeAttribute("disabled");
      btn1After.click();
    });
    await flushUi();

    const promptEvents = trackedEventsOf("guess_daily_prompt");
    expect(promptEvents).toHaveLength(1);
    expect(promptEvents[0]).toEqual({
      guess_day: dayId,
      prompt_topic: expected.topic,
      prompt_answer: opt0.value,
      has_group: true,
      is_legacy_pack: false,
    });
    expect(postUrls).toEqual([]);
  });

  it("renders a different prompt on another day and keeps skip dismissed across reload without blocking results", async () => {
    const dayId = "2026-11-29";
    markNotifyChannelCheckInAnswered();
    const otherDaySpec = dailyQuestionForPack("2026-11-28");
    const todaySpec = dailyQuestionForPack(dayId);
    expect(todaySpec.topic).not.toBe(otherDaySpec.topic);

    const { pack, postUrls } = setupResultsPack(dayId);

    await mountGame(pack);

    expect(host.querySelector('[data-testid="daily-check-in"]')?.textContent).toContain(
      todaySpec.prompt,
    );

    const skipBtn = host.querySelector('[data-testid="daily-check-in-skip"]') as HTMLButtonElement;
    expect(skipBtn).not.toBeNull();
    await act(async () => {
      skipBtn.click();
    });
    await flushUi();

    expect(host.querySelector('[data-testid="daily-check-in"]')).toBeNull();
    expect(host.querySelector('[data-testid="results"]')).not.toBeNull();
    expect(host.querySelector('[data-testid="fun-vote"]')?.textContent).toContain(
      "Which step was the most fun?",
    );

    // Remount fresh page against same browser storage -> skip remains remembered
    await mountGame(pack);

    expect(host.querySelector('[data-testid="daily-check-in"]')).toBeNull();
    expect(host.querySelector('[data-testid="results"]')).not.toBeNull();
    expect(host.querySelector('[data-testid="fun-vote"]')?.textContent).toContain(
      "Which step was the most fun?",
    );
    expect(trackedEventsOf("guess_daily_prompt")).toHaveLength(0);
    expect(postUrls).toEqual([]);
  });

  it("ignores stored check-in payloads for a different prompt topic or an unknown choice", async () => {
    const dayId = "2026-11-28";
    markNotifyChannelCheckInAnswered();
    const todaySpec = dailyQuestionForPack(dayId);
    const otherTopic = todaySpec.topic === "length" ? "difficulty" : "length";
    expect(todaySpec.options.some((o) => o.value === "about_right")).toBe(true);

    const { pack } = setupResultsPack(dayId);

    // Case 1: stored answer matches a valid option value ("about_right") but belongs to another topic
    window.localStorage.setItem(
      `bainluck_guess_checkin_v1:${dayId}`,
      JSON.stringify({ topic: otherTopic, status: "answered", answer: "about_right" }),
    );
    expect(loadDailyCheckInState(dayId, todaySpec)).toEqual({ status: "open" });

    await mountGame(pack);
    expect(host.querySelector('[data-testid="daily-check-in"]')?.textContent).toContain(
      todaySpec.prompt,
    );
    expect(optionButtons().every((b) => b.getAttribute("aria-pressed") === "false" && !b.disabled)).toBe(true);
    expect(host.querySelector('[data-testid="daily-check-in-skip"]')).not.toBeNull();
    expect(host.querySelector('[data-testid="daily-check-in-note"]')?.textContent).toContain(
      "One quick tap, optional.",
    );

    // Case 2: stored answer has today's topic but an unknown answer value not in today's options
    window.localStorage.setItem(
      `bainluck_guess_checkin_v1:${dayId}`,
      JSON.stringify({ topic: todaySpec.topic, status: "answered", answer: "not_a_real_choice" }),
    );
    expect(loadDailyCheckInState(dayId, todaySpec)).toEqual({ status: "open" });

    await mountGame(pack);
    expect(optionButtons().every((b) => b.getAttribute("aria-pressed") === "false" && !b.disabled)).toBe(true);
    expect(host.querySelector('[data-testid="daily-check-in-skip"]')).not.toBeNull();
    expect(host.querySelector('[data-testid="daily-check-in-note"]')?.textContent).toContain(
      "One quick tap, optional.",
    );
  });

  it("uses 'this game' and drops 'for today' on an earlier day's length and difficulty check-ins (#14822 finding 7)", async () => {
    markNotifyChannelCheckInAnswered();
    const candidates = ["2026-11-28", "2026-11-29", "2026-11-30"];
    const lengthDay = candidates.find((d) => dailyQuestionForPack(d).topic === "length")!;
    const difficultyDay = candidates.find((d) => dailyQuestionForPack(d).topic === "difficulty")!;

    const { pack: lenPack } = setupResultsPack(lengthDay);
    await mountGame(lenPack, "grp1234567", false);
    const lenText = host.querySelector('[data-testid="daily-check-in"]')?.textContent ?? "";
    expect(lenText).toContain("How long did this game feel?");
    expect(lenText).not.toMatch(/today's/i);
    await act(async () => {
      optionButtons()[0].click();
    });
    await flushUi();
    expect(host.querySelector('[data-testid="daily-check-in-note"]')?.textContent).toBe("Thanks — noted.");

    const { pack: diffPack } = setupResultsPack(difficultyDay);
    await mountGame(diffPack, "grp1234567", false);
    const diffText = host.querySelector('[data-testid="daily-check-in"]')?.textContent ?? "";
    expect(diffText).toContain("How hard was this game?");
    expect(diffText).not.toMatch(/today's/i);
  });

  it("folds notify_channel into Tomorrow's game, on your phone while keeping email non-collecting across reload (#15585 + #15642 Slice 3)", async () => {
    const lengthDay = ["2026-11-28", "2026-11-29", "2026-11-30"].find(
      (d) => dailyQuestionForPack(d).topic === "length",
    )!;
    const nextDay = ["2026-11-28", "2026-11-29", "2026-11-30"].find(
      (d) => d !== lengthDay && dailyQuestionForPack(d).topic === "difficulty",
    )!;

    const { pack, postUrls } = setupResultsPack(lengthDay);
    await mountGame(pack);
    const comeBack = host.querySelector('[data-testid="come-back-ask-card"]');
    expect(comeBack?.textContent).toContain("Tomorrow's game, on your phone.");
    expect(comeBack?.textContent).toContain("A reminder at 9:00 AM when the cards are ready");
    expect(comeBack?.textContent).toContain("A 1 on the icon until the day is played");
    expect(comeBack?.textContent).toContain("The crown icon for winning a group");
    expect(host.querySelector('[data-testid="daily-check-in"]')?.textContent).toContain(
      dailyQuestionForPack(lengthDay).prompt,
    );

    const appBtn = host.querySelector('[data-testid="come-back-get-app-button"]') as HTMLAnchorElement;
    expect(appBtn).not.toBeNull();
    expect(appBtn.textContent).toBe("Get the app");
    expect(appBtn.getAttribute("href")).toContain("ct=web-game-get-the-app");

    const emailBtn = host.querySelector('[data-testid="come-back-email-button"]') as HTMLButtonElement;
    expect(emailBtn.textContent).toBe("Email me instead");
    const dontBtn = host.querySelector('[data-testid="come-back-no-thanks-button"]') as HTMLButtonElement;
    expect(dontBtn.textContent).toBe("No thanks");

    await act(async () => {
      emailBtn.click();
    });
    await flushUi();

    expect(host.querySelector('[data-testid="come-back-ask-note"]')?.textContent).toBe("Email is not ready yet.");
    expect(host.querySelectorAll('input[type="email"]')).toHaveLength(0);
    expect(trackedEventsOf("guess_daily_prompt")).toEqual([
      {
        guess_day: lengthDay,
        prompt_topic: "notify_channel",
        prompt_answer: "email",
        has_group: true,
        is_legacy_pack: false,
      },
    ]);
    expect(recordedSteps).toContain("G:tell_email");
    expect(postUrls).toEqual([]);

    // Reloading keeps "Email is not ready yet." while bottom daily question stays independent.
    await mountGame(pack);
    expect(host.querySelector('[data-testid="come-back-ask-card"]')?.textContent).toContain(
      "Tomorrow's game, on your phone.",
    );
    expect(host.querySelector('[data-testid="come-back-ask-note"]')?.textContent).toBe("Email is not ready yet.");

    const { pack: nextPack } = setupResultsPack(nextDay);
    await mountGame(nextPack);
    expect(host.querySelector('[data-testid="daily-check-in"]')?.textContent).toContain(
      dailyQuestionForPack(nextDay).prompt,
    );
  });

  it("counts Get the app and No thanks under notify_channel, and No thanks closes across reload (#15585 + #15642 Slice 3)", async () => {
    const dayA = "2026-11-28";
    const { pack: packA, postUrls: postUrlsA } = setupResultsPack(dayA);
    await mountGame(packA);

    const appLink = host.querySelector('[data-testid="come-back-get-app-button"]') as HTMLAnchorElement;
    expect(appLink.getAttribute("href")).toContain("ct=web-game-get-the-app");
    appLink.addEventListener("click", (e) => e.preventDefault());
    await act(async () => {
      appLink.click();
    });
    await flushUi();
    expect(trackedEventsOf("guess_daily_prompt")).toEqual([
      {
        guess_day: dayA,
        prompt_topic: "notify_channel",
        prompt_answer: "app_notification",
        has_group: true,
        is_legacy_pack: false,
      },
    ]);
    expect(recordedSteps).toContain("G:tell_app");
    expect(recordedSteps).toContain("G:get_app_tap");
    expect(postUrlsA).toEqual([]);

    // Fresh browser answering No thanks closes the card cleanly while still counting once.
    window.localStorage.clear();
    mockTrackEvent.mockReset();
    recordedSteps.length = 0;
    const dayB = "2026-11-29";
    const { pack: packB } = setupResultsPack(dayB);
    await mountGame(packB);

    const dontBtn = host.querySelector('[data-testid="come-back-no-thanks-button"]') as HTMLButtonElement;
    await act(async () => {
      dontBtn.click();
    });
    await flushUi();

    expect(host.querySelector('[data-testid="come-back-ask-card"]')).toBeNull();
    expect(recordedSteps).toContain("G:tell_none");
    expect(trackedEventsOf("guess_daily_prompt")).toEqual([
      {
        guess_day: dayB,
        prompt_topic: "notify_channel",
        prompt_answer: "dont",
        has_group: true,
        is_legacy_pack: false,
      },
    ]);
    const storedDont = JSON.parse(
      window.localStorage.getItem("bainluck_guess_notify_channel_state_v1") ?? "{}",
    ) as { status?: string; answer?: string; day?: string };
    expect(storedDont).toMatchObject({ status: "answered", answer: "dont", day: dayB });

    // Reloading keeps it closed and does not double-count.
    await mountGame(packB);
    expect(host.querySelector('[data-testid="come-back-ask-card"]')).toBeNull();
    expect(trackedEventsOf("guess_daily_prompt")).toHaveLength(1);
  });
});
