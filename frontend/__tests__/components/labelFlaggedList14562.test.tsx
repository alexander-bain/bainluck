/**
 * #14562 Item 3 — Daily Drop & Fix worklist on /grade/label/results and resolved
 * flag banner on /grade/label.
 */

import fs from "node:fs";
import path from "node:path";

describe("#14562 Item 3 flagged list & resolved banner", () => {
  test("/grade/label renders flagged-resolved-banner when helper has fixed cards", () => {
    const labelPageSrc = fs.readFileSync(
      path.resolve(__dirname, "../../app/grade/label/page.tsx"),
      "utf8",
    );
    expect(labelPageSrc).toContain("flaggedResolvedMessage");
    expect(labelPageSrc).toContain("flagged-resolved-banner");
  });

  test("/grade/label/results renders Daily Drop & Fix list with status badge and issue copy button", () => {
    const resultsPageSrc = fs.readFileSync(
      path.resolve(__dirname, "../../app/grade/label/results/page.tsx"),
      "utf8",
    );
    expect(resultsPageSrc).toContain("Daily Drop &amp; Fix list");
    expect(resultsPageSrc).toContain("Copy issue text");
    expect(resultsPageSrc).toContain("flagged-day-");
    expect(resultsPageSrc).toContain("helpers_agreed");
    expect(resultsPageSrc).toContain("agreed");
    expect(resultsPageSrc).toContain("status_label");
    // Copied indicator only fires after navigator.clipboard.writeText resolves.
    expect(resultsPageSrc).toContain("if (typeof navigator === \"undefined\" || !navigator.clipboard?.writeText)");
    expect(resultsPageSrc).toContain("await navigator.clipboard.writeText(dayList.issue_markdown);\n      setCopiedDay(dayList.day);");
  });
});
