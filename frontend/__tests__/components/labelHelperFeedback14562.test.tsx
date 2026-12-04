/**
 * #14562 Item 2 + stale refusal rendering on /grade/label:
 * immediate 1-line check feedback, check-accuracy score, consecutive day streak,
 * and plain "No fresh cards to check yet" banner.
 */

import fs from "node:fs";
import path from "node:path";

describe("#14562 Item 2 & stale banner on /grade/label", () => {
  test("page renders dailyStatusMessage, dailyStreak, running checkScore, and immediate check feedback after answering", () => {
    const labelPageSrc = fs.readFileSync(
      path.resolve(__dirname, "../../app/grade/label/page.tsx"),
      "utf8",
    );
    expect(labelPageSrc).toContain("dailyStatusMessage");
    expect(labelPageSrc).toContain("dailyStreak");
    expect(labelPageSrc).toContain("checkScore");
    expect(labelPageSrc).toContain("lastCheckFeedback");
    expect(labelPageSrc).toContain("Hidden test cards:");
    expect(labelPageSrc).toContain("in a row");
    expect(labelPageSrc).toContain("Last card: {lastCheckFeedback.line}");
    expect(labelPageSrc).toContain("gap-x-3 gap-y-1");
    expect(labelPageSrc).not.toContain("Check score");
    expect(labelPageSrc).not.toContain("expected_answer before");
  });
});
