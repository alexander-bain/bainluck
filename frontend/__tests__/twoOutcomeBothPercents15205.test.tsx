/**
 * Class guard for #15205 (Decision 659 website half):
 * Every card or row with two outcomes prints BOTH percentages, each beside its
 * outcome, and preserves served rendered_percent values without re-rounding.
 */

import "./helpers/minimalDom";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import type {
  FeedFuturesData,
  FeedItem,
  FuturesFamily,
  FuturesMarket,
  FuturesOutcome,
} from "@/lib/types";
import type { LeagueMarket, LeagueMarketOutcome, PoliticsMarketRow } from "@/lib/api";
import type { LeagueBinary } from "@/lib/leagueCards";
import { twoOutcomePair } from "@/lib/twoOutcomeDisplay";

jest.mock("next/navigation", () => ({
  __esModule: true,
  useRouter: () => ({
    push: jest.fn(),
    replace: jest.fn(),
    prefetch: jest.fn(),
  }),
  usePathname: () => "/discover",
}));

jest.mock("next/link", () => {
  const ReactLib = require("react");
  return {
    __esModule: true,
    default: ({
      href,
      children,
      ...rest
    }: {
      href: string;
      children: React.ReactNode;
      [k: string]: unknown;
    }) => ReactLib.createElement("a", { href, ...rest }, children),
  };
});

jest.mock("next/image", () => {
  const ReactLib = require("react");
  return {
    __esModule: true,
    default: ({ alt }: { alt: string }) => ReactLib.createElement("img", { alt }),
  };
});

jest.mock("@/lib/analytics", () => ({
  __esModule: true,
  trackEvent: jest.fn(),
}));

jest.mock("@/components/Analytics", () => ({
  __esModule: true,
  useAnalyticsContext: () => ({ track: () => {} }),
}));

import { FuturesCard, FuturesCompactRow } from "@/components/discover/FuturesCard";
import FeedCard from "@/components/FeedCard";
import SearchFamilyCard from "@/components/SearchFamilyCard";
import LeagueBinaryBoard from "@/components/LeagueBinaryBoard";
import LeagueMarketSection from "@/components/LeagueMarketSection";
import { SideMarketCard } from "@/components/politics/SideMarketCard";

function makeFeedOutcome(
  id: number,
  name: string,
  probability: number,
  rank: number,
  rendered_percent?: number | null,
) {
  return {
    id,
    name,
    probability,
    rendered_percent: rendered_percent ?? null,
    rank,
    movement: null,
  };
}

function makeFeedFuturesData(
  overrides: Partial<FeedFuturesData> = {},
): FeedFuturesData {
  return {
    id: 9901,
    name: "Will Apex Robotics launch HomeBot?",
    category: "Tech",
    outcome_count: 2,
    total_volume: 120000,
    resolution_date: null,
    status: "open",
    winner: null,
    image_url: null,
    llm_sport_category: null,
    top_outcomes: [
      makeFeedOutcome(1, "Yes", 0.614, 1, 61),
      makeFeedOutcome(2, "No", 0.386, 2, 39),
    ],
    ...overrides,
  } as FeedFuturesData;
}

function makeFeedFuturesItem(
  dataOverrides: Partial<FeedFuturesData> = {},
  itemOverrides: Partial<FeedItem> = {},
): FeedItem {
  const data = makeFeedFuturesData(dataOverrides);
  return {
    type: "futures",
    score: 80,
    reason: "Tech launch forecast",
    category_tag: "tech",
    data,
    ...itemOverrides,
  } as FeedItem;
}

function makeFuturesOutcome(
  id: number,
  name: string,
  probability: number,
  rank: number,
): FuturesOutcome {
  return {
    id,
    name,
    probability,
    american_odds: null,
    rank,
    rank_change_24h: null,
    probability_change_24h: null,
    movement: null,
    opening_probability: null,
    opening_american_odds: null,
    is_winner: null,
    resolution_source: null,
    last_updated: null,
  };
}

function makeLeagueOutcome(
  id: number,
  name: string,
  probability: number,
  rank: number,
): LeagueMarketOutcome {
  return {
    id,
    name,
    probability,
    opening_probability: null,
    rank,
    movement_24h: null,
    team_id: null,
  };
}

