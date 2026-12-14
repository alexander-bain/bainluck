import fs from "node:fs";
import path from "node:path";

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
      expect(PAGE_SOURCE).toMatch(new RegExp(`const ${symbol} = dynamic\\(`));
      expect(PAGE_SOURCE).toContain(`${symbol},`);
    }
    expect(PAGE_SOURCE).toContain("BELOW_HERO_DYNAMIC_COMPONENTS.map(preload)");
    expect(PAGE_SOURCE).toContain("preload(OddsChart)");
    expect(PAGE_SOURCE).toContain("preload(GamePlayCard)");
    expect(PAGE_SOURCE).toContain("preload(TournamentBackLink)");
  });

  it("warms related-futures at boot and holds below-hero sections until chunks and game markets arrive", () => {
    expect(PAGE_SOURCE).toContain('["related-futures", eventId]');
    expect(PAGE_SOURCE).toContain("belowHeroChunksReady && gameMarketsReady");
    expect(PAGE_SOURCE).toContain("gameMarketsReady && event.sport");
  });

  it("shows a quiet below-hero placeholder while sections wait to mount", () => {
    expect(PAGE_SOURCE).toContain('data-testid="event-below-hero-placeholder"');
    expect(PAGE_SOURCE).toContain('aria-label="Loading more details"');
    expect(PAGE_SOURCE).toContain("bg-surface-card");
    expect(PAGE_SOURCE).toContain("bg-surface-elevated");
  });
});
