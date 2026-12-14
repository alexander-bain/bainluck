import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import GamePlayCard from "@/components/GamePlayCard";
import GamePlayCardPlaceholder from "@/components/event/GamePlayCardPlaceholder";
import { GAME_PLAY_CARD_SLOT_CLASS } from "@/lib/gamePlayCardLayout";
import type { ActiveChartPoint } from "@/lib/types";

describe("#14341 / #15770: GamePlayCard slot holds 103 px at phone width and 86 px at sm+", () => {
  it("reserves the phone 103 px floor (min-h-[91px]) while keeping 86 px (sm:min-h-[74px]) on tablet/desktop", () => {
    expect(GAME_PLAY_CARD_SLOT_CLASS).toContain("min-h-[91px]");
    expect(GAME_PLAY_CARD_SLOT_CLASS).toContain("sm:min-h-[74px]");
  });

  it("shares the exact responsive floor across placeholder, scoring-play, and carried-dated states", () => {
    const placeholderHtml = renderToStaticMarkup(React.createElement(GamePlayCardPlaceholder));
    expect(placeholderHtml).toContain(GAME_PLAY_CARD_SLOT_CLASS);

    const ts = new Date(Date.now() - 60_000).toISOString();
    const olderObserved = new Date(Date.now() - 36 * 3_600_000).toISOString();

    const twoLineScoringPlayHtml = renderToStaticMarkup(
      React.createElement(GamePlayCard, {
        activePoint: null,
        lastPoint: {
          timestamp: ts,
          homeProb: 0.72,
          awayProb: 0.28,
          homeScore: 24,
          awayScore: 17,
          period: "4",
          clock: "2:14",
          probKnown: true,
          scoringPlay: {
            type: "Passing Touchdown",
            description: "J. Smith 14 Yd pass from M. Carter (R. Diaz Kick)",
            short_text: "",
            timestamp: ts,
            team: "Meadowlark Owls",
            home_score: 24,
            away_score: 17,
          },
        } as unknown as ActiveChartPoint,
        homeTeam: "Meadowlark Owls",
        awayTeam: "Redwood Stags",
        sportKey: "americanfootball_nfl",
      }),
    );
    expect(twoLineScoringPlayHtml).toContain(GAME_PLAY_CARD_SLOT_CLASS);
    expect(twoLineScoringPlayHtml).toContain("game-play-card-description");

    const carriedDatedHtml = renderToStaticMarkup(
      React.createElement(GamePlayCard, {
        activePoint: {
          timestamp: ts,
          homeProb: 0.64,
          awayProb: 0.36,
          homeScore: 17,
          awayScore: 10,
          period: "3",
          clock: "4:12",
          clockApprox: true,
          clockObservedAt: olderObserved,
          scoringPlay: null,
          probKnown: true,
        } as unknown as ActiveChartPoint,
        homeTeam: "Meadowlark Owls",
        awayTeam: "Redwood Stags",
        sportKey: "americanfootball_nfl",
      }),
    );
    expect(carriedDatedHtml).toContain(GAME_PLAY_CARD_SLOT_CLASS);
    expect(carriedDatedHtml).toContain("game-play-card-state-as-of");
  });
});
