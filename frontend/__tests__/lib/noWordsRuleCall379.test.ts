import fs from "node:fs";
import path from "node:path";

import { isBlankOrPlaceholderSearchText } from "@/lib/searchEval";
import { isPlaceholderCardText } from "@/lib/text/noWordsRule";

interface Call379Case {
  subject: string;
  no_words: boolean;
}

describe("Call 379 items 1–2 (#14562) — shared no-words rule case file and Searches parity", () => {
  const casesPath = path.resolve(__dirname, "../../../shared/text/no_words_cases_call379.json");
  const cases = JSON.parse(fs.readFileSync(casesPath, "utf8")) as Call379Case[];

  test("49 Call 379 subjects: 31 no-words refused and 18 real kept identically by shared rule and Search Eval", () => {
    expect(cases).toHaveLength(49);
    expect(cases.filter((c) => c.no_words)).toHaveLength(31);
    expect(cases.filter((c) => !c.no_words)).toHaveLength(18);

    for (const entry of cases) {
      expect(isPlaceholderCardText(entry.subject)).toBe(entry.no_words);
      expect(isBlankOrPlaceholderSearchText(entry.subject)).toBe(entry.no_words);
    }
  });
});
