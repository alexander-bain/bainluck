/**
 * #13255: a Discover group card with no picture drew two big letters ("ND"), and a market chart whose leader sat
 * near 7% was drawn in a 0 to 30 box.
 */
import fs from "fs";
import path from "path";

const APP = path.resolve(__dirname, "../../../ios/Bain Luck/Bain Luck");
const read = (file: string) => fs.readFileSync(path.join(APP, file), "utf8");

const body = (source: string, signature: string): string => {
  const start = source.indexOf(signature);
  expect(start).toBeGreaterThan(-1);
  return source.slice(start, source.indexOf("\n    }\n", start));
};

describe("a group card with no picture (#13255)", () => {
  const visuals = read("Utilities/DiscoverCardVisuals.swift");

  it("draws the group's symbol and no letters", () => {
    const banner = body(visuals, "private func monogramBanner(");
    expect(banner).toContain("Image(systemName:");
    expect(banner).toContain("FirstRunCard212A.sfSymbol(");
    expect(banner).not.toContain("Text(");
    expect(banner).not.toContain("initials");
  });

  it("first looks for a picture on every member, and keeps that member's own style", () => {
    const resolve = body(visuals, "static func resolve(");
    expect(resolve).toContain("items.compactMap { $0.futures }.first { validBannerURL($0.imageUrl) != nil }");
    expect(resolve).toContain("let primaryURL = bundleURL ?? validBannerURL(pictured?.imageUrl)");
    expect(resolve).toContain("let ownStyle = bundleURL == nil ? pictured?.imagePresentation : nil");
  });
});

describe("the top of a market chart (#13255)", () => {
  const rule = body(read("Components/ChartScaleRule201.swift"), "static func futuresCeilingPercent(");
  const steps = [...rule.matchAll(/if peak <= (\d+) \{ return (\d+) \}/g)].map((m) => [Number(m[1]), Number(m[2])]);
  const top = (peak: number) => steps.find(([limit]) => peak <= limit)?.[1] ?? 100;

  it.each([
    [7, 10],
    [16.67, 20],
    [24, 30],
    [28, 50],
    [75, 80],
    [90, 100],
  ])("a leader at %s%% gets a chart that tops out at %s%%", (peak, ceiling) => {
    expect(top(peak)).toBe(ceiling);
  });

  it("shows the whole line above it at the largest text sizes, clear of the top label", () => {
    const row = body(read("Components/EvolutionChartView.swift"), "private var historyCaptionRow: some View {");
    expect(row).toContain(".fixedSize(horizontal: false, vertical: true)");
    expect(row).toContain(".padding(.bottom, 6)");
  });
});
