import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

import { EventCard } from "@/components/discover/EventCard";
import { filterDisplayTags, TAG_COLORS, TAG_LABELS } from "@/lib/eventKeyStats";
import type { FeedEventData, FeedItem } from "@/lib/types";

jest.mock("next/link", () => {
  const ReactLib = require("react");
  return {
    __esModule: true,
    default: ({ href, children, ...props }: { href: string; children: React.ReactNode }) =>
      ReactLib.createElement("a", { href, ...props }, children),
  };
});

jest.mock("@/components/Analytics", () => ({
  useAnalyticsContext: () => ({ track: () => {} }),
}));

function makeEventData(eventTags: string[]): FeedEventData {
  return {
    id: 15185001,
    external_id: "evt-15185001",
    sport: "basketball_nba",
    sport_name: "NBA",
    home_team: "Boston Celtics",
    away_team: "Atlanta Hawks",
    commence_time: "2025-11-15T19:00:00.000Z",
    status: "scheduled",
    home_score: null,
    away_score: null,
    current_odds: {
      home_probability: 0.64,
      away_probability: 0.36,
      home_rendered_percent: 64,
      away_rendered_percent: 36,
    },
    event_tags: eventTags,
  } as FeedEventData;
}

function renderCard(data: FeedEventData): string {
  const item = { type: "event", score: 50, reason: "", headline: "", data } as unknown as FeedItem;
  return renderToStaticMarkup(
    <EventCard item={item} data={data} liked={false} setLiked={() => {}} trending={false} />,
  );
}

describe("Call 236 / #15185: AI-assigned narrative, audience, and stakes tags never render on website", () => {
  const origFlag = process.env.NEXT_PUBLIC_GAME_CARD_183A;
  const AI_TAGS = [
    "narrative:rivalry",
    "narrative:historic_rivalry",
    "narrative:revenge_game",
    "narrative:cinderella",
    "narrative:upset_alert",
    "narrative:comeback",
    "narrative:rematch",
    "narrative:david_vs_goliath",
    "narrative:farewell_tour",
    "narrative:winning_streak",
    "narrative:losing_streak",
    "narrative:debut",
    "narrative:return_from_injury",
    "audience:national_interest",
    "audience:crossover_appeal",
    "audience:viral_potential",
    "audience:casual_friendly",
    "audience:local_interest",
    "stakes:elimination",
    "stakes:clinch",
    "stakes:playoff_race",
    "stakes:title_defense",
    "stakes:must_win",
    "stakes:record_chase",
    "stakes:seeding",
    "stakes:streak",
    "stakes:meaningless",
  ];

  const MEASURED_TAGS = [
    "importance:playoff",
    "signal:close_matchup",
    "signal:upset",
    "timing:primetime",
    "tier:1",
    "ei:must_watch",
    "competitive_structure:knockout",
  ];

  afterEach(() => {
    if (origFlag === undefined) {
      delete process.env.NEXT_PUBLIC_GAME_CARD_183A;
    } else {
      process.env.NEXT_PUBLIC_GAME_CARD_183A = origFlag;
    }
  });

  it("removes narrative:, audience:, and stakes: entries from TAG_LABELS, TAG_COLORS, and filterDisplayTags", () => {
    for (const key of Object.keys(TAG_LABELS)) {
      expect(key).not.toMatch(/^(narrative|audience|stakes):/);
    }
    expect(TAG_COLORS).not.toHaveProperty("narrative");
    expect(TAG_COLORS).not.toHaveProperty("audience");
    expect(TAG_COLORS).not.toHaveProperty("stakes");

    expect(filterDisplayTags(AI_TAGS)).toBeNull();
    expect(filterDisplayTags([...AI_TAGS, ...MEASURED_TAGS])).toEqual(MEASURED_TAGS);
  });

  it("never renders 'Why this matters' or AI blurbs on EventCard from narrative, audience, or stakes tags", () => {
    process.env.NEXT_PUBLIC_GAME_CARD_183A = "false";
    const htmlAiOnly = renderCard(makeEventData(AI_TAGS));
    expect(htmlAiOnly).not.toContain("Why this matters");
    expect(htmlAiOnly).not.toContain("Historic rivalry matchup");
    expect(htmlAiOnly).not.toContain("Elimination game");
    expect(htmlAiOnly).not.toContain("Winner clinches");
    expect(htmlAiOnly).not.toContain("Playoff implications");
    expect(htmlAiOnly).not.toContain("Upset alert");

    const htmlMeasured = renderCard(makeEventData(["importance:playoff", "signal:upset"]));
    expect(htmlMeasured).toContain("Why this matters");
  });
});
