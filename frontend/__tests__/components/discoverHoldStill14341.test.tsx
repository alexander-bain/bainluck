import fs from "node:fs";
import path from "node:path";

const PAGE_SOURCE = fs.readFileSync(
  path.join(__dirname, "../../app/discover/page.tsx"),
  "utf8"
);

describe("#14341: /discover holds still on initial load", () => {
  it("renders FirstRunOrientation inside <main> only once initial cards are loaded", () => {
    const mainIdx = PAGE_SOURCE.indexOf('<main className="max-w-content mx-auto px-4 py-4">');
    const orientationIdx = PAGE_SOURCE.indexOf("<FirstRunOrientation visible={isFirstRunAnon} />");
    expect(mainIdx).toBeGreaterThan(-1);
    expect(orientationIdx).toBeGreaterThan(mainIdx);

    const beforeMain = PAGE_SOURCE.slice(0, mainIdx);
    expect(beforeMain).not.toContain("<FirstRunOrientation");

    const orientationGuard = PAGE_SOURCE.slice(Math.max(mainIdx, orientationIdx - 420), orientationIdx + 60);
    expect(orientationGuard).toContain("!isLoading && !authLoading && visibleItems.length > 0");
  });

  it("holds the infinite-scroll sentinel off the skeleton/awaiting-cards screen", () => {
    const sentinelGuard = PAGE_SOURCE.match(
      /\{!isLoading && !authLoading && !editionAwaitingOwnReply && !savedDeckPreview && !waitingForFirstCards && !feedUnavailable && \(visibleCount < processedItems\.length \|\| hasMore\)/
    );
    expect(sentinelGuard).not.toBeNull();
  });

  it("reads first-run storage before first paint so cached return visits never jump", () => {
    const fnDecl = PAGE_SOURCE.indexOf("useIsomorphicLayoutEffect(() => {");
    const callSite = PAGE_SOURCE.indexOf("setFirstRunStorage(readFirstRunStorage())");
    expect(fnDecl).toBeGreaterThan(-1);
    expect(callSite).toBeGreaterThan(fnDecl);
    const slice = PAGE_SOURCE.slice(fnDecl, callSite + 60);
    expect(slice).toContain("useIsomorphicLayoutEffect");
  });
});
