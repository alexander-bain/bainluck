import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import FeedCard from "@/components/FeedCard";
import {
  NO_PROBABILITY_YET_250A,
  NO_RECENT_PROBABILITY_250A,
} from "@/lib/headlineModel199";
import type { FeedEventData, FeedItem } from "@/lib/types";

jest.mock("next/link", () => ({
  __esModule: true,
  default: ({
    children,
    href,
    ...props
  }: React.AnchorHTMLAttributes<HTMLAnchorElement> & { href: string }) => (
    <a href={href} {...props}>
      {children}
    </a>
  ),
}));

jest.mock("@/components/Analytics", () => ({
  useAnalyticsContext: () => ({ track: jest.fn() }),
}));

jest.mock("@/lib/gameCard183AFlag", () => ({
  isWebGameCard183AEnabled: () => false,
}));

const KICKOFF = "2026-12-03T01:00:00+00:00";

beforeAll(() => {
  jest.useFakeTimers({ now: new Date("2026-12-02T12:00:00Z") });
});

afterAll(() => {
  jest.useRealTimers();
});

function stripText(html: string): string {
  return html.replace(/<[^>]+>/g, " ").replace(/\s+/g, " ").trim();
}

function makeNbaItem(over: Record<string, unknown>): FeedItem {
  return {
    type: "event",
    data: {
      id: 15359001,
      external_id: "nba-14192",
      sport: "basketball_nba",
      sport_name: "NBA",
      home_team: "Los Angeles Clippers",
      away_team: "Minnesota Timberwolves",
      commence_time: KICKOFF,
      status: "scheduled",
      home_score: null,
      away_score: null,
      ...over,
    } as unknown as FeedEventData,
  } as FeedItem;
}

describe("#14192 FeedCard (/sports) 2-way cards with no win probability", () => {
  it("scheduled NBA card with no probability prints 'No probability yet' on its own line below the teams", () => {
    const html = renderToStaticMarkup(
      <FeedCard item={makeNbaItem({ status: "scheduled", current_odds: null })} />,
    );
    expect(html).toContain('data-testid="feed-card-prob-unavailable"');
    const txt = stripText(html);
    expect(txt).toContain(NO_PROBABILITY_YET_250A);
    expect(txt).not.toContain(NO_RECENT_PROBABILITY_250A);
    expect(txt).toContain("Minnesota Timberwolves");
    expect(txt).toContain("Los Angeles Clippers");
  });

  it("live NBA card with no recent probability prints 'No recent probability'", () => {
    const html = renderToStaticMarkup(
      <FeedCard
        item={makeNbaItem({
          status: "live",
          home_score: 48,
          away_score: 51,
          current_odds: null,
        })}
      />,
    );
    expect(html).toContain('data-testid="feed-card-prob-unavailable"');
    expect(stripText(html)).toContain(NO_RECENT_PROBABILITY_250A);
  });

  it.each(["completed", "suspended"] as const)(
    "does not show unavailable note when status is %s even if current_odds is null",
    (status) => {
      const html = renderToStaticMarkup(
        <FeedCard
          item={makeNbaItem({
            status,
            home_score: status === "completed" ? 112 : null,
            away_score: status === "completed" ? 105 : null,
            current_odds: null,
          })}
        />,
      );
      expect(html).not.toContain('data-testid="feed-card-prob-unavailable"');
      expect(stripText(html)).not.toContain(NO_PROBABILITY_YET_250A);
      expect(stripText(html)).not.toContain(NO_RECENT_PROBABILITY_250A);
    },
  );

  it("priced scheduled NBA card prints probabilities without unavailable note", () => {
    const html = renderToStaticMarkup(
      <FeedCard
        item={makeNbaItem({
          status: "scheduled",
          current_odds: {
            home_probability: 0.62,
            away_probability: 0.38,
          },
        })}
      />,
    );
    expect(html).not.toContain('data-testid="feed-card-prob-unavailable"');
    const txt = stripText(html);
    expect(txt).toContain("62%");
    expect(txt).toContain("38%");
  });
});
