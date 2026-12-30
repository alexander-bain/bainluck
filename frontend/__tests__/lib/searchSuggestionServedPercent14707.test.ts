import { readFileSync } from "node:fs";
import path from "node:path";

import { futuresAnswer, outcomePercent } from "@/lib/searchSuggestionDisplay";
import type { TypeaheadSuggestion } from "@/lib/api";

const row: TypeaheadSuggestion = {
  type: "futures",
  text: "Championship Winner",
  market_id: 1,
  top_outcomes: [
    { name: "Alpha", probability: 0.195, rendered_percent: 19, movement: null },
    { name: "Beta", probability: 0.154999, rendered_percent: 16, movement: null },
  ],
};

describe("#14707 search suggestions print the server's whole percent", () => {
  it("prints the served percent even where rounding the probability differs", () => {
    const answer = futuresAnswer(row)!;
    expect(outcomePercent(answer.leader)).toBe(19);
    expect(outcomePercent(answer.second!)).toBe(16);
  });

  it("rounds the probability only when no percent was served", () => {
    expect(outcomePercent({ name: "Alpha", probability: 0.195, movement: null })).toBe(20);
    expect(
      outcomePercent({ name: "Alpha", probability: 0.154, rendered_percent: null, movement: null }),
    ).toBe(15);
  });

  it.each(["components/SearchBar.tsx", "components/MobileSearchOverlay.tsx"])(
    "%s never rounds a leader or runner-up itself",
    (file) => {
      const code = readFileSync(path.join(process.cwd(), file), "utf8");
      expect(code).toContain("outcomePercent(leader)");
      expect(code).toContain("outcomePercent(second)");
      expect(code).not.toMatch(/toPercent\((leader|second)\b/);
    },
  );
});
