import fs from "node:fs";
import path from "node:path";

/**
 * #14341: Market page (`/futures/[id]`) must render late-arriving auxiliary sections
 * (`<RelatedMarkets />`, `<GamesThisWeek />` and `<RelatedByTag />`) below the `All Outcomes` table rather
 * than above it, preventing +2,461 px / +2,011 px layout shifts when async queries land.
 */
describe("#14341 futures market page auxiliary sections below All Outcomes", () => {
  const pagePath = path.join(
    process.cwd(),
    "app",
    "futures",
    "[id]",
    "page.tsx"
  );

  it("places RelatedMarkets, GamesThisWeek and RelatedByTag strictly after the All Outcomes table block", () => {
    const src = fs.readFileSync(pagePath, "utf8");
    const outcomesTableStart = src.indexOf("{!hasOwnLadder && !atlasOwnsOutcomes && (");
    const outcomesFallback = src.indexOf('testId="futures-more-outcomes"', outcomesTableStart);
    const relatedMarketsIdx = src.indexOf("<RelatedMarkets");
    const gamesThisWeekIdx = src.indexOf("<GamesThisWeek");
    const relatedByTagIdx = src.indexOf("<RelatedByTag");
    const attributionIdx = src.indexOf('data-testid="atlas-attribution-footer"');

    expect(outcomesTableStart).toBeGreaterThan(-1);
    expect(outcomesFallback).toBeGreaterThan(outcomesTableStart);
    expect(relatedMarketsIdx).toBeGreaterThan(outcomesFallback);
    expect(gamesThisWeekIdx).toBeGreaterThan(relatedMarketsIdx);
    expect(relatedByTagIdx).toBeGreaterThan(gamesThisWeekIdx);
    expect(attributionIdx).toBeGreaterThan(relatedByTagIdx);

    // Ensure no second render of any of the three remains above All Outcomes.
    expect(src.indexOf("<RelatedMarkets", relatedMarketsIdx + 1)).toBe(-1);
    expect(src.indexOf("<GamesThisWeek", gamesThisWeekIdx + 1)).toBe(-1);
    expect(src.indexOf("<RelatedByTag", relatedByTagIdx + 1)).toBe(-1);
  });
});
