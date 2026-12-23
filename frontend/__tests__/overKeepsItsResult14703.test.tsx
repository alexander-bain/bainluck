/**
 * #14703, the other half: what is over keeps its result.
 *
 * "Open is never certain" is a rule about things still open. These blocks stay on
 * the page after the fight, the game or the tournament has ended, and then an
 * exact 0 or 1 is the answer. A winner that reads ">99%" says the opposite of
 * what happened, so each block is told when it is over. Each is drawn twice here
 * with the same made-up numbers: while open, and once over.
 */
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

let mockPayload: unknown;
jest.mock("next/navigation", () => ({
  __esModule: true,
  useRouter: () => ({ push: () => {}, replace: () => {}, prefetch: () => {} }),
  usePathname: () => "/sports",
}));
jest.mock("@/components/Analytics", () => ({ __esModule: true, useAnalyticsContext: () => ({ track: () => {} }) }));
jest.mock("swr", () => ({
  __esModule: true,
  default: () => ({ data: mockPayload, error: undefined, isLoading: false, mutate: () => undefined }),
}));

import FeedCard from "@/components/FeedCard";
import CompactMarketMap from "@/components/event/CompactMarketMap";
import SeasonComparison from "@/components/event/SeasonComparison";
import { OpenRowsContext } from "@/components/event/openRows";
import { GolferRow, GolfOverflowRows } from "@/components/golf/GolferRow";
import MarketMap, { type MarketMapProps } from "@/components/MarketMap";
import RelatedFutures from "@/components/RelatedFutures";
import type { LeagueMarket } from "@/lib/api";
import { dateLadder } from "@/lib/leagueCards";
import type { GolfGolfer, RelatedFuture, RelatedFuturesResponse } from "@/lib/types";

/** Every percent a reader sees, in page order. */
const percents = (element: React.ReactElement): string[] =>
  renderToStaticMarkup(element)
    .replace(/<[^>]+>/g, " ")
    .replace(/&lt;/g, "<")
    .replace(/&gt;/g, ">")
    .match(/[<>]?\d+%/g) ?? [];

const BOUNDS = [">99%", "<1%"];
const RESULTS = ["100%", "0%"];

describe("#14703: a block that outlives its game", () => {
  const future = (over: Partial<RelatedFuture>): RelatedFuture =>
    ({
      market_id: 1,
      market_name: "Harbour League Champion",
      clean_label: "Harbour League Champion",
      display_category: "playoff_path",
      merge_group: "champion",
      playoff_stage: "Championship",
      playoff_stage_type: "championship",
      stage_order: 5,
      market_tier: 1,
      category: "championship",
      source: "kalshi",
      outcome_id: 2,
      outcome_name: "Riverton",
      probability: 1,
      probability_change_24h: null,
      opening_probability: 0.3,
      rank: 1,
      relevance_score: 30,
      relevance_reason: "championship context",
      last_updated: null,
      next_update_expected: "",
      resolution_date: null,
      bookmaker_count: 1,
      all_sources: ["kalshi"],
      source_count: 1,
      ...over,
    }) as RelatedFuture;

  const relatedBlock = (status: string) => {
    mockPayload = {
      event_id: 9,
      home_team: "Riverton Hawks",
      away_team: "Lakeside Bears",
      event_status: status,
      home_team_futures: [future({})],
      away_team_futures: [future({ outcome_id: 3, outcome_name: "Lakeside", probability: 0 })],
      series_markets: [],
      total_count: 2,
      league_context: null,
    } as unknown as RelatedFuturesResponse;
    return percents(
      React.createElement(RelatedFutures, {
        eventId: 9,
        homeTeam: "Riverton Hawks",
        awayTeam: "Lakeside Bears",
      } as never),
    );
  };

  test("related markets: bounds while the game is on, plain once it is finished", () => {
    const live = relatedBlock("live");
    expect(live).toEqual(expect.arrayContaining(BOUNDS));
    expect(live).not.toEqual(expect.arrayContaining(["100%"]));
    const finished = relatedBlock("completed");
    expect(finished).toEqual(expect.arrayContaining(RESULTS));
    expect(finished).not.toEqual(expect.arrayContaining([">99%"]));
  });

  test("the two teams' season rows follow the same switch", () => {
    const stage = (prob: number) => [{ label: "Champion", prob, change: null, resolved: false }];
    const rows = <SeasonComparison home={stage(1)} away={stage(0)} homeName="Riverton" awayName="Lakeside" />;
    expect(percents(rows)).toEqual(expect.arrayContaining(BOUNDS));
    expect(percents(<OpenRowsContext.Provider value={false}>{rows}</OpenRowsContext.Provider>)).toEqual(
      expect.arrayContaining(RESULTS),
    );
  });

  test.each([
    ["the game page's map", MarketMap],
    ["its compact form", CompactMarketMap],
  ])("%s: last quotes are plain once the game is done", (_name, Map) => {
    const props: MarketMapProps = {
      variant: "margin",
      title: "Margin map",
      subtitle: "Expected margin",
      headline: "",
      rangeMin: -18,
      rangeMax: 18,
      zeroPosition: 0,
      density: [1, 2, 1],
      bandDrawsShape: false,
      accentRgb: "37,99,235",
      axisLabels: { left: "Lakeside by 18+", mid: "0", right: "Riverton by 18+" },
      markers: [],
      ladder: [
        { label: "Riverton by 3+", probability: 100, side: "right" },
        { label: "Riverton by 9+", probability: 0, side: "right" },
      ],
      status: "live",
    };
    expect(percents(<Map {...props} />)).toEqual(BOUNDS);
    expect(percents(<Map {...props} status="done" />)).toEqual(RESULTS);
  });
});

