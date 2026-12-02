/**
 * #14199 Done when #2 — keep the first-run checklist ("Start anywhere"),
 * its "Done" footer, the "Getting started" banner in My Stuff, and step top bars
 * free of `.lineLimit(1)` / `.minimumScaleFactor` truncation across ordinary
 * and accessibility Dynamic Type sizes.
 */

import { readFileSync } from "fs";
import { join } from "path";

const REPO_ROOT = join(__dirname, "../../..");
const CHECKLIST_VIEW = join(
  REPO_ROOT,
  "ios/Bain Luck/Bain Luck/Views/FirstRunChecklistView364A.swift"
);

function sliceSection(source: string, startMarker: string, endMarker: string): string {
  const start = source.indexOf(startMarker);
  const end = source.indexOf(endMarker, start);
  if (start < 0 || end <= start) {
    throw new Error(`Could not locate section '${startMarker}' -> '${endMarker}'`);
  }
  return source.slice(start, end);
}

describe("#14199: first-run checklist and Getting started rows wrap at all Dynamic Type sizes", () => {
  const source = readFileSync(CHECKLIST_VIEW, "utf8");

  it("removes .minimumScaleFactor and single-line title clamps from FirstRunChecklistView364A.standardRow & doneFooter", () => {
    const standardRow = sliceSection(
      source,
      "private func standardRow(",
      "private func rowStatusIcon("
    );
    expect(standardRow).not.toContain(".minimumScaleFactor(");
    expect(standardRow).toContain(".fixedSize(horizontal: false, vertical: true)");
    expect(standardRow).not.toContain("Text(row.title)\n                                .font(.subheadline.weight(.semibold))\n                                .foregroundStyle(isRowLit ? DS.textPrimary : DS.textSecondaryReadable)\n                                .lineLimit(1)");

    const doneFooter = sliceSection(
      source,
      "private var doneFooter:",
      "/// Compact dismissible checklist"
    );
    expect(doneFooter).not.toContain(".minimumScaleFactor(");
    expect(doneFooter).not.toContain(".lineLimit(dynamicTypeSize.isAccessibilitySize ? nil : 1)");
  });

  it("removes single-line & scale clamps from MyStuffChecklistBanner364A", () => {
    const banner = sliceSection(
      source,
      "struct MyStuffChecklistBanner364A:",
      "struct MyStuffWithChecklistPreview364A:"
    );
    expect(banner).not.toContain(".minimumScaleFactor(");
    expect(banner).not.toContain(".lineLimit(");
    expect(banner).toContain("Getting started");
    expect(banner).toContain(".fixedSize(horizontal: false, vertical: true)");
  });

  it("removes single-line & scale clamps from StepTopBar364A", () => {
    const topBar = sliceSection(
      source,
      "private struct StepTopBar364A:",
      "/// Flow wrapping layout"
    );
    expect(topBar).not.toContain(".minimumScaleFactor(");
    expect(topBar).not.toContain(".lineLimit(");
    expect(topBar).toContain(".fixedSize(horizontal: false, vertical: true)");
  });
});
