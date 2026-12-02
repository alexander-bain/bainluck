/**
 * #14002 Order #1 (standing ruling 5): when a chart history request times out
 * (HTTP 504), the page shows NO chart rather than claiming "Limited probability
 * history available", while preserving #7547 when a prior loaded range is held.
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
  FuturesChart: ({ historyData }: { historyData: { history: { timestamp: string }[] }[] }) =>
    React.createElement("div", { "data-testid": "drawn-from" }, historyData[0]?.history[0]?.timestamp ?? ""),
}));

type Body = Record<string, unknown>;
type DeferredCall = {
  rung: "1W" | "1M" | "all";
  resolve: (b: Body) => void;
  reject: (e: Error) => void;
  settled: boolean;
};

const calls: DeferredCall[] = [];
const MARKET: Body = {
  id: 23502,
  name: "MLS Cup Champion",
  status: "open",
  mutually_exclusive: true,
  source: "kalshi",
  created_at: "2026-02-19T00:00:00+00:00",
  updated_at: new Date().toISOString(),
  outcomes: [
    { id: 101, name: "Vancouver Whitecaps", probability: 0.34, rank: 1, is_winner: false, last_updated: new Date().toISOString() },
    { id: 102, name: "LAFC", probability: 0.25, rank: 2, is_winner: false, last_updated: new Date().toISOString() },
  ],
};

jest.mock("@/lib/api", () => ({
  ...jest.requireActual("@/lib/api"),
  fetchFuturesMarket: jest.fn(async () => MARKET),
  fetchFuturesHistory: jest.fn(
    (_id: number, hours: number, _o?: unknown, _t?: unknown, _c?: unknown, options?: { range?: string }) =>
      new Promise<Body>((resolve, reject) => {
        const rung = options?.range === "full" ? "all" : hours === 168 ? "1W" : "1M";
        const entry: DeferredCall = {
          rung,
          resolve: (b) => { entry.settled = true; resolve(b); },
          reject: (e) => { entry.settled = true; reject(e); },
          settled: false,
        };
        calls.push(entry);
      }),
  ),
}));

import FuturesDetailPage from "../app/futures/[id]/page";
import { TeamSeasonJourney } from "../components/TeamSeasonJourney";
import type { ChampionshipPathEntry, TeamFutureItem } from "../lib/api";

type El = HTMLElement & { [k: string]: unknown };

function descendants(node: El): El[] {
  return [node, ...Array.from(node.childNodes).flatMap((n) => descendants(n as El))];
}
function reactProps(node: El): Record<string, (arg?: unknown) => void> {
  const key = Object.keys(node).find((k) => k.startsWith("__reactProps$"))!;
  return node[key] as Record<string, (arg?: unknown) => void>;
}

const delay = (ms: number) => new Promise<void>((r) => setTimeout(r, ms));
async function settle() {
  await act(async () => { await delay(5); });
}
async function until(predicate: () => boolean, what: string) {
  const deadline = Date.now() + 2000;
  while (!predicate()) {
    if (Date.now() > deadline) throw new Error(`never reached: ${what}`);
    await settle();
  }
}

function timeout504Error(): Error & { status: number } {
  return Object.assign(new Error("Chart history timed out"), { status: 504 });
}

function weekBody(): Body {
  const t0 = new Date("2026-10-13T19:00:00.000Z").getTime();
  const points = (p: number) =>
    [0, 1, 2].map((i) => ({
      timestamp: new Date(t0 + i * 24 * 3600 * 1000).toISOString(),
      probability: p,
      american_odds: null,
      bookmaker: "consensus",
    }));
  return {
    market_id: 23502,
    market_name: "MLS Cup Champion",
    hours: 168,
    actual_hours: 168,
    sparse: false,
    total_data_points: 6,
    outcomes: [
      { outcome_id: 101, name: "Vancouver Whitecaps", history: points(0.34) },
      { outcome_id: 102, name: "LAFC", history: points(0.25) },
    ],
  };
}

let host: El;
let root: ReturnType<typeof createRoot>;
const realFetch = global.fetch;

beforeEach(() => {
  calls.length = 0;
  global.fetch = jest.fn(() => new Promise<Response>(() => {})) as unknown as typeof fetch;
  (window as unknown as Record<string, unknown>).history = { state: null, replaceState: jest.fn() };
  host = document.createElement("div") as unknown as El;
  document.body.appendChild(host);
  root = createRoot(host);
});

afterEach(async () => {
  await act(async () => root.unmount());
  document.body.removeChild(host);
  global.fetch = realFetch;
});

describe("#14002 chart timeout renders no chart (standing ruling 5)", () => {
  it("initial /futures/[id] 504 renders neither Probability Trend card nor Limited probability history available", async () => {
    await act(async () => {
      root.render(
        <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
          <FuturesDetailPage params={{ id: "23502" }} />
        </SWRConfig>,
      );
    });
    await until(() => calls.some((c) => c.rung === "1W"), "initial 1W chart fetch");
    await act(async () => {
      calls[calls.length - 1].reject(timeout504Error());
      await delay(5);
    });
    await settle();

    const text = host.textContent ?? "";
    expect(text).toContain("MLS Cup Champion");
    expect(text).not.toContain("Probability Trend");
    expect(text).not.toContain("Limited probability history available");
  });

  it("TeamSeasonJourney 504 renders nothing", async () => {
    const futures: TeamFutureItem[] = [
      {
        market_id: 23502,
        market_name: "MLS Cup Champion",
        outcome_id: 101,
        outcome_name: "Vancouver Whitecaps",
        market_tier: 1,
        probability: 0.34,
        probability_change_24h: null,
        rank: 1,
        total_outcomes: 29,
        resolution_date: null,
        category: "soccer",
        source: "kalshi",
      },
    ];
    const path: ChampionshipPathEntry[] = [
      {
        tier: 1,
        label: "Champion",
        market_id: 23502,
        market_name: "MLS Cup Champion",
        probability: 0.34,
        rank: 1,
        movement: null,
      },
    ];
    await act(async () => {
      root.render(
        <TeamSeasonJourney futures={futures} championshipPath={path} teamColor="#112233" />,
      );
    });
    await until(() => calls.length === 1, "TeamSeasonJourney single fetch");
    await act(async () => {
      calls[0].reject(timeout504Error());
      await delay(5);
    });
    await settle();

    expect(host.childNodes.length).toBe(0);
    expect(host.textContent ?? "").toBe("");
  });

  it("range switch to All that 504s preserves held 1W chart (#7547)", async () => {
    await act(async () => {
      root.render(
        <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
          <FuturesDetailPage params={{ id: "23502" }} />
        </SWRConfig>,
      );
    });
    await until(() => calls.some((c) => c.rung === "1W"), "initial 1W fetch");
    await act(async () => {
      calls[calls.length - 1].resolve(weekBody());
      await delay(5);
    });
    await settle();

    const allChip = descendants(host).find(
      (n) => n.tagName === "BUTTON" && n["aria-pressed"] !== undefined && n.textContent === "All",
    );
    expect(allChip).toBeDefined();
    await act(async () => { reactProps(allChip!).onClick(); });
    await settle();
    await until(() => calls.some((c) => c.rung === "all"), "All range fetch");

    await act(async () => {
      calls[calls.length - 1].reject(timeout504Error());
      await delay(5);
    });
    await settle();

    const drawn = descendants(host).find((n) => n["data-testid"] === "drawn-from");
    expect(drawn?.textContent).toBe("2026-10-13T19:00:00.000Z");
    const heldNote = descendants(host).find((n) => n["data-testid"] === "futures-trend-range-held");
    expect(heldNote?.textContent).toContain("Couldn't load this market's history. Showing the last 7 days.");
  });
});