describe("#14703: a market on the Sports and My Stuff card", () => {
  const card = (over: object) => {
    const rows = [
      ["Riverton", 1],
      ["Lakeside", 0],
    ].map(([name, probability], i) => ({ id: i + 1, name, probability, rank: i + 1, movement: null, rendered_percent: i ? 0 : 100 }));
    const data = {
      id: 7,
      name: "Harbour Cup Winner",
      llm_sport_category: "culture",
      source: "kalshi",
      source_count: 1,
      status: "open",
      resolution_date: null,
      top_outcomes: rows,
      ...over,
    };
    return <FeedCard item={{ type: "futures", score: 50, reason: "", headline: null, data } as never} />;
  };
  const words = (element: React.ReactElement) => renderToStaticMarkup(element).replace(/<[^>]+>/g, " ").replace(/\s+/g, " ");

  test("open: bounds. Over: Won and Lost, and no number", () => {
    expect(percents(card({}))).toEqual([">99%", ">99%", "<1%"]);
    const over = card({ resolved: true, winner: "Riverton" });
    expect(percents(over)).toEqual([]);
    expect(words(over)).toMatch(/Riverton Won Lakeside Lost/);
  });

  test("a winner that is not among the rows marks nobody as lost", () => {
    const over = card({ resolved: true, winner: "Somebody Else" });
    expect(words(over)).not.toMatch(/Lost/);
    expect(percents(over)).toEqual(["100%", "100%", "0%"]);
  });
});

describe("#14703: a tournament and a date that have been answered", () => {
  const golfer = { name: "Blake Rivers", probability: 1, rank: 1, movement_24h: null, sources: {} } as unknown as GolfGolfer;

  test("golf rows are plain once the tournament has its winner", () => {
    expect(percents(<GolferRow golfer={golfer} tournamentKey="x" />)).toEqual([">99%"]);
    expect(percents(<GolferRow golfer={golfer} tournamentKey="x" over />)).toEqual(["100%"]);
    const other = [{ name: "Any other player", probability: 0 }] as never;
    expect(percents(<GolfOverflowRows outcomes={other} />)).toEqual(["<1%"]);
    expect(percents(<GolfOverflowRows outcomes={other} over />)).toEqual(["0%"]);
  });

  test("a league's date ladder says Won or Lost on the dates that are answered", () => {
    const row = (id: number, name: string, probability: number, answer?: boolean) => ({
      id,
      name,
      probability,
      ...(answer === undefined ? {} : { settled: true, is_winner: answer }),
    });
    const ladder = dateLadder({
      top_outcomes: [
        row(1, "Before Jan 1, 2019", 0, false),
        row(2, "Before Jun 1, 2019", 0.4),
        row(3, "Before Jan 1, 2020", 0.7),
      ],
    } as unknown as LeagueMarket);
    expect(ladder?.rungs.map((rung) => rung.verdict)).toEqual(["lost", null, null]);
  });
});
