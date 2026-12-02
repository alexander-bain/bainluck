/**
 * Decision 532: A (#14224) — "Morning Digest" toggle in Preferences shows ONLY
 * to the owner account (`GroupingMachineryGate12288.isOwnerUser`) until the
 * digest is rebuilt.
 *
 * Guards `ios/Bain Luck/Bain Luck/Views/PreferencesView.swift`:
 * 1. Defines `shouldShowMorningDigestRow14224` delegating to
 *    `GroupingMachineryGate12288.isOwnerUser`.
 * 2. Both `#if os(iOS)` and `#else` branches of `notificationsSection` gate
 *    `morningDigestRow` through `shouldShowMorningDigestRow14224`.
 * 3. Neither branch regresses to a bare `if authManager.isAuthenticated` gate.
 * 4. `morningDigestRow` carries `.accessibilityIdentifier("preferences.morningDigestToggle")`.
 */

import { readFileSync } from "fs";
import { join } from "path";

const REPO_ROOT = join(__dirname, "../../..");
const PREFERENCES_VIEW = join(
  REPO_ROOT,
  "ios/Bain Luck/Bain Luck/Views/PreferencesView.swift"
);

describe("Morning Digest owner-only gate (#14224 / Decision 532: A)", () => {
  const source = readFileSync(PREFERENCES_VIEW, "utf8");

  it("defines shouldShowMorningDigestRow14224 using GroupingMachineryGate12288.isOwnerUser", () => {
    const helperMatch = source.match(
      /static func shouldShowMorningDigestRow14224\([\s\S]*?\)\s*->\s*Bool\s*\{([\s\S]*?)^\s{4}\}/m
    );
    expect(helperMatch).not.toBeNull();
    const body = helperMatch![1];
    expect(body).toContain("isAuthenticated");
    expect(body).toContain("GroupingMachineryGate12288.isOwnerUser(user)");
  });

  it("gates morningDigestRow in both iOS and non-iOS branches of notificationsSection", () => {
    const sectionMatch = source.match(
      /private var notificationsSection:\s*some View\s*\{([\s\S]*?)^\s{4}\}/m
    );
    expect(sectionMatch).not.toBeNull();
    const sectionBody = sectionMatch![1];

    const gateCalls =
      sectionBody.match(/Self\.shouldShowMorningDigestRow14224\(/g) ?? [];
    expect(gateCalls).toHaveLength(2);

    const morningDigestCalls = sectionBody.match(/morningDigestRow/g) ?? [];
    expect(morningDigestCalls).toHaveLength(2);

    expect(sectionBody).not.toMatch(
      /if authManager\.isAuthenticated\s*\{[\s\S]*?morningDigestRow/
    );
  });

  it("tags morningDigestRow with preferences.morningDigestToggle", () => {
    const rowMatch = source.match(
      /private var morningDigestRow:\s*some View\s*\{([\s\S]*?)^\s{4}\}/m
    );
    expect(rowMatch).not.toBeNull();
    expect(rowMatch![1]).toContain(
      '.accessibilityIdentifier("preferences.morningDigestToggle")'
    );
  });
});
