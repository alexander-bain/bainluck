/**
 * The "Biggest move" strip above the standings of a futures page.
 *
 * The standings stay in probability order, so a sixth choice that jumped 14
 * points in a day is still sixth. The strip is where the page says it. Every
 * name and price here is made up, and the clock is pinned to NOW.
 */
import "./helpers/minimalDom";
import React, { act } from "react";
import { createRoot } from "react-dom/client";
import { renderToStaticMarkup } from "react-dom/server";
import { SWRConfig } from "swr";

let query = "";
jest.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(query),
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
jest.mock("@/components/FuturesChart", () => ({ __esModule: true, FuturesChart: () => null }));
// The page asks once more for a history the server is still fetching: here at once, not in 20 seconds.
jest.mock("@/lib/futuresHistoryFill", () => ({
  ...jest.requireActual("@/lib/futuresHistoryFill"),
  historyFillRetryDelay: (attempt: number) => (attempt === 0 ? 1 : null),
}));

let served: { market: Record<string, unknown>; history: (hours: number) => unknown };
const historyCalls: number[] = [];
jest.mock("@/lib/api", () => ({
  ...jest.requireActual("@/lib/api"),
  fetchFuturesMarket: jest.fn(async () => served.market),
  fetchFuturesHistory: jest.fn(async (_id: number, hours: number) => {
    historyCalls.push(hours);
    return served.history(hours);
  }),
  fetchRelatedEvents: jest.fn(async () => ({ events: [] })),
}));

import FuturesDetailPage from "../app/futures/[id]/page";
import { FuturesMoverSpotlight } from "@/components/futures/FuturesMoverSpotlight";
import type { BiggestMoves } from "@/lib/futuresPageRanking";

const NOW = Date.parse("2020-02-15T12:00:00Z");
const hoursAgo = (hours: number) => new Date(NOW - hours * 3_600_000).toISOString();

/* ── What the strip says ───────────────────────────────────────────────── */

const strip = (moves: BiggestMoves | null) =>
  renderToStaticMarkup(<FuturesMoverSpotlight moves={moves} marketName="Harbor League: 2020 Champion" />);
const words = (html: string) =>
  html.replace(/<[^>]+>/g, " ").replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/\s+/g, " ").trim();

const mover = (name: string, probability: number, points: number, percent = Math.round(probability * 100)) =>
  ({ id: 6, name, probability, percent, points });

