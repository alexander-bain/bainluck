/**
 * #10474: a sideways swipe on the player props table came to rest between columns, and "49%" half under the
 * player column read as "9%". The scroll rests on whole columns, and a column the edge cuts is not drawn.
 */
import fs from "fs";
import path from "path";

const APP = path.resolve(__dirname, "../../../ios/Bain Luck/Bain Luck");
const view = fs.readFileSync(path.join(APP, "Components/EventPropsMatrixView.swift"), "utf8");

/** The live table, the live table at the largest text sizes, and the finished game's table. */
const tables = view.split(/(?=ScrollView\(\.horizontal)/).filter((part) => part.includes("cell(player.cells[count]"));

describe("the player props table (#10474)", () => {
  it("has the three sideways tables this guard is about", () => {
    expect(tables).toHaveLength(3);
  });

  it.each([0, 1, 2])("table %i rests on whole columns", (n) => {
    const table = tables[n].slice(0, tables[n].indexOf(".id(grid.stat.statKey)"));
    expect(table).toContain(".scrollTargetBehavior(.viewAligned)");
    expect(table.indexOf(".scrollTargetLayout()")).toBeGreaterThan(-1);
    expect(table.indexOf(".scrollTargetLayout()")).toBeLessThan(table.indexOf("ForEach(grid.players)"));
  });

  it.each([0, 1, 2])("table %i never draws a cut heading or number", (n) => {
    const table = tables[n].slice(0, tables[n].indexOf(".id(grid.stat.statKey)"));
    expect(table).toMatch(/\.accessibilityHidden\(true\)\s+\.fadesBeforeItIsCut10474\(\)/);
    expect(table).toMatch(/cell\(player\.cells\[count\][^\n]*\)\s+\.fadesBeforeItIsCut10474\(\)/);
  });
});
