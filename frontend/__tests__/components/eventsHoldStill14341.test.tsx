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

  it("matches ChartSkeleton and historyLoading height and preloads dynamic sections", () => {
    expect(PAGE_SOURCE).toContain("ChartSkeleton = () => <div className=\"animate-pulse min-h-[412px]");
    expect(PAGE_SOURCE).toContain("<div className=\"min-h-[412px] flex items-center justify-center\">");
    expect(PAGE_SOURCE).toContain("preload(ProjectedFinalPointsModule)");
    expect(PAGE_SOURCE).toContain("preload(DuringPlayerPropsMatrix)");
    expect(PAGE_SOURCE).toContain("preload(GamePlayCard)");
  });

  it("warms related-futures at boot and gates footer links on gameMarketsReady", () => {
    expect(PAGE_SOURCE).toContain('["related-futures", eventId]');
    expect(PAGE_SOURCE).toContain("gameMarketsReady && event.sport");
  });
});
