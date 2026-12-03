import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

import { CollectionMemberCard } from "@/components/collections/CollectionMemberCard";
import type { CollectionMember } from "@/lib/collections";
import type { FeedFuturesData } from "@/lib/types";

function makeSettledMember(withSourceMark: boolean): CollectionMember {
  const data: FeedFuturesData & { settled_winner?: string } = {
    id: 109085,
    name: "Kansas Senate Winner",
    sport: "politics",
    sport_name: "Politics",
    llm_sport_category: "politics",
    source: "kalshi",
    source_count: 1,
    market_tier: 1,
    status: "resolved",
    resolution_date: null,
    outcome_count: 2,
    canonical_market_key: "us-senate-ks-2026",
    settled_winner: "Roger Marshall",
    top_outcomes: [
      { id: 1, name: "Roger Marshall", probability: null, rank: 1, movement: null },
      { id: 2, name: "Adam Hamilton", probability: null, rank: 2, movement: null },
    ],
    ...(withSourceMark
      ? {
          source_mark: {
            state: "settled" as const,
            sources: [],
            settled: {
              source: "kalshi",
              result: "Roger Marshall",
              at: "2026-11-04T05:12:00Z",
            },
          },
        }
      : {}),
  };
  return {
    key: "market:109085",
    id: 109085,
    type: "market",
    href: "/futures/109085",
    eventId: null,
    questionIds: [],
    item: {
      type: "futures",
      score: 0,
      reason: "",
      headline: null,
      data,
    },
  };
}

describe("#11920 settled collection card carries quiet info mark and source sheet", () => {
  beforeAll(() => {
    jest.useFakeTimers({ now: new Date("2026-12-02T12:00:00Z") });
  });

  afterAll(() => {
    jest.useRealTimers();
  });

  it("renders quiet info control with no venue name on card face, and sheet shows official result source and time", () => {
    const member = makeSettledMember(true);
    const closedHtml = renderToStaticMarkup(<CollectionMemberCard member={member} presentation="duel" />);
    expect(closedHtml).toContain('aria-label="Where this result comes from"');
    expect(closedHtml).toContain("Settled - Roger Marshall");
    expect(closedHtml).not.toContain("Kalshi");
    expect(closedHtml).not.toContain("Polymarket");

    const openHtml = renderToStaticMarkup(
      <CollectionMemberCard member={member} presentation="duel" initialSheetOpen />,
    );
    expect(openHtml).toContain('role="dialog"');
    expect(openHtml).toContain("Official result");
    expect(openHtml).toContain("Roger Marshall");
    expect(openHtml).toContain("Kalshi");
    expect(openHtml).toContain("Nov 3, 2026, 9:12 PM PT");
    expect(openHtml).not.toContain("UTC");
  });

  it("renders no info control when server source_mark is absent (ruling 137: A)", () => {
    const member = makeSettledMember(false);
    const html = renderToStaticMarkup(<CollectionMemberCard member={member} presentation="duel" />);
    expect(html).not.toContain('aria-label="Where this result comes from"');
  });
});
