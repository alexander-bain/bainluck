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
import { emptyEntry, fullGuess } from "@/lib/guess/engine";
import { GUESS_PACK } from "@/lib/guess/pack";
import { saveBetCheckAnswer, saveGame } from "@/lib/guess/storage";
import * as returnForecastLib from "@/lib/guess/returnForecast";
import {
  TOO_FEW_PLAYERS_LINE,
  evaluateReturnForecast,
  markLocalReturnGradeShown,
  resolveLocalReturnStage,
  type ObservedReturnBasis,
} from "@/lib/guess/returnForecast";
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

function buildObservedBases(
  overrides: Partial<Record<string, { n: number; returned: number; pct?: number | null; sentence?: string | null }>> = {},
): Record<string, ObservedReturnBasis> {
  const keys: Array<[string, string]> = [
    ["plain", "on their first day"],
    ["easy_finished", "who finished Easy on their first day"],
    ["all_finished", "who finished all fifteen on their first day"],
    ["self_yes", "who said yes to coming back on their first day"],
    ["self_maybe", "who said maybe to coming back on their first day"],
    ["self_no", "who said no to coming back on their first day"],
    ["ask_reminder", "who turned on a reminder on their first day"],
    ["ask_challenge", "who sent a challenge on their first day"],
    ["ask_follow", "who followed something on their first day"],
    ["ask_account", "who made an account on their first day"],
  ];
  const out: Record<string, ObservedReturnBasis> = {};
  for (const [key, phrase] of keys) {
    const ov = overrides[key];
    const n = ov?.n ?? 0;
    const returned = ov?.returned ?? 0;
    const pct = ov?.pct !== undefined ? ov.pct : n >= 100 ? Math.round((returned * 100) / n) : null;
    const sentence =
      ov?.sentence !== undefined
        ? ov.sentence
        : n >= 100
          ? `Of ${n} players ${phrase}, ${returned} came back the next day.`
          : null;
    out[key] = { key, n, returned, pct, margin_pct: null, sentence };
  }
  return out;
}

