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
import {
  evaluateReturnForecast,
  resolveAndSaveLocalReturnSettlement,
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

describe("#14564 return forecast & settlement", () => {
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

  it("moves forecast with session actions, always gives a plain basis without 'cohort', and settles return & miss", () => {
    const cfg = {
      mode: "session" as const,
      day: "2026-12-04",
      base_pct: 25,
      basis: "Daily cohort baseline.",
      rules: {
        base_pct: 25,
        base_basis: "Daily cohort baseline.",
        deltas: {
          easy_finished: { delta: 6, reason: "Finished the Easy cards." },
          all_finished: { delta: 12, reason: "Finished all 15 cards." },
          shared_link: { delta: 9, reason: "Sent a link to friends." },
        },
      },
      yesterday: null,
    };

    const s0 = evaluateReturnForecast(cfg, {});
    const s1 = evaluateReturnForecast(cfg, { easy_finished: true });
    const s2 = evaluateReturnForecast(cfg, { easy_finished: true, all_finished: true, shared_link: true });
    expect(s1.pct).toBeGreaterThan(s0.pct);
    expect(s2.pct).toBeGreaterThan(s1.pct);
    expect(s0.basis).toBeTruthy();
    expect(s0.basis.toLowerCase()).not.toContain("cohort");
    expect(s2.basis).toContain("Finished all 15 cards.");

    // Signed-out settlement: consecutive day -> came back; skipped day -> missed
    localStorage.setItem(
      "guess-return-forecast-v1",
      JSON.stringify({ day: "2026-12-03", pct: 38, basis: "Based on today's game." }),
    );
    const returned = resolveAndSaveLocalReturnSettlement("2026-12-04", 44, "Finished all 15 cards.");
    expect(returned?.line).toBe("We said 38%. You came back.");

    localStorage.setItem(
      "guess-return-forecast-v1",
      JSON.stringify({ day: "2026-12-01", pct: 38, basis: "Based on today's game." }),
    );
    const missed = resolveAndSaveLocalReturnSettlement("2026-12-04", 44, "Finished all 15 cards.");
    expect(missed?.line).toBe("We said 38%. You sat that one out.");
  });

  it("renders forecast while playing, after results, and shows next-visit settlement in ChanceGame", async () => {
    localStorage.setItem(
      "guess-return-forecast-v1",
      JSON.stringify({ day: "2026-12-03", pct: 38, basis: "Based on yesterday." }),
    );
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

    globalThis.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/guess/return-forecast")) {
        return mockJsonResponse(200, {
          mode: "session",
          day: DAILY_PACK.id,
          base_pct: 24,
          basis: "Based on today's game.",
          rules: {
            base_pct: 24,
            base_basis: "Based on today's game.",
            deltas: {
              easy_finished: { delta: 6, reason: "Finished the Easy cards." },
              medium_finished: { delta: 8, reason: "Finished Medium too." },
              all_finished: { delta: 12, reason: "Finished all 15 cards." },
            },
          },
          yesterday: null,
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

    await act(async () => {
      root?.render(<ChanceGame pack={DAILY_PACK} />);
    });
    await flushUi(5);

    const card = host.querySelector('[data-testid="return-forecast-card"]');
    expect(card).not.toBeNull();
    expect(host.querySelector('[data-testid="return-forecast-pct"]')?.textContent).toBe("57%");
    const basisText = host.querySelector('[data-testid="return-forecast-basis"]')?.textContent ?? "";
    expect(basisText).toContain("Finished all 15 cards.");
    expect(basisText.toLowerCase()).not.toContain("cohort");
    expect(host.querySelector('[data-testid="return-settlement"]')?.textContent).toBe(
      "We said 38%. You came back.",
    );
  });
});
