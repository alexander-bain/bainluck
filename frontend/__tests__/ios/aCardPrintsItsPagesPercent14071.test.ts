/**
 * #14071: on the iPhone, a Discover card prints the whole percent that the market's own page
 * prints, also for an option below the three likeliest. The numbers are tested in
 * `BainLuckTests/DiscoverOptionPercents14071Tests.swift`. Hosted checks compile no Swift, so this
 * guard pins the wiring, and that the made-up markets still hold the cases those tests need.
 */

import { readFileSync } from "fs";
import { join } from "path";

const IOS = join(__dirname, "../../..", "ios/Bain Luck");
const read = (path: string) => readFileSync(join(IOS, path), "utf8");
const code = (path: string) => read(`Bain Luck/${path}`).replace(/\/\/.*$/gm, "");

/** Every percent that a piece of Swift hands over to be printed, in order. */
const percentsHandedOver = (swift: string) =>
  [...swift.matchAll(/\b(?:renderedPercent|percent): ([^\n]+?)[,)]*\n/g)].map((found) => found[1].trim());

function slice(source: string, from: string, to: string): string {
  const start = source.indexOf(from);
  const end = source.indexOf(to, start + from.length);
  if (start < 0 || end < 0) throw new Error(`Could not find '${from}' then '${to}'`);
  return source.slice(start, end);
}

type Option = { name: string; label?: string; probability: number; rendered_percent?: number };
type Market = {
  case: string;
  card: {
    top_outcomes: Option[];
    discover_card: { threshold_points: { label: string; probability: number }[] };
  };
  page: { outcomes: Option[] };
};

describe("the percent of an option on an iPhone Discover card (#14071)", () => {
  const own = "DiscoverOptionPercent14071.of(";

  it("is looked up in the server's answer before the app rounds anything", () => {
    const helper = code("Utilities/DiscoverOptionPercent14071.swift");
    const order = [
      "likeliest.first(where: { key($0.name) == name })?.renderedPercent",
      "?? rows.first(where: { key($0.label) == name })?.renderedPercent",
      "?? likeliest.compactMap(\\.renderedPercent).first",
      "?? rounded(probability, in: market)",
    ].map((step) => helper.indexOf(step));
    expect(order).not.toContain(-1);
    expect(order).toEqual([...order].sort((a, b) => a - b));
    // A percent that came with another price is not this option's.
    expect(helper.match(/\.filter \{ \$0\.probability == probability \}/g)).toHaveLength(2);
  });

  it("goes down on a half only when a likeliest option shows that this market's halves do", () => {
    const rule = slice(code("Utilities/DiscoverOptionPercent14071.swift"), "private static func rounded(", "\n    }");
    expect(rule).toContain("guard market.mutuallyExclusive != true, isOnAHalf(probability) else { return nearest }");
    expect(rule).toMatch(/let price = option\.probability, isOnAHalf\(price\), let sent = option\.renderedPercent/);
    expect(rule).toContain("return renderedPercent(price) == sent + 1");
    expect(rule).toContain("return halvesGoDown ? nearest.map { $0 - 1 } : nearest");
  });

  it("is what each cell of a ladder draws", () => {
    const card = code("Components/HeatMapCardView.swift");
    const cells = slice(card, "private var cells: [HeatMapCell] {", "var drawnLabels");
    expect(percentsHandedOver(cells)).toEqual([`${own}point.label, at: point.probability, in: data`]);
    expect(percentsHandedOver(slice(card, "private struct HeatMapCell {", "#Preview"))).toEqual(["Int?", "percent"]);
    expect(card.match(/Text\((?:"\\\()?cell\.number/g)).toHaveLength(2);
    expect(card).not.toContain("renderedPercent: nil");
  });

  it("is what each row of a board draws, and what its source sheet repeats", () => {
    const card = code("Components/DistributionCardView.swift");
    const lookup = slice(card, "private func percent(", "\n    }");
    expect(lookup).toMatch(/outcome\.renderedPercent\s+\?\? DiscoverOptionPercent14071\.of\(outcome\.label, at: outcome\.probability, in: data\)/);
    const drawn = percentsHandedOver(card.replace(lookup, "")).filter((handed) => handed.includes("outcome"));
    const sheet = "outcome.sourceMark?.state == .settled ? nil : percent(outcome";
    expect(drawn).toEqual(["percent(outcome", sheet, sheet]);
  });

  it("is what a closed grouped card prints for the date or amount its row names", () => {
    const summary = slice(code("Utilities/DiscoverGroupRows.swift"), "static func compactSummary(", "\n    }\n");
    const rung = `${own}rung.label, at: rung.probability, in: data`;
    expect(percentsHandedOver(summary).filter((handed) => handed.includes("rung") || handed.includes("matching"))).toEqual([rung, rung]);
  });
});

describe("the made-up markets behind the Swift tests (#14071)", () => {
  const { markets } = JSON.parse(read("BainLuckTests/Fixtures/ServerBuilt/discover_option_percents.json")) as { markets: Market[] };
  const rounded = (probability: number) => Math.floor((probability * 1000) / 10 + 0.5);

  it.each([
    ["one winner of four, likeliest first", 4, "falling"],
    ["one winner of four, likeliest last", 4, "rising"],
    ["one winner of five, likeliest first", 5, "falling"],
    ["one winner of five, likeliest last", 5, "rising"],
  ])("%s: rounding again gives an option below the three likeliest another number", (name, count, order) => {
    const market = markets.find((each) => each.case === name)!;
    const page = new Map(market.page.outcomes.map((option) => [option.name, option.rendered_percent!]));
    expect(page.size).toBe(count);
    expect([...page.values()].reduce((sum, percent) => sum + percent, 0)).toBe(100);

    const rungs = market.card.discover_card.threshold_points;
    const down = [...rungs].sort((a, b) => b.probability - a.probability);
    expect(rungs.map((rung) => rung.probability)).toEqual(
      (order === "falling" ? down : [...down].reverse()).map((rung) => rung.probability)
    );
    const likeliest = market.card.top_outcomes.map((option) => option.name);
    const lower = rungs.filter((rung) => !likeliest.includes(rung.label));
    expect(lower).toHaveLength(count - 3);
    expect(lower.some((rung) => rounded(rung.probability) !== page.get(rung.label))).toBe(true);
  });
});
