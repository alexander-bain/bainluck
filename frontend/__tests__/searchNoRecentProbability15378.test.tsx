/**
 * #15378 Fault 2 — Website search rows (FuturesCard + SearchFamilyCard) show
 * "No recent probability" when an open market has withheld prices and no
 * live outcomes to print, rather than "No outcomes available" or "N outcomes".
 */

import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

import FuturesCard from "@/components/FuturesCard";
import SearchFamilyCard from "@/components/SearchFamilyCard";
import type { FuturesFamily, FuturesMarket } from "@/lib/types";

function makeNoRecentMarket(overrides: Partial<FuturesMarket> = {}): FuturesMarket {
  return {
    id: 990001,
    name: "Harbor Awards Song of the Year",
    description: null,
    sport: null,
    sport_name: null,
    category: "entertainment",
    llm_sport_category: "entertainment",
    market_tier: 3,
    market_type: "field",
    status: "open",
    source: "kalshi",
    external_id: null,
    mutually_exclusive: true,
    commence_time: null,
    resolution_date: null,
    top_outcomes: [],
    outcome_count: 10,
    created_at: null,
    updated_at: "2026-12-08T12:00:00Z",
    prices_withheld: 4,
    no_recent_probability: true,
    ...overrides,
  };
}

describe("#15378 Fault 2: search rows with no recent probability", () => {
  it('FuturesCard renders "No recent probability" instead of "No outcomes available"', () => {
    const html = renderToStaticMarkup(
      <FuturesCard market={makeNoRecentMarket()} />,
    );
    expect(html).toContain("No recent probability");
    expect(html).not.toContain("No outcomes available");
  });

  it('FuturesCard keeps "No outcomes available" when outcomes are genuinely absent', () => {
    const html = renderToStaticMarkup(
      <FuturesCard
        market={makeNoRecentMarket({
          outcome_count: 0,
          prices_withheld: 0,
          no_recent_probability: false,
        })}
      />,
    );
    expect(html).toContain("No outcomes available");
    expect(html).not.toContain("No recent probability");
  });

  it('SearchFamilyCard renders "No recent probability" instead of "10 outcomes"', () => {
    const market = makeNoRecentMarket();
    const family: FuturesFamily = {
      family_key: "harbor-awards-song",
      label: "Harbor Awards",
      headline: market,
      members: [],
      more_count: 0,
      member_count: 1,
    };
    const html = renderToStaticMarkup(<SearchFamilyCard family={family} />);
    expect(html).toContain("No recent probability");
    expect(html).not.toContain("10 outcomes");
  });
});
