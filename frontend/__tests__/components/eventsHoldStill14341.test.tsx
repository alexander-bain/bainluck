import fs from "node:fs";
import path from "node:path";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import GamePlayCard from "@/components/GamePlayCard";
import GamePlayCardPlaceholder from "@/components/event/GamePlayCardPlaceholder";
import { GAME_PLAY_CARD_SLOT_CLASS } from "@/lib/gamePlayCardLayout";
import { preloadableDynamic } from "@/lib/preloadDynamic";

const PAGE_SOURCE = fs.readFileSync(
  path.join(__dirname, "../../app/events/[id]/page.tsx"),
  "utf8"
);

describe("#14341: /events/[id] holds still on load", () => {
  it("reserves full-viewport height on initial eventLoading state", () => {
    const loadingBlock = PAGE_SOURCE.slice(
      PAGE_SOURCE.indexOf("if (eventLoading)"),
      PAGE_SOURCE.indexOf("if (!event)")
    );
    expect(loadingBlock).toContain("min-h-[85vh]");
  });

  it("keeps below-hero sections lazy, removes unused TotalPointsSpectrum, and warms all chunks on mount", () => {
    expect(PAGE_SOURCE).toContain("ChartSkeleton = () => <div className=\"animate-pulse min-h-[412px]");
    expect(PAGE_SOURCE).toContain("<div className=\"min-h-[412px] flex items-center justify-center\">");
    expect(PAGE_SOURCE).not.toContain("TotalPointsSpectrum");
    for (const symbol of [
      "ScoreDifferentialChart",
      "ProjectedFinalPointsModule",
      "BookmakerTable",
      "RelatedFutures",
      "SeriesProbability",
      "DuringPlayerPropsMatrix",
      "PlayerPropsDashboard",
      "SpecialEventMarkets",
      "MarketBrowser",
      "GameLineBrowser",
      "QuestionCatalog",
      "EventHighlightsPreview",
      "MarketMapSection",
      "TournamentExtensions",
      "PropsSection",
    ]) {
      expect(PAGE_SOURCE).toMatch(new RegExp(`const ${symbol} = preloadableDynamic\\(`));
      expect(PAGE_SOURCE).toContain(`${symbol},`);
    }
    expect(PAGE_SOURCE).toContain("BELOW_HERO_DYNAMIC_COMPONENTS.map(preload)");
    expect(PAGE_SOURCE).toContain("preload(OddsChart)");
    expect(PAGE_SOURCE).toContain("preload(GamePlayCard)");
    expect(PAGE_SOURCE).toContain("preload(TournamentBackLink)");
  });

  it("holds the chart header row at a single height and top alignment in every connection state", () => {
    const headerSlice = PAGE_SOURCE.slice(
      PAGE_SOURCE.indexOf("{/* Chart Header"),
      PAGE_SOURCE.indexOf("button", PAGE_SOURCE.indexOf("{/* Chart Header"))
    );
    expect(headerSlice).toContain('className="flex min-w-0 min-h-[36px] items-start gap-3"');
    expect(headerSlice).toContain('className="shrink-0 pt-px text-[13px] font-semibold text-text-primary"');
    expect(headerSlice).not.toContain("connectionStatusVisible ?");
    expect(headerSlice).not.toContain("connectionStatusQuiet ?");
  });

  it("preloadableDynamic exposes a working .preload() that caches the loaded module and renders without the skeleton fallback", async () => {
    function LoadedBanner({ label }: { label: string }) {
      return React.createElement("div", { "data-testid": "loaded-banner" }, label);
    }
    function LoadingSkeleton() {
      return React.createElement("div", { "data-testid": "chart-skeleton" });
    }

    let calls = 0;
    const Section = preloadableDynamic<{ label: string }>(
      () => {
        calls += 1;
        return Promise.resolve({ default: LoadedBanner });
      },
      { loading: LoadingSkeleton }
    );

    expect(typeof Section.preload).toBe("function");
    await Promise.all([Section.preload(), Section.preload()]);
    expect(calls).toBe(1);

    const html = renderToStaticMarkup(React.createElement(Section, { label: "NFL Game" }));
    expect(html).toContain('data-testid="loaded-banner"');
    expect(html).not.toContain("chart-skeleton");
  });

  it("warms related-futures at boot and holds below-hero sections until chunks and game markets arrive", () => {
    expect(PAGE_SOURCE).toContain('["related-futures", eventId]');
    expect(PAGE_SOURCE).toContain("belowHeroChunksReady && gameMarketsReady");
    expect(PAGE_SOURCE).toContain("gameMarketsReady && event.sport");
  });

  it("reserves the GamePlayCard slot on live, finished, and started games while history loads, and card + placeholder render the same floor", () => {
    expect(PAGE_SOURCE).toContain("{ loading: GamePlayCardPlaceholder }");
    expect(PAGE_SOURCE).toContain("historyLoading ? (\n              <GamePlayCardPlaceholder />");

    const placeholderHtml = renderToStaticMarkup(React.createElement(GamePlayCardPlaceholder));
    expect(placeholderHtml).toContain(GAME_PLAY_CARD_SLOT_CLASS);
    expect(placeholderHtml).toContain('data-testid="game-play-card-placeholder"');

    const basePoint = {
      timestamp: new Date(Date.now() - 60_000).toISOString(),
      homeProb: 0.62,
      awayProb: 0.38,
      homeScore: 21,
      awayScore: 17,
      period: "3",
      clock: "4:12",
      scoringPlay: null,
      probKnown: true,
    };

    const shortStates = [
      // Score only / away withheld (soccer draw / single side)
      renderToStaticMarkup(
        React.createElement(GamePlayCard, {
          activePoint: null,
          lastPoint: basePoint,
          homeTeam: "Meadowlark Owls",
          awayTeam: "Redwood Stags",
          awayWithheld: true,
        })
      ),
      // No probability known yet
      renderToStaticMarkup(
        React.createElement(GamePlayCard, {
          activePoint: null,
          lastPoint: { ...basePoint, probKnown: false },
          homeTeam: "Meadowlark Owls",
          awayTeam: "Redwood Stags",
        })
      ),
      // Live, no score yet
      renderToStaticMarkup(
        React.createElement(GamePlayCard, {
          activePoint: null,
          lastPoint: { ...basePoint, homeScore: null, awayScore: null, period: null, clock: null },
          homeTeam: "Meadowlark Owls",
          awayTeam: "Redwood Stags",
        })
      ),
    ];

    for (const html of shortStates) {
      expect(html).toContain(GAME_PLAY_CARD_SLOT_CLASS);
    }
  });

  it("shows a quiet below-hero placeholder while sections wait to mount", () => {
    expect(PAGE_SOURCE).toContain('data-testid="event-below-hero-placeholder"');
    expect(PAGE_SOURCE).toContain('aria-label="Loading more details"');
    expect(PAGE_SOURCE).toContain("bg-surface-card");
    expect(PAGE_SOURCE).toContain("bg-surface-elevated");
  });
});
