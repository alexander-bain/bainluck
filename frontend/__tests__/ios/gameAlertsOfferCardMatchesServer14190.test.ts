/**
 * #14190 Done when #2 — keep the contextual "Want game alerts?" card
 * (`GameAlertsOfferCard295A`, also shown after Follow) aligned with the
 * plain-alert triggers `dispatch_game_alerts` actually sends, and naming
 * the real action ("pin a game").
 *
 * Reads `backend/app/services/apns_alert.py` (`AlertTriggerKind = Literal[...]`)
 * and `ios/Bain Luck/Bain Luck/Components/GameAlertsPrompt295A.swift`.
 */

import { readFileSync } from "fs";
import { join } from "path";

const REPO_ROOT = join(__dirname, "../../..");
const BACKEND_APNS_ALERT = join(REPO_ROOT, "backend/app/services/apns_alert.py");
const IOS_ALERTS_PROMPT = join(
  REPO_ROOT,
  "ios/Bain Luck/Bain Luck/Components/GameAlertsPrompt295A.swift"
);

function extractBackendAlertTriggerKinds(pySource: string): string[] {
  const match = pySource.match(/AlertTriggerKind\s*=\s*Literal\[([^\]]+)\]/);
  if (!match) {
    throw new Error("Could not find AlertTriggerKind = Literal[...] in apns_alert.py");
  }
  return Array.from(match[1].matchAll(/"([^"]+)"/g), (m) => m[1]).sort();
}

describe("#14190: GameAlertsOfferCard295A promises pinned-game alerts only", () => {
  const backendSource = readFileSync(BACKEND_APNS_ALERT, "utf8");
  const promptSource = readFileSync(IOS_ALERTS_PROMPT, "utf8");

  const cardStart = promptSource.indexOf("struct GameAlertsOfferCard295A");
  const cardEnd = promptSource.indexOf("struct GameAlertsInlinePageSlot295A");
  const cardSection =
    cardStart >= 0 && cardEnd > cardStart ? promptSource.slice(cardStart, cardEnd) : "";

  it("matches AlertTriggerKind trigger coverage (start, close_late, final) and names pinning a game", () => {
    const serverKinds = extractBackendAlertTriggerKinds(backendSource);
    expect(serverKinds).toEqual(["close_late", "final", "start"]);
    expect(cardSection.length).toBeGreaterThan(0);

    // Every server trigger kind is represented accurately in the offer card copy.
    expect(cardSection).toContain("starts");
    expect(cardSection).toContain("close late");
    expect(cardSection).toContain("finishes");

    // Render path must go through bodyCopy(for: subjectName), and every variant must tell readers to pin a game.
    expect(cardSection).toContain("Text(bodyCopy)");
    expect(cardSection).toContain("Self.bodyCopy(for: subjectName)");
    const bodyCopyMatch = cardSection.match(
      /static func bodyCopy\(for subjectName: String\?\) -> String \{([\s\S]*?)^\s{4}\}/m
    );
    expect(bodyCopyMatch).not.toBeNull();
    const returns = Array.from(bodyCopyMatch![1].matchAll(/return\s+"([^"]+)"/g), (m) => m[1]);
    expect(returns.length).toBe(2);
    for (const line of returns) {
      expect(/\bpin\b/i.test(line)).toBe(true);
    }

    // Both subject and generic variants tell readers to pin a game.
    expect(cardSection).toContain("Pin a \\(subjectName) game to know when it starts, gets close late, or finishes.");
    expect(cardSection).toContain("Pin a game to know when it starts, gets close late, or finishes.");
  });

  it("contains no promise that following a team/subject sends game alerts or big-move alerts", () => {
    for (const forbidden of [
      "games you follow",
      "follow or pin",
      "Know when \\(subjectName) games start",
      "Big moves",
      "15 points",
    ]) {
      expect(cardSection).not.toContain(forbidden);
    }
  });
});
