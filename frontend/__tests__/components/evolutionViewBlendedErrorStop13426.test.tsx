/**
 * @jest-environment jsdom
 */
/**
 * #13426 / #13963 — Once the blended `/probability-timeline` route fails in
 * `EvolutionView`, `onBlendedError` must permanently stop re-asking the failing
 * blended route across subsequent 60-second SWR refresh ticks.
 */

import React, { act } from "react";
import { createRoot } from "react-dom/client";
import { SWRConfig } from "swr";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const mockFetchTournamentTimeline = jest.fn();
const mockFetchFuturesHistory = jest.fn();
const mockFetchMultiMarketHistory = jest.fn();
const mockFetchFuturesMarket = jest.fn();

jest.mock("@/lib/api", () => {
  const actual = jest.requireActual("@/lib/api");
  return {
    ...actual,
    fetchGolfTournamentProbabilityTimeline: (...args: unknown[]) =>
      mockFetchTournamentTimeline(...args),
    fetchFuturesHistory: (...args: unknown[]) => mockFetchFuturesHistory(...args),
    fetchMultiMarketHistory: (...args: unknown[]) => mockFetchMultiMarketHistory(...args),
    fetchFuturesMarket: (...args: unknown[]) => mockFetchFuturesMarket(...args),
  };
});

jest.mock("@/components/FuturesChart", () => ({
  __esModule: true,
  FuturesChart: () => <div data-testid="mock-futures-chart" />,
}));

jest.mock("@/components/EvolutionLeaderboard", () => ({
  __esModule: true,
  EvolutionLeaderboard: () => null,
}));

jest.mock("@/components/PartialHistoryCaption", () => ({
  __esModule: true,
  PartialHistoryCaption: () => null,
}));

import { EvolutionView } from "@/components/EvolutionView";

describe("#13963 EvolutionView stops calling blended route after failure", () => {
  beforeEach(() => {
    jest.useFakeTimers();
    mockFetchTournamentTimeline.mockReset();
    mockFetchFuturesHistory.mockReset();
    mockFetchMultiMarketHistory.mockReset();
    mockFetchFuturesMarket.mockReset();
  });

  afterEach(() => {
    jest.useRealTimers();
  });

  it("calls the blended tournament route only once across two 60s refresh ticks after an error", async () => {
    const now = Date.now();
    mockFetchTournamentTimeline.mockRejectedValue(new Error("20s timeout"));
    mockFetchFuturesHistory.mockResolvedValue({
      market_id: 72106000,
      market_name: "Fallback Market",
      hours: 168,
      outcomes: [
        {
          outcome_id: 1,
          name: "Scottie Scheffler",
          history: [
            { timestamp: new Date(now - 4 * 3_600_000).toISOString(), probability: 0.25 },
            { timestamp: new Date(now - 1 * 3_600_000).toISOString(), probability: 0.3 },
          ],
        },
      ],
    });

    const host = document.createElement("div");
    document.body.appendChild(host);
    const root = createRoot(host);

    try {
      await act(async () => {
        root.render(
          <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
            <EvolutionView marketId={72106000} golfTournamentSlug="the-masters" />
          </SWRConfig>,
        );
      });

      for (let i = 0; i < 6; i += 1) {
        await act(async () => {
          await Promise.resolve();
        });
      }

      expect(mockFetchTournamentTimeline).toHaveBeenCalledTimes(1);
      const initialFallbackCalls = mockFetchFuturesHistory.mock.calls.length;
      expect(initialFallbackCalls).toBeGreaterThanOrEqual(1);

      // Advance across two 60-second SWR refresh ticks (120_000ms total).
      for (let tick = 0; tick < 2; tick += 1) {
        await act(async () => {
          jest.advanceTimersByTime(60_000);
        });
        for (let i = 0; i < 4; i += 1) {
          await act(async () => {
            await Promise.resolve();
          });
        }
      }

      expect(mockFetchTournamentTimeline).toHaveBeenCalledTimes(1);
      expect(mockFetchFuturesHistory.mock.calls.length).toBeGreaterThan(initialFallbackCalls);
    } finally {
      act(() => root.unmount());
      document.body.removeChild(host);
    }
  });
});
