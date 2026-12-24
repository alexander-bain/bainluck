/**
 * #14707: one outcome, one whole number, wherever a reader meets it.
 *
 * The server decides the whole percent (`rendered_percent`), because a full field
 * has to total 100. A screen that rounds the raw value for itself can land one
 * point away: 0.195 is served as 19 here and rounds to 20. The first half walks
 * one market through the card, the search row, its page, the words of its link
 * and the link's picture.
 *
 * The second half is a live game. Its page prints the blend (`hero_probability`);
 * the words and the picture of a shared link read `current_odds`, an older
 * capture of the same game, so the link promised one number and opened another.
 */
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

const mockPictures: React.ReactElement[] = [];
jest.mock("next/og", () => ({
  __esModule: true,
  ImageResponse: class {
    constructor(element: React.ReactElement) {
      mockPictures.push(element);
    }
  },
}));
jest.mock("next/navigation", () => ({
  __esModule: true,
  useSearchParams: () => new URLSearchParams(""),
  useRouter: () => ({ replace: () => {}, push: () => {}, prefetch: () => {} }),
  usePathname: () => "/",
}));
jest.mock("next/link", () => ({
  __esModule: true,
  default: ({ href, children, ...rest }: { href: string; children: React.ReactNode }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));
jest.mock("@/components/Analytics", () => ({
  __esModule: true,
  useAnalyticsContext: () => ({ track: () => {} }),
}));
jest.mock("@/hooks", () => ({
  usePageTracking: () => {},
  useScrollDepth: () => {},
  useEngagementTime: () => {},
  usePinnedFutures: () => ({ isPinned: () => false, togglePin: () => {}, isMaxReached: false }),
}));
let mockMarket: unknown = null;
let mockGroup: unknown = null;
jest.mock("swr", () => ({
  __esModule: true,
  default: (key: unknown) => {
    const tag = Array.isArray(key) ? key[0] : key;
    return {
      data: tag === "futures-market" ? mockMarket : tag === "futures-group" ? mockGroup : undefined,
      error: null,
      isLoading: false,
      mutate: () => {},
    };
  },
}));

import FeedCard from "@/components/FeedCard";
import { FuturesCard as DiscoverFuturesCard } from "@/components/discover/FuturesCard";
import FuturesDetailPage from "@/app/futures/[id]/page";
import { generateMetadata as futuresWords } from "@/app/futures/[id]/layout";
import FuturesPicture from "@/app/futures/[id]/opengraph-image";
import EventPicture from "@/app/events/[id]/opengraph-image";
import { buildEventShareCopy, shareForecastPercents, shareWinChance } from "@/lib/eventShareMeta";
import { resolveProbability } from "@/lib/eventKeyStats";
import { futuresAnswer, outcomePercent } from "@/lib/searchSuggestionDisplay";
import type { TypeaheadSuggestion } from "@/lib/api";
import type { EventDetailResponse, FeedFuturesData, FeedItem } from "@/lib/types";

const visible = (html: string) =>
  html.replace(/<[^>]+>/g, " ").replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/\s+/g, " ").trim();
const serve = (body: unknown) => {
  global.fetch = jest.fn().mockResolvedValue({ ok: true, status: 200, json: async () => body }) as unknown as typeof fetch;
};
const picture = async (draw: () => Promise<unknown>) => {
  mockPictures.length = 0;
  await draw();
  expect(mockPictures).toHaveLength(1);
  return visible(renderToStaticMarkup(mockPictures[0]));
};

/** Raw value on a rounding edge; the server's whole number is the other side of it. */
const FIELD = [
  { id: 11, name: "Riverton", probability: 0.195, rendered_percent: 19 },
  { id: 12, name: "Lakeside", probability: 0.155, rendered_percent: 16 },
  { id: 13, name: "Hillview", probability: 0.145, rendered_percent: 14 },
  { id: 14, name: "Marlow", probability: 0.505, rendered_percent: 51 },
].sort((a, b) => b.probability - a.probability);
const NAME = "Harbour Cup Winner";

const card = {
  id: 7,
  name: NAME,
  sport: "soccer",
  sport_name: "Soccer",
  llm_sport_category: "soccer",
  source: "kalshi",
  source_count: 1,
  market_tier: 1,
  status: "open",
  resolution_date: "2020-12-01T00:00:00Z",
  outcome_count: 4,
  canonical_market_key: null,
  mutually_exclusive: true,
  full_field_rendered: true,
  top_outcomes: FIELD.map((o, i) => ({ ...o, rank: i + 1, movement: null })),
} as unknown as FeedFuturesData;

const detail = {
  id: 7,
  name: NAME,
  status: "open",
  source: "kalshi",
  sport: "soccer",
  market_tier: 1,
  mutually_exclusive: true,
  outcome_count: 4,
  bookmakers: ["kalshi"],
  prices_withheld: 0,
  resolution_date: "2020-12-01T00:00:00+00:00",
  updated_at: "2020-11-01T00:00:00+00:00",
  outcomes: FIELD.map((o, i) => ({
    ...o,
    rank: i + 1,
    opening_probability: null,
    probability_change_24h: null,
    american_odds: null,
    opening_american_odds: null,
    is_winner: null,
    resolution_source: null,
    last_updated: "2020-11-01T00:00:00+00:00",
  })),
};

/** The served numbers are on the surface, and no self-rounded one is. */
function expectServed(text: string, names = ["Marlow"]) {
  for (const o of FIELD.filter((f) => names.includes(f.name))) {
    expect(text).toContain(`${o.rendered_percent}%`);
  }
  // 0.195 and 0.145 rounded on the spot.
  expect(text).not.toMatch(/\b20%/);
  expect(text).not.toMatch(/\b15%/);
}

describe("#14707: one market, every screen", () => {
  test("the Discover card and the feed card", () => {
    const item = { type: "futures", score: 50, reason: "", headline: null, data: card } as unknown as FeedItem;
    expectServed(visible(renderToStaticMarkup(<FeedCard item={item} />)), ["Marlow", "Riverton"]);
    expectServed(
      visible(renderToStaticMarkup(<DiscoverFuturesCard item={item} data={card} trending={false} liked={false} setLiked={() => {}} />)),
    );
  });

  test("the search row", () => {
    const row = { type: "futures", text: NAME, market_id: 7, top_outcomes: card.top_outcomes } as unknown as TypeaheadSuggestion;
    const answer = futuresAnswer(row)!;
    expect([outcomePercent(answer.leader), outcomePercent(answer.second!)]).toEqual([51, 19]);
  });

  test("its own page", () => {
    mockMarket = detail;
    expectServed(visible(renderToStaticMarkup(<FuturesDetailPage params={{ id: "7" }} />)), [
      "Marlow",
      "Riverton",
      "Lakeside",
      "Hillview",
    ]);
  });

  test("over: the number ladder and the table under it print one result (#14704)", () => {
    const leg = (id: number, name: string, probability: number, is_winner: boolean) => ({
      ...detail.outcomes[0],
      ...{ id, name, probability, is_winner, rendered_percent: null, resolution_source: "api_settlement" },
    });
    const outcomes = [leg(31, "Above 10", 0.74, true), leg(32, "Above 20", 0.31, false)];
    const rung = { threshold_unit: "", threshold_direction: "above" };
    mockMarket = { ...detail, status: "resolved", market_type: "threshold", mutually_exclusive: false, group_id: "boats", outcomes };
    mockGroup = {
      group_id: "boats",
      markets: [],
      threshold_groups: { boats: outcomes.map((o, i) => ({ ...rung, outcome_id: o.id, name: o.name, probability: o.probability, threshold_value: 10 * (i + 1) })) },
    };
    const text = visible(renderToStaticMarkup(<FuturesDetailPage params={{ id: "7" }} />));
    mockGroup = null;
    expect(text).toMatch(/≥ 10 Won 100% Settled ≥ 20 Lost 0% Settled/);
    // The last chances are nowhere on the page.
    expect(text).not.toMatch(/74%|31%/);
  });

  test("the words of its link", async () => {
    serve(detail);
    const words = await futuresWords({ params: Promise.resolve({ id: "7" }) });
    expectServed(`${JSON.stringify(words.title)} ${words.description}`, ["Marlow", "Riverton", "Lakeside"]);
  });

  test("the picture of its link", async () => {
    serve(detail);
    expectServed(await picture(() => FuturesPicture({ params: { id: "7" } } as never)));
  });
});

describe("#14707: a live game's link prints its page's number", () => {
  const live = (extra: Record<string, unknown> = {}) =>
    ({
      id: 9,
      home_team: "Riverton Hawks",
      away_team: "Lakeside Bears",
      sport_key: "basketball_nba",
      sport: "basketball_nba",
      status: "live",
      commence_time: "2020-03-01T20:00:00Z",
      home_score: 80,
      away_score: 71,
      // The page's number, and an older capture of the same game.
      hero_probability: 0.835,
      hero_probability_away: 0.165,
      hero_probability_source: "blend",
      current_odds: {
        captured_at: "2020-03-01T21:00:00Z",
        home_probability: 0.61,
        away_probability: 0.39,
        home_rendered_percent: 61,
        away_rendered_percent: 39,
        bookmaker_count: 4,
      },
      ...extra,
    }) as unknown as EventDetailResponse;
  const hero = (event: EventDetailResponse) => {
    const shown = resolveProbability(event, undefined, null, true, false);
    return [`${shown.awayPct}%`, `${shown.homePct}%`];
  };

  test("the words and the picture both say what the page says", async () => {
    const event = live();
    const [away, home] = hero(event);
    expect([away, home]).not.toEqual(["39%", "61%"]);
    expect(shareForecastPercents(event)).toEqual({ away, home });
    expect(buildEventShareCopy(event, null).description).toContain(home);
    serve(event);
    const drawn = await picture(() => EventPicture({ params: { id: "9" } }));
    expect(drawn).toContain(home);
    expect(drawn).toContain(away);
    expect(drawn).not.toMatch(/61%|39%/);
  });

  test("a sure thing that is still being played is >99% on the picture, never 100%", async () => {
    serve(live({ hero_probability: 0.999, hero_probability_away: 0.001 }));
    const drawn = await picture(() => EventPicture({ params: { id: "9" } }));
    expect(drawn).toContain(">99%");
    expect(drawn).toContain("<1%");
    expect(drawn).not.toMatch(/100%|(^| )0%/);
  });

  test("control: with no blend behind the hero, the link keeps the odds it has", () => {
    for (const source of ["opening", undefined]) {
      expect(shareWinChance(live({ hero_probability_source: source }))).toEqual({
        away: 0.39,
        home: 0.61,
        awayRendered: 39,
        homeRendered: 61,
      });
    }
  });

  test("control: a game that can end level keeps the three numbers served together", () => {
    const chance = shareWinChance(live({ sport_key: "soccer_epl", sport: "soccer_epl" }));
    expect([chance.awayRendered, chance.homeRendered]).toEqual([39, 61]);
  });
});
