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
import { saveGame } from "@/lib/guess/storage";
import { evaluateReturnForecast, resolveLocalReturnStage } from "@/lib/guess/returnForecast";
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

function installFetchMock(stage: "first_session" | "first_return" | "done" = "first_session") {
  globalThis.fetch = jest.fn(async (input: RequestInfo | URL) => {
    const url = typeof input === "string" ? input : input.toString();
    if (url.includes("/api/guess/return-forecast")) {
      return mockJsonResponse(200, {
        mode: stage === "first_session" ? "session" : "account",
        stage,
        day: DAILY_PACK.id,
        base_pct: 24,
        basis: "Based on what you played today.",
        rules: {
          base_pct: 24,
          base_basis: "Based on what you played today.",
          deltas: {
            easy_finished: { delta: 6, reason: "Finished the Easy cards." },
            all_finished: { delta: 12, reason: "Finished all 15 cards." },
          },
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
    jest.useRealTimers();
  });

  it("uses only Call 134 sentences, grades first return once (return or miss), and disappears afterward", () => {
    const cfg = {
      mode: "session" as const,
      stage: "first_session" as const,
      day: "2026-12-04",
      base_pct: 24,
      basis: "Daily cohort baseline.",
      rules: {
        base_pct: 24,
        base_basis: "Based on what you played today.",
        deltas: {
          easy_finished: { delta: 6, reason: "Finished the Easy cards." },
          all_finished: { delta: 12, reason: "Finished all 15 cards." },
        },
      },
      yesterday: null,
    };

    const s0 = evaluateReturnForecast(cfg, {});
    const s1 = evaluateReturnForecast(cfg, { easy_finished: true });
    const s2 = evaluateReturnForecast(cfg, { easy_finished: true, all_finished: true });
    expect(s0.pct).toBe(24);
    expect(s0.basis).toBe("Based on what you played today.");
    expect(s1.pct).toBe(30);
    expect(s1.basis).toBe("Finished the Easy cards.");
    expect(s2.pct).toBe(42);
    expect(s2.basis).toBe("Finished the Easy cards. Finished all 15 cards.");

    // First session saves forecast, first return grades once, second return is permanently done.
    localStorage.clear();
    expect(resolveLocalReturnStage("2026-12-03", 38)).toEqual({ stage: "first_session", line: null });
    expect(resolveLocalReturnStage("2026-12-04", 24)).toEqual({
      stage: "first_return",
      line: "We said 38%. You came back.",
    });
    expect(resolveLocalReturnStage("2026-12-05", 24)).toEqual({ stage: "done", line: null });

    // Skipped day prints "You sat that one out." then stops appearing.
    localStorage.clear();
    expect(resolveLocalReturnStage("2026-12-01", 38)).toEqual({ stage: "first_session", line: null });
    expect(resolveLocalReturnStage("2026-12-04", 24)).toEqual({
      stage: "first_return",
      line: "We said 38%. You sat that one out.",
    });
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

    // 1. First session: shows forecast card with plain line under number, no settlement line
    installFetchMock("first_session");
    await act(async () => {
      root?.render(<ChanceGame pack={DAILY_PACK} />);
    });
    await flushUi(5);
    expect(host.querySelector('[data-testid="return-forecast-card"]')).not.toBeNull();
    expect(host.querySelector('[data-testid="return-forecast-pct"]')?.textContent).toBe("42%");
    const basisEl = host.querySelector('[data-testid="return-forecast-basis"]') as HTMLElement;
    expect(basisEl.textContent).toBe("Finished the Easy cards. Finished all 15 cards.");
    expect(basisEl.className).toContain("text-text-primary");
    expect(basisEl.className).not.toContain("text-text-secondary");
    expect(host.querySelector('[data-testid="return-settlement"]')).toBeNull();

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
});
