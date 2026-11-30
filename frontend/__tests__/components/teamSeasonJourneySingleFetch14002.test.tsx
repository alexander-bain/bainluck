/**
 * #14002 — TeamSeasonJourney fetches /api/futures/{id}/history?hours=4320&outcome_id=...
 * ONCE per selected (marketId, outcomeId), cancels in-flight requests on unmount/switch,
 * and does not multiply calls via apiFetch retries when `maxRetries: 0` is set.
 *
 * Why it regressed before: TeamPage builds `futures = servedFutures.map(patchFuture)` inline
 * on every render. TeamSeasonJourney depended on `[pick]` (whose reference changed on every
 * live-stream/grid/prop-races update), firing 3 to 10 overlapping 4320h requests per minute.
 */

import React from "react";

type HookEffectEntry = {
  deps: unknown[] | undefined;
  effect: () => void | (() => void);
  cleanup: void | (() => void);
  dirty: boolean;
};

const hookHarness = (() => {
  const states: unknown[] = [];
  const memos: Array<{ deps: unknown[] | undefined; value: unknown }> = [];
  const effects: HookEffectEntry[] = [];
  let stateIdx = 0;
  let memoIdx = 0;
  let effectIdx = 0;
  let lastRenderFn: (() => unknown) | null = null;
  let scheduled = false;

  function depsEqual(a: unknown[] | undefined, b: unknown[] | undefined): boolean {
    if (!a || !b || a.length !== b.length) return false;
    return a.every((v, i) => Object.is(v, b[i]));
  }

  function flushEffects() {
    for (const entry of effects) {
      if (!entry.dirty) continue;
      entry.dirty = false;
      if (typeof entry.cleanup === "function") entry.cleanup();
      entry.cleanup = entry.effect();
    }
  }

  function scheduleRerender() {
    if (scheduled || !lastRenderFn) return;
    scheduled = true;
    queueMicrotask(() => {
      scheduled = false;
      if (lastRenderFn) render(lastRenderFn);
    });
  }

  function reset() {
    unmount();
    states.length = 0;
    memos.length = 0;
    effects.length = 0;
    stateIdx = 0;
    memoIdx = 0;
    effectIdx = 0;
    lastRenderFn = null;
    scheduled = false;
  }

  function unmount() {
    for (const entry of effects) {
      if (typeof entry.cleanup === "function") {
        entry.cleanup();
        entry.cleanup = undefined;
      }
    }
    lastRenderFn = null;
  }

  function render<T>(fn: () => T): T {
    lastRenderFn = fn;
    stateIdx = 0;
    memoIdx = 0;
    effectIdx = 0;
    const out = fn();
    flushEffects();
    return out;
  }

  function useState<T>(initial: T | (() => T)): [T, (next: T | ((prev: T) => T)) => void] {
    const idx = stateIdx++;
    if (!(idx in states)) {
      states[idx] = typeof initial === "function" ? (initial as () => T)() : initial;
    }
    const setState = (next: T | ((prev: T) => T)) => {
      const prev = states[idx] as T;
      const computed = typeof next === "function" ? (next as (p: T) => T)(prev) : next;
      if (!Object.is(prev, computed)) {
        states[idx] = computed;
        scheduleRerender();
      }
    };
    return [states[idx] as T, setState];
  }

  function useMemo<T>(factory: () => T, deps: unknown[]): T {
    const idx = memoIdx++;
    const prev = memos[idx];
    if (!prev || !depsEqual(prev.deps, deps)) {
      memos[idx] = { deps, value: factory() };
    }
    return memos[idx].value as T;
  }

  function useEffect(effect: () => void | (() => void), deps?: unknown[]) {
    const idx = effectIdx++;
    const prev = effects[idx];
    if (!prev || deps === undefined || !depsEqual(prev.deps, deps)) {
      effects[idx] = {
        deps,
        effect,
        cleanup: prev?.cleanup,
        dirty: true,
      };
    }
  }

  return { reset, unmount, render, useState, useMemo, useEffect };
})();

jest.mock("react", () => {
  const actual = jest.requireActual("react");
  return {
    ...actual,
    useState: (init: unknown) => hookHarness.useState(init),
    useMemo: (fn: () => unknown, deps: unknown[]) => hookHarness.useMemo(fn, deps),
    useEffect: (fn: () => void | (() => void), deps?: unknown[]) => hookHarness.useEffect(fn, deps),
  };
});

jest.mock("../../components/FuturesChart", () => ({
  FuturesChart: () => null,
}));

import { TeamSeasonJourney } from "../../components/TeamSeasonJourney";
import * as api from "../../lib/api";
import type { ChampionshipPathEntry, TeamFutureItem } from "../../lib/api";
import type { FuturesHistoryResponse } from "../../lib/types";

function collectText(node: unknown): string {
  if (node == null || typeof node === "boolean") return "";
  if (typeof node === "string" || typeof node === "number") return String(node);
  if (Array.isArray(node)) return node.map(collectText).join(" ");
  if (typeof node === "object" && "props" in node) {
    const el = node as { props?: { children?: unknown } };
    return collectText(el.props?.children);
  }
  return "";
}

function makeFutures(prob: number, marketId = 3, outcomeId = 64): TeamFutureItem[] {
  return [
    {
      market_id: marketId,
      market_name: "NCAAB Championship Winner",
      outcome_id: outcomeId,
      outcome_name: "Houston Cougars",
      market_tier: 1,
      probability: prob,
      probability_change_24h: null,
      rank: 1,
      total_outcomes: 239,
      resolution_date: null,
      category: "basketball",
      source: "odds_api",
    },
  ];
}

