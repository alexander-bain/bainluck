import fs from "fs";
import path from "path";

const ROOT = path.resolve(__dirname, "../../..");
const GRAPHS_PATH = path.join(
  ROOT,
  "ios/Bain Luck/Bain Luck/Components/DailyGameResultGraphsCall213.swift"
);
const VIEW_PATH = path.join(
  ROOT,
  "ios/Bain Luck/Bain Luck/Views/DailyGameView12619.swift"
);

function stripComments(src: string): string {
  return src
    .split("\n")
    .map((line) => {
      const idx = line.indexOf("//");
      return idx >= 0 ? line.slice(0, idx) : line;
    })
    .join("\n");
}

describe("Daily game result graphs keep distinct peers (#16927)", () => {
  const graphsCode = stripComments(fs.readFileSync(GRAPHS_PATH, "utf8"));
  const viewCode = stripComments(fs.readFileSync(VIEW_PATH, "utf8"));

  it("keys LineMark series by unique seriesId and only name-dedupes rows without entryId", () => {
    expect(graphsCode).toMatch(/let seriesId:\s*String/);
    expect(graphsCode).toMatch(/series:\s*\.value\("Series",\s*point\.seriesId\)/);
    expect(graphsCode).toMatch(/if entry\.entryId <= 0 && seenLowerNames\.contains\(lowerKey\)/);
    expect(graphsCode).not.toMatch(/^\s*if seenLowerNames\.contains\(lowerKey\)/m);
  });

  it("never fabricates lines for entries lacking served answers", () => {
    expect(graphsCode).toMatch(/guard entry\.answers\.contains\(where:\s*\{\s*\$0 != nil\s*\}\)\s*else\s*\{\s*continue\s*\}/);
  });

  it("passes already-loaded group entries and starts a non-blocking load for in-play and step-complete Daily graphs", () => {
    const matches = viewCode.match(/loadedOnlyResultGraphBoardStatus16927\(forPackId:\s*pack\.id\)/g) ?? [];
    expect(matches.length).toBeGreaterThanOrEqual(2);
    const loadCalls = viewCode.match(/await loadGroupBoardForGraphsIfNeeded16927\(forPackId:\s*pack\.id\)/g) ?? [];
    expect(loadCalls.length).toBeGreaterThanOrEqual(2);
    expect(viewCode).toMatch(/func loadedOnlyResultGraphBoardStatus16927\(forPackId packId: String\) -> DailyGameResultGraphsGroupState15797/);
    expect(viewCode).toMatch(/func loadGroupBoardForGraphsIfNeeded16927\(forPackId packId: String\) async/);
    expect(viewCode).toMatch(/case \.idle,\s*\.failed:\s*\n\s*return true/);
  });

  it("canonicalizes peer order and masks unrevealed answers before assigning colors or breaking prefix ties", () => {
    expect(graphsCode).toMatch(/idx < resolvedDone && idx < entry\.answers\.count/);
    expect(graphsCode).toMatch(/peerCandidates\.sort/);
  });
});
