import * as fs from "fs";
import * as path from "path";

import {
  SIZE_PAIR_CHOICES,
  SIZE_PAIR_CHOICE_LABELS,
  nextUngradedPairIndex,
  sizePairKindLabel,
  sizePairsInit,
  sizePairsPath,
  sizePairsPicksPath,
  sizePairsSlateFromSearch,
  type SizePairEntry,
} from "@/lib/ranking/sizePairSession";

const SAMPLE_PAIRS: SizePairEntry[] = [
  {
    id: "sp-001",
    index: 1,
    kind: "game",
    left: { title: "Chiefs at Bills", subtitle: "NFL" },
    right: { title: "Mercyhurst at Wagner", subtitle: "Men's College Basketball" },
  },
  {
    id: "sp-002",
    index: 2,
    kind: "team",
    left: { title: "Siena Saints", subtitle: "Men's College Basketball" },
    right: { title: "Los Angeles Lakers", subtitle: "NBA" },
  },
  {
    id: "sp-003",
    index: 3,
    kind: "market",
    left: { title: "Presidential Election Winner", subtitle: "Politics" },
    right: { title: "Local Ballot Measure", subtitle: "Politics" },
  },
];

describe("sizePairSession (#11937)", () => {
  it("exposes all three choices with plain-English labels", () => {
    expect(SIZE_PAIR_CHOICES).toEqual(["left", "right", "same"]);
    expect(SIZE_PAIR_CHOICE_LABELS.left).toBe("Left is bigger");
    expect(SIZE_PAIR_CHOICE_LABELS.right).toBe("Right is bigger");
    expect(SIZE_PAIR_CHOICE_LABELS.same).toBe("About the same");
  });

  it("advances to the first ungraded pair on initial load and reload", () => {
    expect(nextUngradedPairIndex(SAMPLE_PAIRS, [])).toBe(0);
    expect(nextUngradedPairIndex(SAMPLE_PAIRS, ["sp-001"])).toBe(1);
    expect(nextUngradedPairIndex(SAMPLE_PAIRS, ["sp-001", "sp-002"])).toBe(2);
    expect(nextUngradedPairIndex(SAMPLE_PAIRS, ["sp-001", "sp-002", "sp-003"])).toBe(3);
  });

  it("builds safe slate paths and encoded grader headers", () => {
    expect(sizePairsPath(null)).toBe("/api/admin/ranking/size-pairs");
    expect(sizePairsPath("size-pairs-v1")).toBe("/api/admin/ranking/size-pairs?slate=size-pairs-v1");
    expect(sizePairsPicksPath("size-pairs-v1", "Alex Bain")).toBe(
      "/api/admin/ranking/size-pairs-picks?slate_id=size-pairs-v1&grader=Alex+Bain",
    );
    expect(sizePairsSlateFromSearch("?slate=size-pairs-v1")).toBe("size-pairs-v1");
    expect(sizePairsSlateFromSearch("?slate=../../etc")).toBeNull();
    expect(sizePairsInit("Alex Bain")).toEqual({
      headers: { "X-Grader-Name": "Alex%20Bain" },
    });
    expect(sizePairsInit("   ")).toBeUndefined();
    expect(sizePairKindLabel("game")).toBe("Game");
    expect(sizePairKindLabel("team")).toBe("Team");
    expect(sizePairKindLabel("market")).toBe("Market");
  });

  it("page wires required GA4 hooks, ignores key repeat, supports undo and unblinded end summary only after 100", () => {
    const pageSrc = fs.readFileSync(
      path.join(__dirname, "../../../app/grade/size-pairs/page.tsx"),
      "utf-8",
    );
    expect(pageSrc).toContain("usePageTracking(");
    expect(pageSrc).toContain("useScrollDepth(");
    expect(pageSrc).toContain("useEngagementTime(");
    expect(pageSrc).toContain("Which of these two is bigger?");
    expect(pageSrc).toContain("if (e.repeat) return;");
    expect(pageSrc).toContain("Undo last pick");
    expect(pageSrc).toContain("/api/admin/ranking/size-pairs-picks/undo");
    expect(pageSrc).toContain("Where you and the score differed");
    expect(pageSrc).toContain("About the same");
    expect(pageSrc).toContain("Gap {d.score_gap.toFixed(1)} points");
    expect(pageSrc).toContain("if (!deck || !allDone || !cleanGrader) return;");
    const withoutComments = pageSrc.replace(/\/\*[\s\S]*?\*\//g, "");
    expect(withoutComments).not.toMatch(/\bpts\b/);
    expect(withoutComments).not.toMatch(/#[0-9a-fA-F]{3,8}\b/);
    expect(withoutComments).not.toMatch(/\bdark:/);
  });
});
