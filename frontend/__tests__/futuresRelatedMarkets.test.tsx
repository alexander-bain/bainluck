/**
 * "Related Markets" on a futures page: the other open markets about the same top
 * contenders, most closely related first.
 *
 * The server picks and orders them (`backend/tests/test_futures_related_boards.py`);
 * this file is the section and the page around it. Every name and price here is made
 * up, and the clock is pinned to NOW.
 */
import "./helpers/minimalDom";
import React, { act } from "react";
import { createRoot } from "react-dom/client";
import { renderToStaticMarkup } from "react-dom/server";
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
jest.mock("@/components/FuturesChart", () => ({ __esModule: true, FuturesChart: () => null }));

let served: { market: Record<string, unknown>; related: Record<string, unknown> };
jest.mock("@/lib/api", () => ({
  ...jest.requireActual("@/lib/api"),
  fetchFuturesMarket: jest.fn(async () => served.market),
  fetchFuturesHistory: jest.fn(async () => ({ market_id: 888001, hours: 168, outcomes: [] })),
  fetchRelatedEvents: jest.fn(async () => served.related),
}));

import FuturesDetailPage from "../app/futures/[id]/page";
import { RelatedMarkets } from "@/components/futures/RelatedBoardLine";
import type { RelatedBoard } from "@/lib/types";

const NOW = Date.parse("2020-02-15T12:00:00Z");
const TITLE = "Harbor League Champion";
const CLUBS = ["Harbor Lanterns", "Ridge Foxes", "Dune Runners", "Pine Otters", "Quarry Bells"];
const PRICES = [0.36, 0.24, 0.18, 0.12, 0.1];

const shares = (...places: number[]) =>
  places.map((place) => ({ outcome_id: place, name: CLUBS[place - 1] }));
const WEST: RelatedBoard = { id: 888102, name: "West Division Winner", shared: shares(1, 3) };
const RECORD: RelatedBoard = { id: 888101, name: "Best Regular Season Record", shared: shares(2) };

type El = HTMLElement & { [k: string]: unknown };
const descendants = (node: El): El[] => [
  node,
  ...Array.from(node.childNodes).flatMap((n) => descendants(n as El)),
];

describe("the section", () => {
  const section = (boards: RelatedBoard[] | undefined) =>
    renderToStaticMarkup(
      <RelatedMarkets
        boards={boards}
        outcomes={CLUBS.map((name, i) => ({ id: i + 1, name }))}
        marketName={TITLE}
      />,
    );
  const text = (html: string) => html.replace(/<[^>]+>/g, "|").replace(/\|+/g, "|");

  it("links each market to its own page in the order served, over the contenders it shares", () => {
    const html = section([WEST, RECORD]);
    expect([...html.matchAll(/href="([^"]+)"/g)].map((m) => m[1])).toEqual([
      "/futures/888102",
      "/futures/888101",
    ]);
    expect(text(html)).toContain("|West Division Winner|Harbor Lanterns, Dune Runners|");
    expect(text(html)).toContain("|Best Regular Season Record|Ridge Foxes|");
  });

  it("names three contenders and counts the others", () => {
    const four = { ...WEST, shared: shares(1, 2, 3, 4) };
    const five = { ...WEST, shared: shares(1, 2, 3, 4, 5) };
    expect(text(section([four]))).toContain("|Harbor Lanterns, Ridge Foxes, Dune Runners and 1 more|");
    expect(text(section([five]))).toContain("|Harbor Lanterns, Ridge Foxes, Dune Runners and 2 more|");
  });

  it("calls a contender what this page calls it, whatever the other market's name for it", () => {
    const board = { ...WEST, shared: [{ outcome_id: 1, name: "The Lanterns" }] };
    expect(text(section([board]))).toContain("|West Division Winner|Harbor Lanterns|");
  });

  it("uses the name it was served for a contender this page does not list", () => {
    const board = { ...WEST, shared: [{ outcome_id: 99, name: "Fen Badgers" }] };
    expect(text(section([board]))).toContain("|West Division Winner|Fen Badgers|");
  });

  it("prints no number, because another market's numbers stay on its own page", () => {
    expect(text(section([WEST, RECORD]))).not.toMatch(/\d/);
  });

  it("draws nothing when there is no related market", () => {
    expect(section([])).toBe("");
    expect(section(undefined)).toBe("");
  });
});

