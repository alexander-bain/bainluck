/**
 * #14449: on the iPhone market page, a chart with too few readings to draw is a
 * white card on a white page. It takes the same border as the drawn chart, and
 * it says why there is no line when it has counted several readings.
 */

import { readFileSync } from "fs";
import { join } from "path";

const CHART = join(
  __dirname,
  "../../..",
  "ios/Bain Luck/Bain Luck/Components/EvolutionChartView.swift"
);
const BORDER =
  ".stroke(Color.primary.opacity(0.08), lineWidth: isFirstScreenInline192A ? 1 : 0)";

describe("#14449: the chart card with too few readings", () => {
  const source = readFileSync(CHART, "utf8");
  const sparseAt = source.indexOf("case .sparse(let copy):");
  const plotAt = source.indexOf("case .plot:", sparseAt);
  const taskAt = source.indexOf(".task(id: ChartLoadKey(", plotAt);

  it("draws the drawn chart's border", () => {
    expect(sparseAt).toBeGreaterThan(0);
    expect(plotAt).toBeGreaterThan(sparseAt);
    expect(taskAt).toBeGreaterThan(plotAt);
    expect(source.slice(plotAt, taskAt)).toContain(BORDER);
    expect(source.slice(sparseAt, plotAt)).toContain(BORDER);
  });

  it("says why several readings still draw no line", () => {
    const copy = source.slice(
      source.indexOf("static func sparseCopy("),
      source.indexOf("static func windowWord(for range")
    );
    expect(copy).toContain(
      'hint: inWindow == 1 ? nil : "Too few for the choices shown to draw a line")'
    );
  });
});
