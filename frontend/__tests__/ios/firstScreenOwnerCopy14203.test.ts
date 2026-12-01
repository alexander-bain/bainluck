/**
 * #14203 (Decision 527: B) — First-run screen ("Start anywhere") shows the
 * owner's three verbatim lines in order across every Dynamic Type size,
 * removes the 1736 Butler quote from that screen while keeping its text in
 * FirstRunChecklistModels364A, and preserves typography + no-truncation guards.
 */

import { readFileSync } from "fs";
import { join } from "path";

const REPO_ROOT = join(__dirname, "../../..");
const CHECKLIST_MODELS = join(
  REPO_ROOT,
  "ios/Bain Luck/Bain Luck/Utilities/FirstRunChecklistModels364A.swift"
);
const CHECKLIST_VIEW = join(
  REPO_ROOT,
  "ios/Bain Luck/Bain Luck/Views/FirstRunChecklistView364A.swift"
);

const EXPECTED_LINE_1 =
  "What the world thinks will happen, as one clear percentage.";
const EXPECTED_LINE_2 = "Probability, NOT betting.";
const EXPECTED_LINE_3 =
  "It's just fun to see blended probabilities from public algorithms, sportsbooks, and prediction markets.";

function sliceSection(
  source: string,
  startMarker: string,
  endMarker: string
): string {
  const start = source.indexOf(startMarker);
  const end = source.indexOf(endMarker, start);
  if (start < 0 || end <= start) {
    throw new Error(
      `Could not locate section '${startMarker}' -> '${endMarker}'`
    );
  }
  return source.slice(start, end);
}

describe("#14203: first screen owner copy verbatim across all sizes", () => {
  const modelsSrc = readFileSync(CHECKLIST_MODELS, "utf8");
  const viewSrc = readFileSync(CHECKLIST_VIEW, "utf8");

  it("pins all three verbatim owner lines in order in FirstRunChecklistModels364A and keeps butlerQuote defined", () => {
    const line1Decl = `static let firstScreenOwnerLine1 = "${EXPECTED_LINE_1}"`;
    const line2Decl = `static let firstScreenOwnerLine2 = "${EXPECTED_LINE_2}"`;
    const line3Decl = `static let firstScreenOwnerLine3 = "${EXPECTED_LINE_3}"`;

    const idx1 = modelsSrc.indexOf(line1Decl);
    const idx2 = modelsSrc.indexOf(line2Decl);
    const idx3 = modelsSrc.indexOf(line3Decl);

    expect(idx1).toBeGreaterThan(-1);
    expect(idx2).toBeGreaterThan(idx1);
    expect(idx3).toBeGreaterThan(idx2);

    // Done-when #2: quote text stays in the app, only removed from first screen view.
    expect(modelsSrc).toContain(
      'static let butlerQuote = "\\u{201C}Probability is the very guide of life.\\u{201D} Joseph Butler, 1736"'
    );
  });

  it("renders only 'Start anywhere' plus those three lines in headerBlock across every Dynamic Type size", () => {
    expect(viewSrc).not.toContain("butlerQuote");
    expect(viewSrc).not.toContain("Joseph Butler");
    expect(viewSrc).not.toContain("1736");

    const headerBlock = sliceSection(
      viewSrc,
      "private var headerBlock: some View {",
      "private var rowsCard: some View {"
    );

    const textMatches = headerBlock.match(/\bText\(/g) ?? [];
    expect(textMatches).toHaveLength(4);

    const idxStartAnywhere = headerBlock.indexOf('Text("Start anywhere")');
    const idx1 = headerBlock.indexOf(
      "Text(FirstRunChecklistContent364A.firstScreenOwnerLine1)"
    );
    const idx2 = headerBlock.indexOf(
      "Text(FirstRunChecklistContent364A.firstScreenOwnerLine2)"
    );
    const idx3 = headerBlock.indexOf(
      "Text(FirstRunChecklistContent364A.firstScreenOwnerLine3)"
    );

    expect(idxStartAnywhere).toBeGreaterThan(-1);
    expect(idx1).toBeGreaterThan(idxStartAnywhere);
    expect(idx2).toBeGreaterThan(idx1);
    expect(idx3).toBeGreaterThan(idx2);

    // Hierarchy: Line 1 largest (.callout), then Line 2 (.subheadline), Line 3 (.footnote).
    // Done-when #3: none lighter than DS.textSecondaryReadable; Line 1 primary.
    expect(headerBlock).toContain(
      "Text(FirstRunChecklistContent364A.firstScreenOwnerLine1)\n                .font(.callout.weight(.semibold))\n                .foregroundStyle(DS.textPrimary)"
    );
    expect(headerBlock).toContain(
      "Text(FirstRunChecklistContent364A.firstScreenOwnerLine2)\n                .font(.subheadline.weight(.semibold))\n                .foregroundStyle(DS.textPrimary)"
    );
    expect(headerBlock).toContain(
      "Text(FirstRunChecklistContent364A.firstScreenOwnerLine3)\n                .font(.footnote)\n                .foregroundStyle(DS.textSecondaryReadable)"
    );

    // Done-when #4: no hidden accessibility threshold, no single-line clamp, no shrink factor.
    expect(headerBlock).not.toContain("dynamicTypeSize <");
    expect(headerBlock).not.toContain(".lineLimit(");
    expect(headerBlock).not.toContain(".minimumScaleFactor(");
    expect(headerBlock).not.toContain("DS.textTertiary");
    expect(headerBlock).not.toContain("DS.textMuted");
  });
});
