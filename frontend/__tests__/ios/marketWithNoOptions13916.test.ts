/**
 * #13916 — iPhone's empty-options explanation matches Web/server's `NO_OPTIONS_NOTE`
 * verbatim, hides the EKG pulse and empty options chrome on both Atlas and legacy views.
 */
import * as fs from "fs";
import * as path from "path";

import { NO_OPTIONS_NOTE } from "@/lib/futuresDetailDisplay";

const REPO_ROOT = path.join(__dirname, "..", "..", "..");

describe("#13916 — iPhone market page with zero options", () => {
  const atlasSrc = fs.readFileSync(
    path.join(
      REPO_ROOT,
      "ios",
      "Bain Luck",
      "Bain Luck",
      "Components",
      "FuturesAtlasPresentation11666.swift",
    ),
    "utf8",
  );
  const legacySrc = fs.readFileSync(
    path.join(
      REPO_ROOT,
      "ios",
      "Bain Luck",
      "Bain Luck",
      "Views",
      "FuturesDetailView.swift",
    ),
    "utf8",
  );

  test("matches NO_OPTIONS_NOTE from frontend/lib/futuresDetailDisplay.ts verbatim", () => {
    expect(atlasSrc).toContain(`nonisolated static let noOptionsNote = "${NO_OPTIONS_NOTE}"`);
    expect(atlasSrc).toContain(
      'nonisolated static let noLongerOfferedNote = "This market is no longer offered."',
    );
  });

  test("Atlas headline card suppresses EKG pulse and shows empty-options note when outcomes are empty", () => {
    expect(atlasSrc).toContain("emptyOptionsMessage == nil, header.primaryDisplay.asOfText == nil");
    expect(atlasSrc).toContain("if let emptyOptionsMessage {");
    expect(atlasSrc).toContain('.accessibilityIdentifier("futures-no-options-note-13916")');
  });

  test("Legacy FuturesDetailView hides All Outcomes and sort chips when outcomes are empty", () => {
    expect(legacySrc).toContain(
      "if let emptyOptionsMessage = FuturesAtlasPresentation11666.emptyOptionsMessage(for: market)",
    );
    expect(legacySrc).toContain('.accessibilityIdentifier("futures-no-options-note-legacy-13916")');
  });
});
