/**
 * #13916 — a market that holds no options at all says so, and draws none of the
 * furniture that needs one: no chart card, no sort chips, no missing-number line.
 */
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

let ACTIVE_MARKET: unknown = null;

jest.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(""),
  useRouter: () => ({ replace: () => {}, push: () => {} }),
}));

jest.mock("swr", () => ({
  __esModule: true,
  default: (key: unknown) => {
    const tag = Array.isArray(key) ? key[0] : key;
    return {
      data: tag === "futures-market" ? ACTIVE_MARKET : undefined,
      error: null,
      isLoading: false,
      mutate: () => {},
    };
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
import { NO_OPTIONS_NOTE, NO_PRICED_OUTCOMES_NOTE } from "@/lib/futuresDetailDisplay";

function render(outcomes: unknown[], status = "open"): string {
  ACTIVE_MARKET = {
    id: 1391600,
    name: "Loudest band in June?",
    status,
    source: "kalshi",
    category: "entertainment",
    llm_sport_category: "entertainment",
    market_type: "unshaped",
    mutually_exclusive: true,
    outcome_count: outcomes.length,
    bookmakers: [],
    outcomes,
  };
  return renderToStaticMarkup(<FuturesDetailPage params={{ id: "1391600" }} />);
}

const unpricedRow = {
  id: 1,
  name: "Band One",
  probability: null,
  rank: 1,
  opening_probability: null,
  probability_change_24h: null,
  american_odds: null,
  opening_american_odds: null,
  is_winner: false,
  resolution_source: null,
  last_updated: "2020-06-01T00:00:00+00:00",
};

describe("a market with no options (#13916)", () => {
  it.each(["open", "resolved", "withdrawn"])("says so once, %s", (status) => {
    const html = render([], status);
    expect(html.split(NO_OPTIONS_NOTE)).toHaveLength(2);
    expect(html).not.toContain(NO_PRICED_OUTCOMES_NOTE);
    expect(html).not.toContain('data-testid="futures-sort-controls"');
    expect(html).not.toContain("Probability Trend");
    expect(html).not.toContain('data-testid="atlas-no-recent-price"');
    expect(html).toContain("Loudest band in June?");
  });

  it("does not say it when the options are there and only the numbers are missing", () => {
    const html = render([unpricedRow]);
    expect(html).not.toContain(NO_OPTIONS_NOTE);
    expect(html).toContain("Probability Trend");
  });
});
