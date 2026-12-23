/**
 * #14022: a finished game whose game markets are still loading headed open season
 * markets "Game props — results". Unfinished loading must say it is loading, and
 * "results" must never head a row that still prints a price.
 */
import React from "react";
import { readFileSync } from "fs";
import { join } from "path";
import { renderToStaticMarkup } from "react-dom/server";
import RelatedFutures from "@/components/RelatedFutures";
import type { RelatedFuture, RelatedFuturesResponse } from "@/lib/types";

const HOME = "Cincinnati Bengals";
const AWAY = "New Orleans Saints";

let swrPayload: RelatedFuturesResponse;

jest.mock("swr", () => ({
  __esModule: true,
  default: () => ({ data: swrPayload, error: undefined, isLoading: false, mutate: () => undefined }),
}));

const openMarket = {
  market_id: 1,
  market_name: "Will Cincinnati Bengals advance to the AFC Championship Game?",
  outcome_id: 11,
  outcome_name: "Yes",
  display_category: "game_prop",
  probability: 0.3,
} as RelatedFuture;

const gradedProp = {
  market_id: 2,
  market_name: "New Orleans Saints at Cincinnati Bengals: Passing Yards",
  outcome_id: 22,
  outcome_name: "Joe Burrow: 141+",
  display_category: "game_prop",
  probability: 0.6,
} as RelatedFuture;

function render(rows: RelatedFuture[], gameMarketsPending = false): string {
  swrPayload = {
    event_id: 15176004,
    home_team: HOME,
    away_team: AWAY,
    home_team_futures: rows,
    away_team_futures: [],
    series_markets: [],
    total_count: rows.length,
    summary: null,
    event_status: "completed",
    box_score: { "Joe Burrow": { "passing yards": 150 } },
    league_context: null,
  } as unknown as RelatedFuturesResponse;
  return renderToStaticMarkup(
    <RelatedFutures
      compact
      eventId={15176004}
      homeTeam={HOME}
      awayTeam={AWAY}
      gameMarketsPending={gameMarketsPending}
    />,
  );
}

describe("#14022: finished game props while game markets load", () => {
  it("shows a loading line and no results heading or open rows while pending", () => {
    const html = render([openMarket], true);
    expect(html).toContain("Loading game props…");
    expect(html).not.toContain("results");
    expect(html).not.toContain('href="/futures/1"');
  });

  it("does not call an open row a result once loaded", () => {
    const html = render([openMarket, gradedProp]);
    expect(html).toContain('href="/futures/1"');
    expect(html).toContain("Game props");
    expect(html).not.toContain("Game props — results");
    expect(html).not.toContain("Loading game props");
  });

  it("keeps the results heading when every row is graded", () => {
    expect(render([gradedProp])).toContain("Game props — results");
  });

  it("the event page clears the loading state once gameMarketsReady flips true via fallback", () => {
    const page = readFileSync(join(__dirname, "../app/events/[id]/page.tsx"), "utf8");
    expect(page).toContain("gameMarketsPending={!gameMarketsReady}");
    expect(page).toContain("setGameMarketsFallbackReady(true), 8000");

    // Once the 8s fallback marks gameMarketsReady=true with no stream payload,
    // gameMarketsPending becomes false and the open rows render under "Game props".
    const html = render([openMarket], false);
    expect(html).not.toContain("Loading game props");
    expect(html).toContain('href="/futures/1"');
    expect(html).toContain("Game props");
    expect(html).not.toContain("Game props — results");
  });
});