function stripTags(html: string): string {
  return html.replace(/<[^>]+>/g, " ").replace(/\s+/g, " ").trim();
}

describe("Decision 659 (#15205) — every two-outcome card prints both percentages beside each outcome", () => {
  test("twoOutcomePair preserves served rendered_percent without re-rounding", () => {
    const pair = twoOutcomePair([
      { name: "Option A", probability: 0.664, rendered_percent: 67 },
      { name: "Option B", probability: 0.336, rendered_percent: 33 },
    ]);
    expect(pair).not.toBeNull();
    expect(pair?.[0].name).toBe("Option A");
    expect(pair?.[0].percentText).toBe("67%");
    expect(pair?.[1].name).toBe("Option B");
    expect(pair?.[1].percentText).toBe("33%");
  });

  test("1. Discover FuturesCard (no photo) prints both outcomes and percentages", () => {
    const item = makeFeedFuturesItem();
    const data = item.data as FeedFuturesData;
    const html = renderToStaticMarkup(
      React.createElement(FuturesCard, {
        item,
        data,
        liked: false,
        setLiked: () => {},
        trending: false,
      }),
    );
    const text = stripTags(html);
    expect(text).toContain("Yes 61%");
    expect(text).toContain("No 39%");
  });

  test("2. Discover FuturesCard (with photo / Variant A hero) prints both outcomes and percentages", () => {
    const item = makeFeedFuturesItem({
      id: 9902,
      name: "Will Harbor Solar reach 500 MW in Q3?",
      image_url: "https://images.pexels.com/photos/12345/pexels-photo-12345.jpeg",
      top_outcomes: [
        makeFeedOutcome(11, "Yes", 0.584, 1, 58),
        makeFeedOutcome(12, "No", 0.416, 2, 42),
      ],
    });
    const data = item.data as FeedFuturesData;
    const html = renderToStaticMarkup(
      React.createElement(FuturesCard, {
        item,
        data,
        liked: false,
        setLiked: () => {},
        trending: false,
      }),
    );
    const text = stripTags(html);
    expect(text).toContain("Yes 58%");
    expect(text).toContain("No 42%");
  });

  test("3. FeedCard preserves both outcomes and percentages on two-outcome cards", () => {
    const item = makeFeedFuturesItem({
      top_outcomes: [
        makeFeedOutcome(21, "North", 0.64, 1, 64),
        makeFeedOutcome(22, "South", 0.36, 2, 36),
      ],
    });
    const html = renderToStaticMarkup(React.createElement(FeedCard, { item }));
    const text = stripTags(html);
    expect(text).toContain("North");
    expect(text).toContain("64%");
    expect(text).toContain("South");
    expect(text).toContain("36%");
  });

  test("4. Discover FuturesCompactRow prints both outcomes and percentages", () => {
    const item = makeFeedFuturesItem({
      id: 9903,
      name: "Will Nimbus Rail finish Tunnel B on time?",
      top_outcomes: [
        makeFeedOutcome(31, "Yes", 0.64, 1, 64),
        makeFeedOutcome(32, "No", 0.36, 2, 36),
      ],
    });
    const data = item.data as FeedFuturesData;
    const html = renderToStaticMarkup(
      React.createElement(FuturesCompactRow, { item, data }),
    );
    const text = stripTags(html);
    expect(html).toContain('data-testid="compact-row-two-outcome"');
    expect(text).toContain("Yes 64%");
    expect(text).toContain("No 36%");
  });

  test("5. SearchFamilyCard prints both outcomes and percentages for binary and spread rows", () => {
    const makeMarket = (
      id: number,
      name: string,
      o0: { id: number; name: string; probability: number },
      o1: { id: number; name: string; probability: number },
    ): FuturesMarket => ({
      id,
      name,
      description: null,
      sport: null,
      sport_name: null,
      category: "Sports",
      llm_sport_category: "sports",
      outcome_count: 2,
      status: "open",
      source: null,
      external_id: null,
      mutually_exclusive: true,
      commence_time: null,
      resolution_date: null,
      created_at: null,
      updated_at: null,
      top_outcomes: [
        makeFuturesOutcome(o0.id, o0.name, o0.probability, 1),
        makeFuturesOutcome(o1.id, o1.name, o1.probability, 2),
      ],
    });

    const family: FuturesFamily = {
      family_key: "fam-9904",
      label: "Apex City vs Harbor Town",
      more_count: 0,
      member_count: 1,
      headline: makeMarket(
        9904,
        "Will Apex City win the opener?",
        { id: 41, name: "Yes", probability: 0.72 },
        { id: 42, name: "No", probability: 0.28 },
      ),
      members: [
        makeMarket(
          9905,
          "Spread: Harbor Town (-1.5)",
          { id: 43, name: "Harbor Town", probability: 0.54 },
          { id: 44, name: "Apex City", probability: 0.46 },
        ),
      ],
    };

    const html = renderToStaticMarkup(
      React.createElement(SearchFamilyCard, { family }),
    );
    const text = stripTags(html);
    expect(html).toContain('data-testid="search-answer-two-outcome"');
    expect(text).toContain("Yes 72%");
    expect(text).toContain("No 28%");
    expect(text).toContain("Harbor Town -1.5 54%");
    expect(text).toContain("Apex City +1.5 46%");
  });

  test("6. LeagueBinaryBoard and LeagueMarketSection print both Yes and No percentages", () => {
    const market: LeagueMarket = {
      id: 9906,
      name: "Will Riverdogs make playoffs?",
      source: "kalshi",
      market_tier: 3,
      category: "Sports",
      section: "props",
      canonical_market_key: null,
      outcome_count: 2,
      resolution_date: null,
      top_outcomes: [
        makeLeagueOutcome(51, "No", 0.38, 2),
        makeLeagueOutcome(52, "Yes", 0.62, 1),
      ],
    };
    const binary: LeagueBinary = {
      market,
      answer: { probability: 0.62, movement: null },
    };

    const boardText = stripTags(
      renderToStaticMarkup(
        React.createElement(LeagueBinaryBoard, { binaries: [binary] }),
      ),
    );
    expect(boardText).toContain("Yes 62%");
    expect(boardText).toContain("No 38%");
    expect(boardText).not.toContain("chance of yes");

    const sectionText = stripTags(
      renderToStaticMarkup(
        React.createElement(LeagueMarketSection, {
          sectionKey: "props",
          label: "Props",
          markets: [market],
        }),
      ),
    );
    expect(sectionText).toContain("Yes 62%");
    expect(sectionText).toContain("No 38%");
    expect(sectionText).not.toContain("chance of yes");
  });

  test("7. Politics SideMarketCard prints both percentages for two-outcome markets", () => {
    const market: PoliticsMarketRow = {
      market_id: 9907,
      q: "Will budget measure B pass before June?",
      prob: 71,
      src: "kalshi",
      outcome_count: 2,
      top_outcomes: [
        { name: "Yes", prob: 71 },
        { name: "No", prob: 29 },
      ],
    };

    const text = stripTags(
      renderToStaticMarkup(React.createElement(SideMarketCard, { market })),
    );
    expect(text).toContain("Yes 71%");
    expect(text).toContain("No 29%");
  });

  test("twoOutcomePair refuses truncated multi-outcome markets, independent prices, threshold ladders, and non-complement sums", () => {
    expect(
      twoOutcomePair(
        [
          { name: "October 31", probability: 0.635 },
          { name: "September 30", probability: 0.285 },
        ],
        null,
        { outcomeCount: 5 },
      ),
    ).toBeNull();

    expect(
      twoOutcomePair(
        [
          { name: "Yes", probability: 0.52 },
          { name: "No", probability: 0.48 },
        ],
        null,
        { outcomePricesAreIndependent: true },
      ),
    ).toBeNull();

    expect(
      twoOutcomePair(
        [
          { name: "Yes", probability: 0.52 },
          { name: "No", probability: 0.48 },
        ],
        null,
        { isThresholdLadder: true },
      ),
    ).toBeNull();

    expect(
      twoOutcomePair([
        { name: "December 31", probability: 0.935 },
        { name: "October 31", probability: 0.63 },
      ]),
    ).toBeNull();

    expect(
      twoOutcomePair([
        { name: "October 31", probability: 0.67 },
        { name: "September 30", probability: 0.27 },
      ]),
    ).toBeNull();
  });
});