describe("what the strip says", () => {
  it("names who moved, which way, how far, and where that leaves them", () => {
    const html = strip({ window: "day", movers: [mover("Birch Lake Magpies", 0.19, 14)] });
    expect(words(html)).toBe("Biggest move in the last 24 hours Birch Lake Magpies up 14 pts to 19%");
  });

  it("names two, and says the week when it is the week", () => {
    const html = strip({
      window: "week",
      movers: [mover("Birch Lake Magpies", 0.19, 14), { ...mover("Ridge Foxes", 0.09, -6), id: 4 }],
    });
    expect(words(html)).toBe(
      "Biggest moves in the last 7 days Birch Lake Magpies up 14 pts to 19% Ridge Foxes down 6 pts to 9%",
    );
  });

  it("prints the same percentage as the contender's row", () => {
    // 13.5 on its own would print 14%.
    expect(words(strip({ window: "day", movers: [mover("Ridge Foxes", 0.135, 6, 13)] }))).toContain(
      "up 6 pts to 13%",
    );
  });

  it("never rounds an open probability to zero or to certainty", () => {
    expect(words(strip({ window: "day", movers: [mover("Ridge Foxes", 0.004, -8)] }))).toContain("to <1%");
    expect(words(strip({ window: "day", movers: [mover("Ridge Foxes", 0.996, 8)] }))).toContain("to >99%");
  });

  it("does not repeat the board's own name in front of a contender", () => {
    const html = strip({
      window: "day",
      movers: [mover("Harbor League: 2020 Champion Ridge Foxes", 0.3, 8)],
    });
    expect(words(html)).toBe("Biggest move in the last 24 hours Ridge Foxes up 8 pts to 30%");
  });

  it("is nothing at all when nobody moved", () => {
    expect(strip(null)).toBe("");
  });

  it("uses no text smaller than 12 pixels and no raw color", () => {
    const html = strip({ window: "day", movers: [mover("Ridge Foxes", 0.3, 8)] });
    expect(html).not.toMatch(/text-\[(?:\d|1[01])(?:\.\d+)?px\]/);
    expect(html).not.toMatch(/#[0-9a-fA-F]{3,8}\b|text-(?:green|red|gray|slate|emerald)-\d/);
  });
});

/* ── Where the page puts it ────────────────────────────────────────────── */

const NAMES = ["Harbor Lanterns", "Ridge Foxes", "Dune Runners", "Pine Otters", "Quarry Bells", "Birch Lake Magpies"];
const row = (i: number, probability: number, extra: Record<string, unknown> = {}) => ({
  id: i + 1,
  name: NAMES[i],
  probability,
  rank: i + 1,
  rank_change_24h: null,
  probability_change_24h: null,
  opening_probability: null,
  is_winner: false,
  resolution_source: null,
  last_updated: hoursAgo(0.2),
  ...extra,
});
/** The sixth contender rose 14 points in a day. It is still below the top two. */
const THEN = [0.25, 0.21, 0.17, 0.15, 0.13, 0.05];
const LATER = [0.24, 0.2, 0.16, 0.09, 0.08, 0.19];
const market = (probabilities: number[], extra: Record<string, unknown> = {}) => ({
  id: 888001,
  name: "Harbor League: 2020 Champion",
  status: "open",
  market_type: "field",
  mutually_exclusive: true,
  source: "kalshi",
  created_at: "2019-11-01T00:00:00Z",
  updated_at: hoursAgo(0.2),
  outcomes: probabilities.map((p, i) => row(i, p)),
  ...extra,
});
const history = (then: number[], later: number[], hours = 168) => ({
  market_id: 888001,
  market_name: "Harbor League: 2020 Champion",
  hours,
  outcomes: then.map((p, i) => ({
    outcome_id: i + 1,
    name: NAMES[i],
    history: [
      { timestamp: hoursAgo(168), probability: p },
      { timestamp: hoursAgo(30), probability: p },
      { timestamp: hoursAgo(0.5), probability: later[i] },
    ],
  })),
});

type El = HTMLElement & { [k: string]: unknown };
const descendants = (node: El): El[] => [
  node,
  ...Array.from(node.childNodes).flatMap((n) => descendants(n as El)),
];
/** The text of a part of the page, or undefined when the page does not have it. */
const textOf = (host: El, testId: string) =>
  descendants(host).find((n) => n["data-testid"] === testId)?.textContent ?? undefined;
const STRIP = "futures-biggest-move";
const settle = () => act(async () => { await new Promise<void>((r) => setTimeout(r, 25)); });
/** Taps the button that says exactly `label`. */
async function tap(host: El, label: string) {
  const button = descendants(host).find((n) => n.tagName?.toLowerCase() === "button" && n.textContent === label);
  const props = Object.entries(button ?? {}).find(([key]) => key.startsWith("__reactProps"))?.[1];
  await act(async () => (props as { onClick: () => void }).onClick());
  await settle();
}

async function open() {
  const host = document.createElement("div") as unknown as El;
  const root = createRoot(host as unknown as Element);
  const cache = new Map();
  const goTo = async (id: string) => {
    await act(async () => {
      root.render(
        <SWRConfig value={{ provider: () => cache, dedupingInterval: 0 }}>
          <FuturesDetailPage params={{ id }} />
        </SWRConfig>,
      );
    });
    await settle();
  };
  await goTo("888001");
  return { host, goTo, close: () => act(async () => root.unmount()) };
}

describe("where the page puts it", () => {
  beforeEach(() => {
    historyCalls.length = 0;
    query = "";
    // Only the clock: the page's own timers have to run.
    jest.useFakeTimers({
      now: NOW,
      doNotFake: [
        "setTimeout", "clearTimeout", "setInterval", "clearInterval", "setImmediate", "clearImmediate",
        "nextTick", "queueMicrotask", "performance", "hrtime",
      ],
    });
    Object.assign(window, { history: { state: null, replaceState: () => {} } });
  });
  afterEach(() => jest.useRealTimers());

  it("sits above the standings, which stay in probability order", async () => {
    served = { market: market(LATER), history: () => history(THEN, LATER) };
    const { host, close } = await open();
    const text = host.textContent ?? "";
    await close();

    const standings = text.slice(text.indexOf("All Outcomes"));
    expect(standings).toMatch(
      /^All Outcomes\W*Biggest moves in the last 24 hours\W*Birch Lake Magpies up 14 pts to 19%/,
    );
    // Below the sort chips, the last of which is "Name", come the rows.
    const rows = standings.slice(standings.indexOf("Name"));
    const inOrder = ["Harbor Lanterns", "Ridge Foxes", "Birch Lake Magpies", "Dune Runners", "Pine Otters", "Quarry Bells"];
    const positions = inOrder.map((name) => rows.indexOf(name));
    expect(Math.min(...positions)).toBeGreaterThan(0);
    expect(positions).toEqual([...positions].sort((a, b) => a - b));
  });

  it("prints the number the contender's row prints", async () => {
    const outcomes = LATER.map((p, i) => row(i, i === 5 ? 0.185 : p, i === 5 ? { rendered_percent: 18 } : {}));
    served = { market: market(LATER, { outcomes }), history: () => history(THEN, LATER) };
    const { host, close } = await open();
    const text = host.textContent ?? "";
    await close();
    // From 5%. On its own 18.5 would print 19%, and the row prints 18%.
    expect(text).toMatch(/Birch Lake Magpies up 13 pts to 18%/);
    expect(text.slice(text.indexOf("Name"))).toMatch(/Birch Lake Magpies(?:Latest)?18%/);
  });

  // Two boards, number by number: three contenders, one winner, open for months, and
  // no change served on any row, so the chart's own readings have to say what moved.
  const threeWay = (readings: [hours: number, percents: number[]][], now: number[], first = {}) => {
    const share = (percents: number[]) => percents.map((p) => p / 100);
    served = {
      market: market(share(now), { outcomes: share(now).map((p, i) => row(i, p, i === 0 ? first : {})) }),
      history: () => ({
        ...history([], []),
        outcomes: now.map((_, i) => ({
          outcome_id: i + 1,
          name: NAMES[i],
          history: readings.map(([hours, percents]) => ({
            timestamp: hoursAgo(hours), probability: share(percents)[i],
          })),
        })),
      }),
    };
  };

  it("says nothing of a contender four points up on the day, whatever the chart read in between", async () => {
    threeWay([[24, [1, 49, 50]], [0.5, [8, 46, 46]]], [5, 47, 48]);
    const { host, close } = await open();
    const said = textOf(host, STRIP);
    await close();
    // It said "up 7 pts to 5%", which starts below zero.
    expect(said).toBeUndefined();
  });

  it("starts from what the contender stood at 24 hours ago, not from the readings around it", async () => {
    threeWay([[25, [40, 39, 21]], [24, [52, 31, 17]], [23, [40, 39, 21]], [0, [46, 35, 19]]], [46, 35, 19]);
    const { host, close } = await open();
    const said = textOf(host, STRIP);
    await close();
    // It said "up 6 pts to 46%" of a contender that fell from 52%.
    expect(said).toBe("Biggest move in the last 24 hoursHarbor Lanterns down 6 pts to 46%");
  });

  it("does not take the day from the server's own change, which starts from the first price inside it", async () => {
    // The same board. The server counts from the 40% it read 23 hours ago.
    const own = { probability_change_24h: 0.06, price_changed_at: hoursAgo(0.2) };
    threeWay([[25, [40, 39, 21]], [24, [52, 31, 17]], [23, [40, 39, 21]], [0, [46, 35, 19]]], [46, 35, 19], own);
    const { host, close } = await open();
    const said = textOf(host, STRIP);
    await close();
    expect(said).toBe("Biggest move in the last 24 hoursHarbor Lanterns down 6 pts to 46%");
  });

  it("leaves no trace when nobody moved five points", async () => {
    served = { market: market(THEN), history: () => history(THEN, THEN) };
    const { host, close } = await open();
    expect(host.textContent).toContain("Birch Lake Magpies");
    expect(textOf(host, STRIP)).toBeUndefined();
    await close();
  });

  it.each([
    ["resolved", { status: "resolved", resolution_date: hoursAgo(2) }],
    ["withdrawn", { status: "withdrawn" }],
    ["closed", { status: "closed" }],
  ])("is not on a %s board", async (_name, extra) => {
    served = { market: market(LATER, extra), history: (h) => history(THEN, LATER, h) };
    const { host, close } = await open();
    expect(host.textContent).toContain("Birch Lake Magpies");
    expect(textOf(host, STRIP)).toBeUndefined();
    await close();
  });

  it("is not on a board that prints a ladder of thresholds in place of the standings", async () => {
    const rungs = ["Over 40", "Over 50", "Over 60"].map((name, i) => ({ ...row(i, [0.9, 0.6, 0.3][i]), name }));
    served = {
      market: market(LATER, { market_type: "quantity", mutually_exclusive: false, outcomes: rungs }),
      history: () => history([0.9, 0.4, 0.3], [0.9, 0.6, 0.3]),
    };
    const { host, close } = await open();
    expect(host.textContent).toContain("Over 50");
    expect(textOf(host, "futures-sort-controls")).toBeUndefined();
    expect(textOf(host, STRIP)).toBeUndefined();
    await close();
  });

  it("waits for the history, and then says it", async () => {
    let arrive: (body: unknown) => void = () => {};
    served = { market: market(LATER), history: () => new Promise((resolve) => { arrive = resolve; }) };
    const { host, close } = await open();
    expect(host.textContent).toContain("Birch Lake Magpies");
    expect(textOf(host, STRIP)).toBeUndefined();
    await act(async () => arrive(history(THEN, LATER)));
    await settle();
    expect(textOf(host, STRIP)).toContain("Birch Lake Magpies");
    await close();
  });

  it("says it once a fuller history arrives, when the server was still fetching it", async () => {
    let arrive: (body: unknown) => void = () => {};
    const thin = { ...history([], []), venue_history: { fill: "requested" } };
    served = {
      market: market(LATER),
      history: () => (historyCalls.length === 1 ? thin : new Promise((resolve) => { arrive = resolve; })),
    };
    const { host, close } = await open();
    expect(historyCalls).toEqual([168, 168]);
    expect(textOf(host, STRIP)).toBeUndefined();
    await act(async () => arrive(history(THEN, LATER)));
    await settle();
    expect(textOf(host, STRIP)).toContain("Birch Lake Magpies");
    await close();
  });

  it("keeps what it says when that second answer cannot be read", async () => {
    let arrive: (body: unknown) => void = () => {};
    const first = { ...history(THEN, LATER), venue_history: { fill: "requested" } };
    served = {
      market: market(LATER),
      history: () => (historyCalls.length === 1 ? first : new Promise((resolve) => { arrive = resolve; })),
    };
    const { host, close } = await open();
    const before = textOf(host, STRIP);
    expect(before).toContain("Birch Lake Magpies");
    await act(async () => arrive({ outcomes: [{ outcome_id: 6, name: "Birch Lake Magpies" }] }));
    await settle();
    expect(textOf(host, STRIP)).toBe(before);
    await close();
  });

  it("starts again on another market, whatever range the chart was left on", async () => {
    served = { market: market(LATER), history: (hours) => history(THEN, LATER, hours) };
    const { host, goTo, close } = await open();
    await tap(host, "1M");
    expect(textOf(host, STRIP)).toContain("Birch Lake Magpies");

    const then = [0.3, 0.2, 0.15, 0.12, 0.04, 0.05];
    const later = [0.3, 0.2, 0.15, 0.12, 0.1, 0.05];
    served = { market: { ...market(later), id: 888002 }, history: (hours) => history(then, later, hours) };
    await goTo("888002");
    expect(historyCalls).toEqual([168, 720, 720]);
    expect(textOf(host, STRIP)).toMatch(/Quarry Bells up 6 pts to 10%$/);
    await close();
  });

  it("says it on a link that opens the chart on another range", async () => {
    query = "range=1M";
    served = { market: market(LATER), history: (hours) => history(THEN, LATER, hours) };
    const { host, close } = await open();
    expect(historyCalls).toEqual([720]);
    expect(textOf(host, STRIP)).toContain("Birch Lake Magpies");
    await close();
  });

  it("says nothing when the history cannot be read, even of a change the server dates to the last 24 hours", async () => {
    const change = { probability_change_24h: 0.14, price_changed_at: hoursAgo(3) };
    served = {
      market: market(LATER, { outcomes: LATER.map((p, i) => row(i, p, i === 5 ? change : {})) }),
      history: () => Promise.reject(Object.assign(new Error("timeout"), { status: 504 })),
    };
    const { host, close } = await open();
    expect(host.textContent).toContain("Birch Lake Magpies");
    expect(textOf(host, STRIP)).toBeUndefined();
    await close();
  });

  it("keeps naming the same contender when the reader picks another chart range, and asks for nothing extra", async () => {
    let arrive: (body: unknown) => void = () => {};
    served = {
      market: market(LATER),
      history: (hours) =>
        hours === 168 ? history(THEN, LATER) : new Promise((resolve) => { arrive = resolve; }),
    };
    const { host, close } = await open();
    const before = textOf(host, STRIP);
    expect(before).toContain("Birch Lake Magpies");
    expect(historyCalls).toEqual([168]);

    await tap(host, "1M");
    expect(historyCalls).toEqual([168, 720]);
    expect(textOf(host, STRIP)).toBe(before);

    // A month of daily readings starts from a different number two days ago.
    const month = history(LATER, LATER, 720);
    await act(async () => arrive(month));
    await settle();
    expect(textOf(host, STRIP)).toBe(before);
    expect(historyCalls).toEqual([168, 720]);
    await close();
  });
});
