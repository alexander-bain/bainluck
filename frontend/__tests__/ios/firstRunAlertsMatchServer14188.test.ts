/**
 * #14188 Done when #3 — keep the first-run "Get a heads-up" sheet tied 1-to-1
 * to the plain-alert triggers `dispatch_game_alerts` actually sends.
 *
 * Reads `backend/app/services/apns_alert.py` (`AlertTriggerKind = Literal[...]`)
 * and `ios/Bain Luck/Bain Luck/Views/FirstRunChecklistView364A.swift`
 * (`FirstRunAlertTrigger364A` + `FirstRunAlertsStepView364A`) so adding/removing
 * an alert trigger on either side or re-introducing unbacked copy ("Big moves",
 * "Swings of 15 points", "teams you follow", "follow a team") fails CI.
 */

import { readFileSync } from "fs";
import { join } from "path";

const REPO_ROOT = join(__dirname, "../../..");
const BACKEND_APNS_ALERT = join(REPO_ROOT, "backend/app/services/apns_alert.py");
const IOS_CHECKLIST_VIEW = join(
  REPO_ROOT,
  "ios/Bain Luck/Bain Luck/Views/FirstRunChecklistView364A.swift"
);
const IOS_CHECKLIST_MODELS = join(
  REPO_ROOT,
  "ios/Bain Luck/Bain Luck/Utilities/FirstRunChecklistModels364A.swift"
);

function extractBackendAlertTriggerKinds(pySource: string): string[] {
  const match = pySource.match(/AlertTriggerKind\s*=\s*Literal\[([^\]]+)\]/);
  if (!match) {
    throw new Error("Could not find AlertTriggerKind = Literal[...] in apns_alert.py");
  }
  return Array.from(match[1].matchAll(/"([^"]+)"/g), (m) => m[1]).sort();
}

function extractSwiftFirstRunAlertTriggers(swiftSource: string): string[] {
  const blockMatch = swiftSource.match(
    /enum FirstRunAlertTrigger364A[\s\S]*?\{([\s\S]*?)^\}/m
  );
  if (!blockMatch) {
    throw new Error("Could not find enum FirstRunAlertTrigger364A in FirstRunChecklistView364A.swift");
  }
  return Array.from(
    blockMatch[1].matchAll(/case\s+[A-Za-z0-9_]+\s*=\s*"([^"]+)"/g),
    (m) => m[1]
  ).sort();
}

function extractSwiftFirstRunAlertTriggerSubtitles(swiftSource: string): Record<string, string> {
  const blockMatch = swiftSource.match(
    /enum FirstRunAlertTrigger364A[\s\S]*?var subtitle:\s*String\s*\{[\s\S]*?switch self\s*\{([\s\S]*?)^\s{8}\}/m
  );
  if (!blockMatch) {
    throw new Error("Could not find var subtitle switch in FirstRunAlertTrigger364A");
  }
  const subtitles: Record<string, string> = {};
  for (const m of blockMatch[1].matchAll(/case\s+\.([A-Za-z0-9_]+):\s*return\s*"([^"]+)"/g)) {
    subtitles[m[1]] = m[2];
  }
  return subtitles;
}

describe("#14188: first-run Get a heads-up screen matches server alert triggers", () => {
  const backendSource = readFileSync(BACKEND_APNS_ALERT, "utf8");
  const checklistViewSource = readFileSync(IOS_CHECKLIST_VIEW, "utf8");
  const checklistModelsSource = readFileSync(IOS_CHECKLIST_MODELS, "utf8");

  it("matches AlertTriggerKind in backend/app/services/apns_alert.py 1-to-1", () => {
    const serverKinds = extractBackendAlertTriggerKinds(backendSource);
    const uiKinds = extractSwiftFirstRunAlertTriggers(checklistViewSource);
    expect(serverKinds).toEqual(["close_late", "final", "start"]);
    expect(uiKinds).toEqual(serverKinds);
  });

  it("renders feature rows from FirstRunAlertTrigger364A.allCases using shipped alert labels and pinned-game subtitles", () => {
    expect(checklistViewSource).toContain("FirstRunAlertTrigger364A.allCases");
    expect(checklistViewSource).toContain('case .start: return "Starting now"');
    expect(checklistViewSource).toContain('case .closeLate: return "Close late"');
    expect(checklistViewSource).toContain('case .final: return "Final score"');
    expect(checklistViewSource).toContain("games you pin");
    expect(checklistViewSource).toContain(
      "Offered once more, the first time you follow or pin something."
    );

    const subtitles = extractSwiftFirstRunAlertTriggerSubtitles(checklistViewSource);
    expect(Object.keys(subtitles).sort()).toEqual(["closeLate", "final", "start"]);
    for (const [caseName, line] of Object.entries(subtitles)) {
      expect({ caseName, matchesPin: /\b(pin|pinned)\b/i.test(line) }).toEqual({
        caseName,
        matchesPin: true,
      });
    }
  });

  it("contains no unbacked big-move or followed-team alert promises", () => {
    const alertsSectionStart = checklistViewSource.indexOf("enum FirstRunAlertTrigger364A");
    const alertsSectionEnd = checklistViewSource.indexOf("// MARK: - Tap-nothing");
    expect(alertsSectionStart).toBeGreaterThan(-1);
    expect(alertsSectionEnd).toBeGreaterThan(alertsSectionStart);
    const alertsSection = checklistViewSource.slice(alertsSectionStart, alertsSectionEnd);

    for (const forbidden of [
      "Big moves",
      "Swings of 15",
      "bigMoveThresholdPoints",
      "teams you follow",
      "follow a team",
      "Tipoff and kickoff",
      "Up 33 points",
      "offered again when you pin a game",
    ]) {
      expect(alertsSection).not.toContain(forbidden);
    }

    expect(checklistModelsSource).not.toContain("bigMoveThresholdPoints");
  });
});
