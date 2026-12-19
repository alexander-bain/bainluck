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

  test("53 Call 379 + 63/65/66/69 subjects: 35 no-words refused and 18 real kept identically by shared rule and Search Eval", () => {
    expect(cases).toHaveLength(53);
    expect(cases.filter((c) => c.no_words)).toHaveLength(35);
    expect(cases.filter((c) => !c.no_words)).toHaveLength(18);

    for (const entry of cases) {
      expect(isPlaceholderCardText(entry.subject)).toBe(entry.no_words);
      expect(isBlankOrPlaceholderSearchText(entry.subject)).toBe(entry.no_words);
    }
    for (const extraBad of ["<<title>>", "＜headline＞", "&lt;empty&gt;", "TBD/N/A"]) {
      expect(isPlaceholderCardText(extraBad)).toBe(true);
    }
    for (const numericKeep of ["<2.5 goals", "&lt;3.5 goals", "<3.5>", "7/10", "50/50", "O/U 45.5"]) {
      expect(isPlaceholderCardText(numericKeep)).toBe(false);
    }
  });
});
