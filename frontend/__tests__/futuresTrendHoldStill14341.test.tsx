/**
 * #14341 — /futures/[id] reserves the Probability Trend slot while initial
 * /history is loading so settled outcomes & related-by-tag do not shift down
 * (+386.78 px, CLS 0.0765), while preserving #14002 (no chart on 504 timeout).
 */
import "./helpers/minimalDom";
import React, { act } from "react";
import { createRoot } from "react-dom/client";
import { SWRConfig } from "swr";

jest.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(""),
  useRouter: () => ({ replace: () => {}, push: () => {} }),
}));
jest.mock("@/hooks", () => ({
  usePageTracking: () => {},
  useScrollDepth: () => {},
  useEngagementTime: () => {},
  usePinnedFutures: () => ({ isPinned: () => false, togglePin: () => {}, isMaxReached: false }),
}));
jest.mock("@/components/Analytics", () => ({ useAnalyticsContext: () => ({ track: () => {} }) }));
jest.mock("@/hooks/useMarketStream", () => ({ useMarketStream: () => {} }));
jest.mock("@/hooks/useFuturesDetailStream", () => ({ useFuturesDetailStream: () => {} }));
jest.mock("next/link", () => ({
  __esModule: true,
  default: ({ children, href, ...rest }: { children: React.ReactNode; href: unknown }) =>
    React.createElement("a", { href: String(href), ...rest }, children),
}));
jest.mock("@/components/FuturesChart", () => ({
  __esModule: true,
  FuturesChart: () =>
    React.createElement(
      "div",
      { "data-testid": "futures-chart-mock", style: { height: "290px" } },
      "Chart",
    ),
}));

type Deferred = { resolve: (v: Record<string, unknown>) => void; reject: (e: Error) => void };
const pendingHistory: Deferred[] = [];

const SAMPLE_MARKET = {
  id: 888001,
  name: "Meadowlark Symphony wins Regional Showcase",
  status: "open",
  mutually_exclusive: true,
  source: "kalshi",
  created_at: "2024-06-01T00:00:00Z",
  updated_at: "2024-11-15T20:00:00Z",
  outcomes: [
    { id: 1, name: "Meadowlark Symphony", probability: 0.62, rank: 1, is_winner: false, last_updated: "2024-11-15T20:00:00Z" },
    { id: 2, name: "Harbor Choir", probability: 0.38, rank: 2, is_winner: false, last_updated: "2024-11-15T20:00:00Z" },
  ],
};

jest.mock("@/lib/api", () => ({
  ...jest.requireActual("@/lib/api"),
  fetchFuturesMarket: jest.fn(async () => SAMPLE_MARKET),
  fetchFuturesHistory: jest.fn(
    () =>
      new Promise<Record<string, unknown>>((resolve, reject) => {
        pendingHistory.push({ resolve, reject });
      }),
  ),
  fetchRelatedEvents: jest.fn(async () => ({ events: [] })),
}));

import FuturesDetailPage from "../app/futures/[id]/page";

type El = HTMLElement & { [k: string]: unknown };
function descendants(node: El): El[] {
  return [node, ...Array.from(node.childNodes).flatMap((n) => descendants(n as El))];
}
const delay = (ms: number) => new Promise<void>((r) => setTimeout(r, ms));

describe("#14341 /futures/[id] Probability Trend loading hold", () => {
  beforeEach(() => {
    pendingHistory.length = 0;
  });

  it("holds a min-h-[387px] Probability Trend loading card before /history arrives", async () => {
    const host = document.createElement("div") as unknown as El;
    const root = createRoot(host as unknown as Element);

    await act(async () => {
      root.render(
        React.createElement(
          SWRConfig,
          { value: { provider: () => new Map(), dedupingInterval: 0 } },
          React.createElement(FuturesDetailPage, { params: { id: "888001" } }),
        ),
      );
      await delay(25);
    });

    const allNodes = descendants(host);
    const loadingSlot = allNodes.find((n) => n["data-testid"] === "futures-trend-loading");
    expect(loadingSlot).toBeDefined();
    expect(loadingSlot?.["aria-busy"]).toBe("true");
    expect(String(loadingSlot?.["class"] ?? loadingSlot?.className ?? "")).toContain("min-h-[387px]");
    expect(allNodes.find((n) => n["data-testid"] === "futures-chart-mock")).toBeUndefined();

    // Resolve history with real price series -> swaps loading card for chart
    await act(async () => {
      pendingHistory[0]?.resolve({
        market_id: 888001,
        hours: 720,
        outcomes: [
          {
            outcome_id: 1,
            name: "Meadowlark Symphony",
            history: [
              { timestamp: "2024-11-14T12:00:00Z", probability: 0.54 },
              { timestamp: "2024-11-15T12:00:00Z", probability: 0.62 },
            ],
          },
        ],
      });
      await delay(25);
    });

    const settledNodes = descendants(host);
    expect(settledNodes.find((n) => n["data-testid"] === "futures-trend-loading")).toBeUndefined();
    expect(settledNodes.find((n) => n["data-testid"] === "futures-chart-mock")).toBeDefined();

    await act(async () => {
      root.unmount();
    });
  });

  it("removes the loading card when initial /history rejects with 504 (#14002)", async () => {
    const host = document.createElement("div") as unknown as El;
    const root = createRoot(host as unknown as Element);

    await act(async () => {
      root.render(
        React.createElement(
          SWRConfig,
          { value: { provider: () => new Map(), dedupingInterval: 0 } },
          React.createElement(FuturesDetailPage, { params: { id: "888001" } }),
        ),
      );
      await delay(25);
    });

    expect(descendants(host).find((n) => n["data-testid"] === "futures-trend-loading")).toBeDefined();

    await act(async () => {
      const err = Object.assign(new Error("Gateway Timeout"), { status: 504 });
      pendingHistory[0]?.reject(err);
      await delay(25);
    });

    const afterErr = descendants(host);
    expect(afterErr.find((n) => n["data-testid"] === "futures-trend-loading")).toBeUndefined();
    expect(afterErr.find((n) => n["data-testid"] === "futures-chart-mock")).toBeUndefined();

    await act(async () => {
      root.unmount();
    });
  });
});
