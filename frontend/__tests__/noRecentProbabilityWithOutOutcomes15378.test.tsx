/**
 * #15378 Fault 3: when an open field has contenders still in play with no
 * recent probability alongside options already settled as out, the page must
 * say "No recent probability" first, list the options still in play by name,
 * and fold the settled losers as "<N> are out". It must never print a settled
 * loser as "0%" ahead of the live contenders.
 */
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

let SEARCH = "";

jest.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(SEARCH),
  useRouter: () => ({ replace: () => {}, push: () => {} }),
}));

let ACTIVE_MARKET: unknown = null;
let ACTIVE_HISTORY: unknown = undefined;

jest.mock("swr", () => ({
  __esModule: true,
  default: (key: unknown) => {
    if (key == null) return { data: undefined, error: null, isLoading: false };
    const tag = Array.isArray(key) ? key[0] : key;
    if (tag === "futures-market") {
      // eslint-disable-next-line @typescript-eslint/no-explicit-any
      return { data: ACTIVE_MARKET as any, error: null, isLoading: false, mutate: () => {} };
    }
    if (tag === "futures-history") {
      return { data: ACTIVE_HISTORY, error: null, isLoading: false, mutate: () => {} };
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

const PRIOR_READING_ISO = new Date(Date.now() - 26 * 24 * 60 * 60 * 1000).toISOString();

function renderPage(market: unknown, query = "", history: unknown = undefined): string {
  ACTIVE_MARKET = market;
  ACTIVE_HISTORY = history;
  SEARCH = query;
  return renderToStaticMarkup(<FuturesDetailPage params={{ id: "99915378" }} />);
}

function makeOutcome(
  id: number,
  name: string,
  rank: number,
  options: {
    probability?: number | null;
    is_winner?: boolean | null;
    resolution_source?: string | null;
  } = {},
) {
  return {
    id,
    name,
    probability: options.probability ?? null,
    american_odds: null,
    rank,
    rank_change_24h: null,
    probability_change_24h: null,
    opening_probability: null,
    opening_american_odds: null,
    is_winner: options.is_winner ?? null,
    resolution_source: options.resolution_source ?? null,
    last_updated: PRIOR_READING_ISO,
  };
}

function makeFourInPlaySixOutMarket(overrides: Record<string, unknown> = {}) {
  return {
    id: 99915378,
    name: "Best Original Song at the Harbor Film Awards?",
    description: null,
    sport: null,
    sport_name: "Entertainment",
    category: "entertainment",
    llm_sport_category: "entertainment",
    status: "open",
    source: "polymarket",
    external_id: "best-original-song-harbor",
    market_type: "field",
    mutually_exclusive: true,
    commence_time: null,
    resolution_date: null,
    outcome_count: 10,
    prices_withheld: 8,
    outcomes: [
      makeOutcome(1, "Harbor Song", 1),
      makeOutcome(2, "Cedar Waltz", 2),
      makeOutcome(3, "Copper Reel", 3, { probability: 0.0, is_winner: false, resolution_source: "api_settlement" }),
      makeOutcome(4, "Silver Echo", 4, { probability: null, is_winner: false, resolution_source: "api_settlement" }),
      makeOutcome(5, "Salt Marsh", 5, { probability: null, is_winner: false, resolution_source: "api_settlement" }),
      makeOutcome(6, "Pine Chorus", 6, { probability: null, is_winner: false, resolution_source: "api_settlement" }),
      makeOutcome(7, "Dusk Suite", 7, { probability: null, is_winner: false, resolution_source: "api_settlement" }),
      makeOutcome(8, "North Pier Ballad", 8),
      makeOutcome(9, "Lantern Hymn", 9),
      makeOutcome(10, "Tide Chant", 10, { probability: 0.0, is_winner: false, resolution_source: "api_settlement" }),
    ],
    ...overrides,
  };
}

describe("#15378 Fault 3: no recent probability with settled out outcomes", () => {
  it("leads with No recent probability, lists in-play options, and folds settled losers under '6 are out'", () => {
    const html = renderPage(makeFourInPlaySixOutMarket());

    const noProbIndex = html.indexOf('data-testid="futures-no-recent-probability"');
    const inPlayIndex = html.indexOf('data-testid="futures-in-play-outcomes"');
    const outFoldIndex = html.indexOf('data-testid="futures-out-outcomes"');

    expect(noProbIndex).toBeGreaterThan(-1);
    expect(inPlayIndex).toBeGreaterThan(noProbIndex);
    expect(outFoldIndex).toBeGreaterThan(inPlayIndex);

    const beforeOutFold = html.slice(inPlayIndex, outFoldIndex);
    const insideOutFold = html.slice(outFoldIndex);

    expect(html.slice(noProbIndex, inPlayIndex)).toContain("No recent probability");
    for (const liveName of ["Harbor Song", "Cedar Waltz", "North Pier Ballad", "Lantern Hymn"]) {
      expect(beforeOutFold).toContain(liveName);
      expect(insideOutFold).not.toContain(liveName);
    }

    expect(insideOutFold).toMatch(/<summary[^>]*>6 are out<\/summary>/);
    for (const outName of ["Copper Reel", "Silver Echo", "Salt Marsh", "Pine Chorus", "Dusk Suite", "Tide Chant"]) {
      expect(html.slice(0, outFoldIndex)).not.toContain(outName);
      expect(insideOutFold).toContain(outName);
    }

    expect(html).not.toContain("0%");
    expect(html).not.toContain("others: no recent probability");
    expect(html).not.toContain('data-testid="market-as-of"');
    expect(html).not.toContain('data-testid="futures-sort-controls"');
  });

  it("uses singular '1 is out' when exactly one option is settled out", () => {
    const html = renderPage({
      ...makeFourInPlaySixOutMarket({ outcome_count: 3, prices_withheld: 2 }),
      outcomes: [
        makeOutcome(1, "Harbor Song", 1),
        makeOutcome(2, "Cedar Waltz", 2),
        makeOutcome(3, "Copper Reel", 3, { probability: 0.0, is_winner: false, resolution_source: "api_settlement" }),
      ],
    });

    const outFoldIndex = html.indexOf('data-testid="futures-out-outcomes"');
    expect(outFoldIndex).toBeGreaterThan(-1);
    expect(html.slice(outFoldIndex)).toMatch(/<summary[^>]*>1 is out<\/summary>/);
    expect(html.slice(0, outFoldIndex)).toContain("Harbor Song");
    expect(html.slice(0, outFoldIndex)).toContain("Cedar Waltz");
    expect(html.slice(0, outFoldIndex)).not.toContain("Copper Reel");
  });

  it("renders the same in-play list and '6 are out' fold under ?atlas=1 without showing out rows in Top three contenders", () => {
    const html = renderPage(makeFourInPlaySixOutMarket(), "atlas=1");

    expect(html).not.toContain("Top three contenders");
    expect(html).not.toContain("0%");
    const noProbIndex = html.indexOf('data-testid="futures-no-recent-probability"');
    const inPlayIndex = html.indexOf('data-testid="futures-in-play-outcomes"');
    const outFoldIndex = html.indexOf('data-testid="futures-out-outcomes"');
    expect(noProbIndex).toBeGreaterThan(-1);
    expect(inPlayIndex).toBeGreaterThan(noProbIndex);
    expect(outFoldIndex).toBeGreaterThan(inPlayIndex);
    expect(html.slice(outFoldIndex)).toMatch(/<summary[^>]*>6 are out<\/summary>/);
  });

  it("keeps live priced contenders listed normally when at least one in-play option has a current probability", () => {
    const html = renderPage({
      ...makeFourInPlaySixOutMarket(),
      outcomes: [
        makeOutcome(1, "Harbor Song", 1, { probability: 0.42 }),
        makeOutcome(2, "Cedar Waltz", 2),
        makeOutcome(3, "Copper Reel", 3, { probability: 0.0, is_winner: false, resolution_source: "api_settlement" }),
      ],
    });

    expect(html).not.toContain('data-testid="futures-out-outcomes"');
    expect(html).not.toContain('data-testid="futures-in-play-outcomes"');
    expect(html).toContain('data-testid="futures-sort-controls"');
    expect(html).toContain("Harbor Song");
    expect(html).toContain("42%");
    expect(html).toContain("1 other: no recent probability");
  });
});

/** Past readings for every option, the ones that are out included. */
function historyFor(market: ReturnType<typeof makeFourInPlaySixOutMarket>) {
  return {
    market_id: market.id,
    market_name: market.name,
    hours: 168,
    total_data_points: 60,
    sparse: false,
    outcomes: market.outcomes.map((o) => ({
      outcome_id: o.id,
      name: o.name,
      history: Array.from({ length: 6 }, (_, h) => ({
        timestamp: new Date(Date.UTC(2020, 5, 1, h * 4)).toISOString(),
        probability: 0.02 + o.id / 100,
        american_odds: null,
        bookmaker: "consensus",
      })),
    })),
  };
}

describe("#15378 Fault 4: the chart draws no line for an option that is out", () => {
  // As `fetchFuturesMarket` hands it to the page: a row the server calls out has no number.
  function marketAsFetched(overrides: Record<string, unknown> = {}) {
    const market = makeFourInPlaySixOutMarket(overrides);
    return {
      ...market,
      outcomes: market.outcomes.map((o) =>
        o.is_winner === false ? { ...o, is_out: true, probability: null } : o,
      ),
    };
  }

  it.each(["", "atlas=1"])("says there is no recent probability where the chart would be (query %p)", (query) => {
    const market = marketAsFetched();
    const html = renderPage(market, query, historyFor(market));

    expect(html).toMatch(/data-testid="futures-trend-no-current-prices"[^>]*>No recent probability\.</);
    expect(html).not.toContain('data-testid="chart-y-label"');
  });

  it("CONTROL: a live option still draws its line under ?atlas=1", () => {
    const market = marketAsFetched();
    market.outcomes[0] = { ...market.outcomes[0], probability: 0.42 };
    const html = renderPage(market, "atlas=1", historyFor(market));

    expect(html).not.toContain('data-testid="futures-trend-no-current-prices"');
    expect(html).toContain('data-testid="chart-y-label"');
  });
});