function makePath(prob: number, marketId = 3): ChampionshipPathEntry[] {
  return [
    {
      tier: 1,
      label: "Champion",
      market_id: marketId,
      market_name: "NCAAB Championship Winner",
      probability: prob,
      rank: 1,
      movement: null,
    },
  ];
}

function makeHistoryResponse(marketId: number, outcomeId: number): FuturesHistoryResponse {
  return {
    market_id: marketId,
    market_name: "NCAAB Championship Winner",
    hours: 4320,
    actual_hours: 4320,
    outcomes: [
      {
        outcome_id: outcomeId,
        name: "Houston Cougars",
        history: [
          { timestamp: "2026-10-01T00:00:00Z", probability: 0.08, american_odds: null, bookmaker: "consensus" },
          { timestamp: "2026-11-29T00:00:00Z", probability: 0.09, american_odds: null, bookmaker: "consensus" },
        ],
        eliminated: false,
        eliminated_at: null,
      },
    ],
    round_boundaries: [],
    leaderboard: null,
    total_data_points: 2,
  };
}

async function flushMicrotasks() {
  for (let i = 0; i < 6; i += 1) {
    await Promise.resolve();
  }
}

describe("TeamSeasonJourney single-fetch guard (#14002)", () => {
  beforeEach(() => {
    hookHarness.reset();
    jest.restoreAllMocks();
  });

  afterEach(() => {
    hookHarness.reset();
    jest.restoreAllMocks();
  });

  test("re-renders with fresh array identities and live price updates trigger only ONE history fetch", async () => {
    const spy = jest
      .spyOn(api, "fetchFuturesHistory")
      .mockResolvedValue(makeHistoryResponse(3, 64));

    const draw = (prob: number) =>
      hookHarness.render(() =>
        TeamSeasonJourney({
          futures: makeFutures(prob),
          championshipPath: makePath(prob),
          teamColor: "#C8102E",
          season: "2026-27",
        }),
      );

    draw(0.08);
    await flushMicrotasks();

    let tree = draw(0.08);
    expect(collectText(tree)).toContain("8%");

    // Simulate 5 live-stream / secondary-hook re-renders returning fresh array objects & updated probs.
    for (const nextProb of [0.09, 0.1, 0.11, 0.12, 0.14]) {
      tree = draw(nextProb);
    }

    expect(spy).toHaveBeenCalledTimes(1);
    const call = spy.mock.calls[0];
    expect(call[0]).toBe(3);
    expect(call[1]).toBe(4320);
    expect(call[2]).toBe(64);
    expect(call[5]).toEqual(
      expect.objectContaining({
        signal: expect.any(AbortSignal),
        maxRetries: 0,
      }),
    );
    const signal = call[5]?.signal as AbortSignal;
    expect(signal.aborted).toBe(false);
    expect(collectText(tree)).toContain("14%");

    hookHarness.unmount();
    expect(signal.aborted).toBe(true);
  });

  test("switching (marketId, outcomeId) aborts prior request and fetches new pair once", async () => {
    const spy = jest.spyOn(api, "fetchFuturesHistory").mockImplementation(
      () => new Promise<FuturesHistoryResponse>(() => {}),
    );

    hookHarness.render(() =>
      TeamSeasonJourney({
        futures: makeFutures(0.2, 23502, 383330),
        championshipPath: makePath(0.2, 23502),
        teamColor: "#002244",
        season: "2026",
      }),
    );

    expect(spy).toHaveBeenCalledTimes(1);
    const firstSignal = spy.mock.calls[0][5]?.signal as AbortSignal;
    expect(firstSignal.aborted).toBe(false);

    hookHarness.render(() =>
      TeamSeasonJourney({
        futures: makeFutures(0.35, 181, 973),
        championshipPath: makePath(0.35, 181),
        teamColor: "#BA0C2F",
        season: "2026",
      }),
    );

    expect(firstSignal.aborted).toBe(true);
    expect(spy).toHaveBeenCalledTimes(2);
    expect(spy.mock.calls[1][0]).toBe(181);
    expect(spy.mock.calls[1][2]).toBe(973);
  });

  test("fetchFuturesHistory honors maxRetries: 0 and signal without requiring fresh: true", async () => {
    const controller = new AbortController();
    const origFetch = global.fetch;
    let seenSignal: AbortSignal | undefined;
    const mockFetch = jest
      .fn()
      .mockImplementationOnce((_url: string, init?: RequestInit) => {
        seenSignal = init?.signal ?? undefined;
        return Promise.resolve(new Response("Service Unavailable", { status: 502 }));
      })
      .mockImplementationOnce((_url: string, init?: RequestInit) => {
        seenSignal = init?.signal ?? undefined;
        return new Promise((_resolve, reject) => {
          init?.signal?.addEventListener("abort", () => {
            reject(new DOMException("Aborted", "AbortError"));
          });
        });
      });
    global.fetch = mockFetch as unknown as typeof fetch;

    try {
      await expect(
        api.fetchFuturesHistory(3, 4320, 64, undefined, undefined, {
          signal: controller.signal,
          maxRetries: 0,
        }),
      ).rejects.toThrow();

      expect(mockFetch).toHaveBeenCalledTimes(1);
      expect(seenSignal).toBeDefined();
      expect(seenSignal?.aborted).toBe(false);

      const pending = api.fetchFuturesHistory(3, 4320, 64, undefined, undefined, {
        signal: controller.signal,
        maxRetries: 0,
      });
      await flushMicrotasks();
      expect(mockFetch).toHaveBeenCalledTimes(2);
      expect(seenSignal?.aborted).toBe(false);
      controller.abort();
      expect(seenSignal?.aborted).toBe(true);
      await expect(pending).rejects.toThrow();
    } finally {
      global.fetch = origFetch;
    }
  });
});