function installFetchMock(
  stage: "first_session" | "first_return" | "done" = "first_session",
  mode: "observed_200" | "under_100" = "observed_200",
) {
  const observed_bases =
    mode === "observed_200"
      ? buildObservedBases({
          plain: { n: 200, returned: 75, pct: 38 },
          easy_finished: { n: 150, returned: 63, pct: 42 },
          all_finished: { n: 100, returned: 60, pct: 60 },
          self_yes: { n: 100, returned: 66, pct: 66 },
        })
      : buildObservedBases({
          all_finished: { n: 99, returned: 60, pct: null, sentence: null },
        });
  const basePct = mode === "observed_200" ? 38 : null;
  const basisLine =
    mode === "observed_200"
      ? "Of 200 players on their first day, 75 came back the next day."
      : TOO_FEW_PLAYERS_LINE;

  globalThis.fetch = jest.fn(async (input: RequestInfo | URL) => {
    const url = typeof input === "string" ? input : input.toString();
    if (url.includes("/api/guess/return-forecast")) {
      return mockJsonResponse(200, {
        mode: stage === "first_session" ? "session" : "account",
        stage,
        day: DAILY_PACK.id,
        base_pct: basePct,
        basis: basisLine,
        rules: {
          base_pct: 24,
          base_basis: "Based on what you played today.",
          deltas: {
            easy_finished: { delta: 6, reason: "Finished the Easy cards." },
            all_finished: { delta: 12, reason: "Finished all 15 cards." },
            self_yes: { delta: 18, reason: "You said yes to tomorrow." },
            self_maybe: { delta: 4, reason: "You said maybe to tomorrow." },
            self_no: { delta: -10, reason: "You said not tomorrow." },
            ask_challenge: { delta: 6, reason: "Sent a challenge to a friend." },
            ask_follow: { delta: 6, reason: "Followed a team or market." },
            ask_reminder: { delta: 8, reason: "Turned on the daily reminder." },
            ask_account: { delta: 8, reason: "Saved your game to an account." },
          },
          observed_bases,
        },
        yesterday:
          stage === "first_return"
            ? {
                day: "2026-12-03",
                predicted_pct: 38,
                returned: true,
                line: "We said 38%. You came back.",
              }
            : null,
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
    return mockJsonResponse(200, {});
  }) as unknown as typeof fetch;
}

describe("#14564 Call 134 — first-session return forecast and once-only first-return grade", () => {
  let host: HTMLDivElement;
  let root: Root | null = null;

  beforeEach(() => {
    jest.useFakeTimers({ now: new Date("2026-12-04T20:00:00Z") });
    localStorage.clear();
    saveBetCheckAnswer("no");
    window.scrollTo = jest.fn();
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: { writeText: jest.fn(async () => undefined) },
    });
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
    jest.useRealTimers();
  });

  it("leaves today's return forecast untouched when yesterday's result is opened", async () => {
    installFetchMock("first_return");
    const yesterday = { ...DAILY_PACK, id: "2026-12-03" };
    const savedForecast = JSON.stringify({ firstDay: yesterday.id, pct: 38, gradedDay: null });
    localStorage.setItem("guess-return-forecast-v1", savedForecast);
    saveGame({
      packId: yesterday.id,
      phase: "results",
      index: yesterday.cards.length - 1,
      turn: 0,
      here: [emptyEntry(yesterday, "You", "here")],
      link: [],
    });
    await act(async () => {
      root?.render(<ChanceGame pack={yesterday} isToday={false} />);
    });
    await flushUi();
    expect(host.querySelector('[data-testid="results"]')).not.toBeNull();
    expect((globalThis.fetch as jest.Mock).mock.calls.some(([url]) => String(url).includes("/return-forecast"))).toBe(
      false,
    );
    expect(localStorage.getItem("guess-return-forecast-v1")).toBe(savedForecast);
    expect(host.querySelector('[data-testid="return-settlement"], [data-testid="return-forecast-card"]')).toBeNull();
  });

  it("shows the signed-in player's return grade after another browser player has already been graded", async () => {
    localStorage.setItem(
      "guess-return-forecast-v1",
      JSON.stringify({
        firstDay: "2026-11-01",
        pct: 50,
        gradedDay: "2026-11-02",
      }),
    );
    installFetchMock("first_return");
    await act(async () => {
      root?.render(<ChanceGame pack={DAILY_PACK} />);
    });
    await flushUi();
    expect(host.querySelector('[data-testid="return-settlement"]')?.textContent).toContain(
      "We said 38%. You came back.",
    );
  });

  it("does not send grade_shown while the tab is hidden and sends it once when visible for account first_return", async () => {
    const originalVisibility = Object.getOwnPropertyDescriptor(document, "visibilityState");
    let visibility: DocumentVisibilityState = "hidden";
    Object.defineProperty(document, "visibilityState", {
      configurable: true,
      get: () => visibility,
    });
    const activitySpy = jest
      .spyOn(returnForecastLib, "recordReturnForecastPlayActivity")
      .mockResolvedValue(undefined);
    try {
      installFetchMock("first_return");
      await act(async () => {
        root?.render(<ChanceGame pack={DAILY_PACK} />);
      });
      await flushUi();
      expect(host.querySelector('[data-testid="return-settlement"]')?.textContent).toContain(
        "We said 38%. You came back.",
      );
      const gradeShownCalls = () =>
        activitySpy.mock.calls.filter(([day, stage]) => day === DAILY_PACK.id && stage === "grade_shown");
      expect(gradeShownCalls()).toHaveLength(0);

      visibility = "visible";
      await act(async () => {
        document.dispatchEvent(new Event("visibilitychange"));
      });
      await flushUi();
      expect(gradeShownCalls()).toHaveLength(1);

      await act(async () => {
        document.dispatchEvent(new Event("visibilitychange"));
      });
      await flushUi();
      expect(gradeShownCalls()).toHaveLength(1);
    } finally {
      activitySpy.mockRestore();
      if (originalVisibility) {
        Object.defineProperty(document, "visibilityState", originalVisibility);
      } else {
        delete (document as unknown as Record<string, unknown>).visibilityState;
      }
    }
  });

  it("repeats the percentage shown on day one at both ends of the scale", () => {
    for (const pct of [0, 100]) {
      localStorage.clear();
      resolveLocalReturnStage("2026-12-03", pct);
      expect(resolveLocalReturnStage("2026-12-04", null).line).toBe(`We said ${pct}%. You came back.`);
    }
  });

  it("keeps the return line until a player reaches a screen that shows it", async () => {
    installFetchMock("first_session");
    resolveLocalReturnStage("2026-12-03", 38);
    await act(async () => {
      root?.render(<ChanceGame pack={DAILY_PACK} autoStartFromDoor />);
    });
    await flushUi();
    expect(host.querySelector('[data-testid="card"]')).not.toBeNull();
    expect(host.querySelector('[data-testid="return-settlement"]')).toBeNull();

    await act(async () => {
      root?.unmount();
    });
    root = createRoot(host);
    await act(async () => {
      root?.render(<ChanceGame pack={DAILY_PACK} />);
    });
    await flushUi();
    expect(host.querySelector('[data-testid="return-settlement"]')?.textContent).toBe("We said 38%. You came back.");
    expect(resolveLocalReturnStage(DAILY_PACK.id, null).stage).toBe("done");
  });

  it("names the saved edition on its share button and score comparison", async () => {
    jest.setSystemTime(new Date("2026-12-05T20:00:00Z"));
    installFetchMock();
    const other = globalThis.fetch;
    globalThis.fetch = jest.fn(async (input, init) => {
      if (!String(input).includes("/api/guess/board")) return other(input, init);
      return mockJsonResponse(200, {
        day: DAILY_PACK.id,
        edition_code: DAILY_PACK.code,
        steps: [],
        total_count: 0,
        page: 1,
        page_size: 20,
        total_pages: 1,
        entries: [],
        me: null,
        score_curve: { source: "random_games", random_counts: { "0": 10 }, player_counts: {} },
      });
    });
    await act(async () => {
      root?.render(<ChanceGame pack={DAILY_PACK} isToday={false} />);
    });
    await flushUi();
    expect(host.querySelector('[data-testid="home-send-game"] summary')?.textContent).toBe("Send Dec 4's game");

    await act(async () => {
      root?.unmount();
    });
    root = createRoot(host);
    const you = { ...emptyEntry(DAILY_PACK, "You", "here"), guesses: DAILY_PACK.cards.map(fullGuess) };
    saveGame({
      packId: DAILY_PACK.id,
      phase: "results",
      index: you.guesses.length - 1,
      turn: 0,
      here: [you],
      link: [],
    });
    await act(async () => {
      root?.render(<ChanceGame pack={DAILY_PACK} isToday={false} />);
    });
    await flushUi();
    const headline = host.querySelector('[data-testid="score-curve-headline"]')?.textContent;
    expect(headline).toContain("Dec 4's game");
    expect(headline).not.toContain("today");
  });

  it("uses only observed 28-day Door G rates (>=100), prints no percentage below 100, and grades once", () => {
    const emptyCfg = {
      mode: "session" as const,
      stage: "first_session" as const,
      day: "2026-12-04",
      base_pct: null,
      basis: TOO_FEW_PLAYERS_LINE,
      rules: {
        base_pct: 24,
        base_basis: "Based on what you played today.",
        deltas: {
          easy_finished: { delta: 6, reason: "Finished the Easy cards." },
          all_finished: { delta: 12, reason: "Finished all 15 cards." },
        },
        observed_bases: buildObservedBases({
          all_finished: { n: 99, returned: 60, pct: null, sentence: null },
        }),
      },
      yesterday: null,
    };
    const under = evaluateReturnForecast(emptyCfg, { easy_finished: true, all_finished: true });
    expect(under.pct).toBeNull();
    expect(under.basis).toBe(TOO_FEW_PLAYERS_LINE);

    const cfg = {
      ...emptyCfg,
      base_pct: 38,
      basis: "Of 200 players on their first day, 75 came back the next day.",
      rules: {
        ...emptyCfg.rules,
        observed_bases: buildObservedBases({
          plain: { n: 200, returned: 75, pct: 38 },
          easy_finished: { n: 120, returned: 54, pct: 45 },
          all_finished: { n: 100, returned: 60, pct: 60 },
        }),
      },
    };

    const s0 = evaluateReturnForecast(cfg, {});
    const s1 = evaluateReturnForecast(cfg, { easy_finished: true });
    const s2 = evaluateReturnForecast(cfg, { easy_finished: true, all_finished: true });
    expect(s0.pct).toBe(38);
    expect(s0.basis).toBe("Of 200 players on their first day, 75 came back the next day.");
    expect(s1.pct).toBe(45);
    expect(s1.basis).toBe("Of 120 players who finished Easy on their first day, 54 came back the next day.");
    expect(s2.pct).toBe(60);
    expect(s2.basis).toBe("Of 100 players who finished all fifteen on their first day, 60 came back the next day.");

    // When a basis has null pct (<100), returning on day 2 emits no fake "We said 0%" grade.
    localStorage.clear();
    expect(resolveLocalReturnStage("2026-12-03", null)).toEqual({ stage: "first_session", line: null });
    expect(resolveLocalReturnStage("2026-12-04", null)).toEqual({ stage: "done", line: null });

    // First session saves forecast, first return grades once, second return is permanently done.
    localStorage.clear();
    expect(resolveLocalReturnStage("2026-12-03", 38)).toEqual({ stage: "first_session", line: null });
    expect(resolveLocalReturnStage("2026-12-04", 24)).toEqual({
      stage: "first_return",
      line: "We said 38%. You came back.",
    });
    markLocalReturnGradeShown("2026-12-04");
    expect(resolveLocalReturnStage("2026-12-05", 24)).toEqual({ stage: "done", line: null });

    // Skipped day prints "You sat that one out." then stops appearing.
    localStorage.clear();
    expect(resolveLocalReturnStage("2026-12-01", 38)).toEqual({ stage: "first_session", line: null });
    expect(resolveLocalReturnStage("2026-12-04", 24)).toEqual({
      stage: "first_return",
      line: "We said 38%. You sat that one out.",
    });
    markLocalReturnGradeShown("2026-12-04");
    expect(resolveLocalReturnStage("2026-12-04", 24)).toEqual({ stage: "done", line: null });
    // Browser that already holds an earlier day's game starts as "done" immediately.
    localStorage.clear();
    localStorage.setItem("bainluck_guess_v1:2026-12-01", JSON.stringify({ packId: "2026-12-01", here: [] }));
    expect(resolveLocalReturnStage("2026-12-04", 24)).toEqual({ stage: "done", line: null });
  });

  it("shows forecast during first session only, hides card on first return while showing one-line grade, and hides both afterward", async () => {
    const alex = {
      ...emptyEntry(DAILY_PACK, "Alex", "here"),
      guesses: DAILY_PACK.cards.map((c) => fullGuess(c)),
      times: [10, 12, 14],
    };
    saveGame({
      packId: DAILY_PACK.id,
      phase: "results",
      index: DAILY_PACK.cards.length - 1,
      turn: 0,
      here: [alex],
      link: [],
    });

    // 1. First session (200 observed players, 100 finished all 15 w/ 60 returning): shows 60% and observed sentence
    installFetchMock("first_session", "observed_200");
    await act(async () => {
      root?.render(<ChanceGame pack={DAILY_PACK} />);
    });
    await flushUi(5);
    expect(host.querySelector('[data-testid="return-forecast-card"]')).not.toBeNull();
    expect(host.querySelector('[data-testid="return-forecast-pct"]')?.textContent).toBe("60%");
    const basisEl = host.querySelector('[data-testid="return-forecast-basis"]') as HTMLElement;
    expect(basisEl.textContent).toBe(
      "Of 100 players who finished all fifteen on their first day, 60 came back the next day.",
    );
    expect(basisEl.className).toContain("text-text-primary");
    expect(basisEl.className).not.toContain("text-text-secondary");
    expect(host.querySelector('[data-testid="return-settlement"]')).toBeNull();

    // Tapping "Yes" switches to the observed self_yes rate (66%) and sends closed-6-field back_yes count
    const yesBtn = host.querySelector('[data-testid="return-self-yes"]') as HTMLButtonElement;
    expect(yesBtn).not.toBeNull();
    await act(async () => {
      yesBtn.click();
    });
    await flushUi(3);
    expect(yesBtn.getAttribute("aria-pressed")).toBe("true");
    expect(host.querySelector('[data-testid="return-forecast-pct"]')?.textContent).toBe("66%");
    expect(host.querySelector('[data-testid="return-forecast-basis"]')?.textContent).toBe(
      "Of 100 players who said yes to coming back on their first day, 66 came back the next day.",
    );

    const fetchMock = globalThis.fetch as jest.Mock;
    const funnelCalls = fetchMock.mock.calls.filter(([u]) => String(u).includes("/api/funnel/count"));
    const backYesBodies = funnelCalls
      .flatMap(([, init]) => {
        const b = JSON.parse(String((init as RequestInit).body)) as { items?: Record<string, unknown>[] } & Record<string, unknown>;
        return Array.isArray(b.items) ? b.items : [b];
      })
      .filter((item) => item.step === "d1_back_yes");
    expect(backYesBodies).toEqual([
      {
        step: "d1_back_yes",
        door: "G",
        day_pt: DAILY_PACK.id,
        app_version: "web",
        campaign: "none",
        count: 1,
      },
    ]);

    await act(async () => {
      root?.unmount();
    });
    root = createRoot(host);

    // 2. First return (next day): shows one-line grade, NO forecast card
    localStorage.setItem(
      "guess-return-forecast-v1",
      JSON.stringify({ firstDay: "2026-12-03", pct: 38, gradedDay: null }),
    );
    await act(async () => {
      root?.render(<ChanceGame pack={DAILY_PACK} />);
    });
    await flushUi(5);
    expect(host.querySelector('[data-testid="return-forecast-card"]')).toBeNull();
    expect(host.querySelector('[data-testid="return-settlement"]')?.textContent).toBe(
      "We said 38%. You came back.",
    );

    await act(async () => {
      root?.unmount();
    });
    root = createRoot(host);

    // 3. Subsequent visit ("done"): neither forecast card nor settlement appears
    await act(async () => {
      root?.render(<ChanceGame pack={DAILY_PACK} />);
    });
    await flushUi(5);
    expect(host.querySelector('[data-testid="return-forecast-card"]')).toBeNull();
    expect(host.querySelector('[data-testid="return-settlement"]')).toBeNull();
  });

  it.each([
    {
      place: "in-play card",
      expectSelfPrompt: false,
      screenSelector: '[data-testid="card"]',
      makeState: () => ({
        packId: DAILY_PACK.id,
        phase: "play" as const,
        index: 0,
        turn: 0,
        here: [emptyEntry(DAILY_PACK, "Alex", "here")],
        link: [],
      }),
    },
    {
      place: "step-end summary",
      expectSelfPrompt: false,
      screenSelector: '[data-testid="step-end"]',
      makeState: () => {
        const alex = emptyEntry(DAILY_PACK, "Alex", "here");
        for (let i = 0; i < DAILY_PACK.perRound; i += 1) {
          alex.guesses[i] = fullGuess(DAILY_PACK.cards[i]);
          alex.times[i] = 10;
        }
        return {
          packId: DAILY_PACK.id,
          phase: "round" as const,
          index: DAILY_PACK.perRound - 1,
          turn: 0,
          here: [alex],
          link: [],
        };
      },
    },
    {
      place: "results",
      expectSelfPrompt: true,
      screenSelector: '[data-testid="share"]',
      makeState: () => ({
        packId: DAILY_PACK.id,
        phase: "results" as const,
        index: DAILY_PACK.cards.length - 1,
        turn: 0,
        here: [
          {
            ...emptyEntry(DAILY_PACK, "Alex", "here"),
            guesses: DAILY_PACK.cards.map((c) => fullGuess(c)),
            times: [10, 12, 14],
          },
        ],
        link: [],
      }),
    },
  ])(
    "draws no card, '%' or placeholder text in $place below 100 players (n = 99), and keeps 'Back tomorrow?' panel on results only (648: A)",
    async ({ makeState, screenSelector, expectSelfPrompt }) => {
      saveGame(makeState());
      installFetchMock("first_session", "under_100");
      await act(async () => {
        root?.render(<ChanceGame pack={DAILY_PACK} />);
      });
      await flushUi(5);
      const carryOnBtn = host.querySelector('[data-testid="carry-on"]') as HTMLButtonElement | null;
      if (carryOnBtn) {
        await act(async () => {
          carryOnBtn.click();
        });
        await flushUi(3);
      }
      expect(host.querySelector(screenSelector)).not.toBeNull();
      expect(host.querySelector('[data-testid="return-forecast-card"]')).toBeNull();
      expect(host.querySelector('[data-testid="return-forecast-pct"]')).toBeNull();
      expect(host.textContent ?? "").not.toContain("Chance you're back tomorrow");
      expect(host.textContent ?? "").not.toContain(TOO_FEW_PLAYERS_LINE);
      if (expectSelfPrompt) {
        const panel = host.querySelector('[data-testid="return-self-forecast"]') as HTMLElement | null;
        expect(panel).not.toBeNull();
        expect(panel?.className).toContain("rounded-3xl");
        expect(panel?.className).not.toContain("border-t");
        expect(panel?.textContent ?? "").not.toContain("%");
        expect(host.querySelector('[data-testid="return-self-yes"]')).not.toBeNull();
        expect(host.querySelector('[data-testid="return-self-maybe"]')).not.toBeNull();
        expect(host.querySelector('[data-testid="return-self-no"]')).not.toBeNull();
      } else {
        expect(host.querySelector('[data-testid="return-self-forecast"]')).toBeNull();
      }
    },
  );

  it.each([
    {
      place: "in-play card",
      expectSelfPrompt: false,
      expectedPct: "38%",
      screenSelector: '[data-testid="card"]',
      makeState: () => ({
        packId: DAILY_PACK.id,
        phase: "play" as const,
        index: 0,
        turn: 0,
        here: [emptyEntry(DAILY_PACK, "Alex", "here")],
        link: [],
      }),
    },
    {
      place: "step-end summary",
      expectSelfPrompt: false,
      expectedPct: "42%",
      screenSelector: '[data-testid="step-end"]',
      makeState: () => {
        const alex = emptyEntry(DAILY_PACK, "Alex", "here");
        for (let i = 0; i < DAILY_PACK.perRound; i += 1) {
          alex.guesses[i] = fullGuess(DAILY_PACK.cards[i]);
          alex.times[i] = 10;
        }
        return {
          packId: DAILY_PACK.id,
          phase: "round" as const,
          index: DAILY_PACK.perRound - 1,
          turn: 0,
          here: [alex],
          link: [],
        };
      },
    },
    {
      place: "results",
      expectSelfPrompt: true,
      expectedPct: "60%",
      screenSelector: '[data-testid="share"]',
      makeState: () => ({
        packId: DAILY_PACK.id,
        phase: "results" as const,
        index: DAILY_PACK.cards.length - 1,
        turn: 0,
        here: [
          {
            ...emptyEntry(DAILY_PACK, "Alex", "here"),
            guesses: DAILY_PACK.cards.map((c) => fullGuess(c)),
            times: [10, 12, 14],
          },
        ],
        link: [],
      }),
    },
  ])(
    "restores the forecast card with '%' in $place once 100+ players are observed (648: A)",
    async ({ makeState, screenSelector, expectSelfPrompt, expectedPct }) => {
      saveGame(makeState());
      installFetchMock("first_session", "observed_200");
      await act(async () => {
        root?.render(<ChanceGame pack={DAILY_PACK} />);
      });
      await flushUi(5);
      const carryOnBtn = host.querySelector('[data-testid="carry-on"]') as HTMLButtonElement | null;
      if (carryOnBtn) {
        await act(async () => {
          carryOnBtn.click();
        });
        await flushUi(3);
      }
      expect(host.querySelector(screenSelector)).not.toBeNull();
      expect(host.querySelector('[data-testid="return-forecast-card"]')).not.toBeNull();
      expect(host.querySelector('[data-testid="return-forecast-pct"]')?.textContent).toBe(expectedPct);
      if (expectSelfPrompt) {
        expect(host.querySelector('[data-testid="return-self-forecast"]')).not.toBeNull();
      } else {
        expect(host.querySelector('[data-testid="return-self-forecast"]')).toBeNull();
      }
    },
  );
});