const market = (extra: Record<string, unknown> = {}) => ({
  id: 888001,
  name: TITLE,
  status: "open",
  market_type: "field",
  mutually_exclusive: true,
  source: "kalshi",
  created_at: "2019-11-01T00:00:00Z",
  updated_at: "2020-02-15T11:50:00Z",
  outcomes: PRICES.map((probability, i) => ({
    id: i + 1,
    // The venue repeats the title on its first row, and the standings do not.
    name: i === 0 ? `${TITLE}: ${CLUBS[0]}` : CLUBS[i],
    probability,
    rank: i + 1,
    rank_change_24h: null,
    probability_change_24h: null,
    is_winner: false,
    resolution_source: null,
    last_updated: "2020-02-15T11:50:00Z",
  })),
  ...extra,
});

const GAME = {
  event_id: 501,
  home_team: CLUBS[0],
  away_team: CLUBS[1],
  commence_time: "2020-02-16T12:00:00Z",
  status: "scheduled",
  sport: "harbor_league",
  home_score: null,
  away_score: null,
  undecided: true,
  linked_teams: [],
};

/** Opens the real page and returns its related markets, in order, and its text. */
async function open(related: Record<string, unknown>, page = market()) {
  served = { market: page, related };
  const host = document.createElement("div") as unknown as El;
  const root = createRoot(host as unknown as Element);
  await act(async () => {
    root.render(
      <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
        <FuturesDetailPage params={{ id: "888001" }} />
      </SWRConfig>,
    );
    await new Promise<void>((r) => setTimeout(r, 25));
  });
  const rows = descendants(host).filter((n) => String(n["href"] ?? "").startsWith("/futures/8881"));
  const result = { rows: rows.map((n) => n.textContent ?? ""), text: host.textContent ?? "" };
  await act(async () => root.unmount());
  return result;
}

describe("the page", () => {
  beforeEach(() => {
    jest.useFakeTimers({
      now: NOW,
      doNotFake: [
        "setTimeout", "clearTimeout", "setInterval", "clearInterval", "setImmediate", "clearImmediate",
        "nextTick", "queueMicrotask", "performance", "hrtime",
      ],
    });
  });
  afterEach(() => jest.useRealTimers());

  it("lists them between the standings and the week's games, naming contenders as the standings do", async () => {
    const west = { ...WEST, shared: [{ outcome_id: 1, name: `${TITLE}: ${CLUBS[0]}` }, { outcome_id: 3, name: "The Runners" }] };
    const { rows, text } = await open({ events: [GAME], related_boards: [west, RECORD] });
    expect(rows).toEqual([
      "West Division WinnerHarbor Lanterns, Dune Runners",
      "Best Regular Season RecordRidge Foxes",
    ]);
    const places = ["Quarry Bells", "Related Markets", "Games This Week"].map((w) => text.indexOf(w));
    expect(places).not.toContain(-1);
    expect(places).toEqual([...places].sort((a, b) => a - b));
  });

  it("lists them in a week with no games", async () => {
    const { rows, text } = await open({ events: [], related_boards: [RECORD] });
    expect(text).not.toContain("Games This Week");
    expect(rows).toEqual(["Best Regular Season RecordRidge Foxes"]);
  });

  it.each([
    ["has settled", { status: "resolved" }],
    ["was withdrawn", { status: "withdrawn" }],
  ])("lists none on a market that %s while the page was open", async (_, extra) => {
    const { rows, text } = await open({ events: [], related_boards: [WEST] }, market(extra));
    expect(text).toContain("Harbor Lanterns");
    expect(rows).toEqual([]);
    expect(text).not.toContain("Related Markets");
  });

  it.each([
    ["an older server", { events: [GAME] }],
    ["a market with none", { events: [GAME], related_boards: [] }],
  ])("has no trace of the section with %s", async (_, related) => {
    const { text } = await open(related);
    expect(text).toContain("Games This Week");
    expect(text).not.toContain("Related Markets");
  });
});
