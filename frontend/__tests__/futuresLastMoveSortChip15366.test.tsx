/**
 * #15366 row 3: the table offered a "Last move" sort when no row showed a move.
 */
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

let search = "";

jest.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(search),
  useRouter: () => ({ replace: () => {}, push: () => {} }),
}));

let ACTIVE_MARKET: unknown = null;

jest.mock("swr", () => ({
  __esModule: true,
  default: (key: unknown) => {
    if (key == null) return { data: undefined, error: null, isLoading: false };
    const tag = Array.isArray(key) ? key[0] : key;
    if (tag === "futures-market") {
      return { data: ACTIVE_MARKET, error: null, isLoading: false, mutate: () => {} };
    }
    return { data: undefined, error: null, isLoading: false, mutate: () => {} };
  },
}));

jest.mock("@/hooks", () => ({
  usePageTracking: () => {},
  useScrollDepth: () => {},
  useEngagementTime: () => {},
  usePinnedFutures: () => ({ isPinned: () => false, togglePin: () => {}, isMaxReached: false }),
}));

jest.mock("@/components/Analytics", () => ({
  useAnalyticsContext: () => ({ track: () => {} }),
}));

import FuturesDetailPage from "../app/futures/[id]/page";

const SORT_CONTROLS = 'data-testid="futures-sort-controls"';

/** A field board; `moves[i]` is row i's last move, rows ranked by price. */
function board(moves: Array<number | null>, status = "open") {
  return {
    id: 20569231,
    name: "Example Title Winner",
    status,
    source: "kalshi",
    category: "championship",
    llm_sport_category: "mma",
    market_type: "field",
    mutually_exclusive: true,
    outcome_count: moves.length,
    bookmakers: ["kalshi"],
    updated_at: "2026-09-09T21:47:54Z",
    outcomes: moves.map((move, i) => ({
      id: 100 + i,
      name: `Contender ${i}`,
      probability: 0.5 - i * 0.01,
      rank: i + 1,
      opening_probability: null,
      probability_change_24h: move,
      is_winner: null,
      last_updated: "2026-09-09T21:47:54Z",
    })),
  };
}

function render(market: unknown): string {
  ACTIVE_MARKET = market;
  return renderToStaticMarkup(<FuturesDetailPage params={{ id: "20569231" }} />);
}

function sortControls(html: string): string {
  const at = html.indexOf(SORT_CONTROLS);
  expect(at).toBeGreaterThan(-1);
  return html.slice(at, html.indexOf("</div>", at));
}

describe("#15366: the Last move sort is offered only when a row shows a move", () => {
  it.each([
    ["no row has a move", board([null, null, null])],
    ["every move rounds to nothing", board([0, 0, 0])],
    ["the market is settled", board([0.05, -0.05, null], "resolved")],
  ])("is absent when %s", (_label, market) => {
    const controls = sortControls(render(market));
    expect(controls).toContain("Probability");
    expect(controls).toContain("Name");
    expect(controls).not.toContain("Last move");
  });

  it("is present when one row has a move", () => {
    expect(sortControls(render(board([null, 0.05, null])))).toContain("Last move");
  });

  it("is present when the only move is behind Show more", () => {
    const moves: Array<number | null> = Array(30).fill(null);
    moves[29] = 0.05;
    expect(sortControls(render(board(moves)))).toContain("Last move");
  });
});
