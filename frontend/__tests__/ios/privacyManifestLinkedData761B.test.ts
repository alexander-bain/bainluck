/**
 * #14822 Row 07 (Decision 761: B) — Every shipping Apple target that sends
 * analytics, usage, crash, performance, or diagnostic data capable of carrying
 * a signed-in account's ID must declare those data types as linked (`Linked = true`)
 * in that target's `PrivacyInfo.xcprivacy`.
 */

import { readFileSync } from "fs";
import { join } from "path";

const REPO_ROOT = join(__dirname, "..", "..", "..");
const IOS = join(REPO_ROOT, "ios", "Bain Luck");

interface DeclaredCollectedDataType {
  dataType: string;
  linked: boolean;
  tracking: boolean;
  purposes: string[];
}

interface ParsedPrivacyCollection {
  tracking: boolean;
  collectedTypes: DeclaredCollectedDataType[];
}

export function parsePrivacyCollection(xml: string): ParsedPrivacyCollection {
  const trackingMatch = xml.match(
    /<key>NSPrivacyTracking<\/key>\s*<(true|false)\s*\/>/,
  );
  const tracking = trackingMatch?.[1] === "true";

  const keyToken = "<key>NSPrivacyCollectedDataTypes</key>";
  const keyIdx = xml.indexOf(keyToken);
  if (keyIdx === -1) {
    return { tracking, collectedTypes: [] };
  }
  const rest = xml.slice(keyIdx + keyToken.length);
  const openTagMatch = rest.match(/^\s*(<array\s*\/>|<array>)/);
  if (!openTagMatch || openTagMatch[1] !== "<array>") {
    return { tracking, collectedTypes: [] };
  }
  const bodyStart = rest.indexOf("<array>") + "<array>".length;
  let depth = 1;
  let cursor = bodyStart;
  let bodyEnd = -1;
  const tagRegex = /<\/?array\b[^>]*>/g;
  tagRegex.lastIndex = cursor;
  while (depth > 0) {
    const tagMatch = tagRegex.exec(rest);
    if (!tagMatch) break;
    const tag = tagMatch[0];
    if (tag.endsWith("/>")) continue;
    if (tag.startsWith("</")) {
      depth -= 1;
      if (depth === 0) {
        bodyEnd = tagMatch.index;
        break;
      }
    } else {
      depth += 1;
    }
  }
  if (bodyEnd === -1) {
    return { tracking, collectedTypes: [] };
  }
  const sectionBody = rest.slice(bodyStart, bodyEnd);

  const collectedTypes: DeclaredCollectedDataType[] = [];
  const dictRegex = /<dict>([\s\S]*?)<\/dict>/g;
  for (const m of sectionBody.matchAll(dictRegex)) {
    const block = m[1];
    const typeMatch = block.match(
      /<key>NSPrivacyCollectedDataType<\/key>\s*<string>([^<]+)<\/string>/,
    );
    const linkedMatch = block.match(
      /<key>NSPrivacyCollectedDataTypeLinked<\/key>\s*<(true|false)\s*\/>/,
    );
    const itemTrackingMatch = block.match(
      /<key>NSPrivacyCollectedDataTypeTracking<\/key>\s*<(true|false)\s*\/>/,
    );
    const purposesSection = block.match(
      /<key>NSPrivacyCollectedDataTypePurposes<\/key>\s*<array>([\s\S]*?)<\/array>/,
    );
    const purposes: string[] = [];
    if (purposesSection) {
      for (const pm of purposesSection[1].matchAll(/<string>([^<]+)<\/string>/g)) {
        purposes.push(pm[1].trim());
      }
    }
    if (typeMatch) {
      collectedTypes.push({
        dataType: typeMatch[1].trim(),
        linked: linkedMatch?.[1] === "true",
        tracking: itemTrackingMatch?.[1] === "true",
        purposes,
      });
    }
  }

  return { tracking, collectedTypes };
}

describe("#14822 Row 07 (761: B) — account-linkable analytics, crash, and diagnostic manifests", () => {
  test("main app attaches account ID in AnalyticsService and declares all linked telemetry/crash types", () => {
    const analyticsSrc = readFileSync(
      join(IOS, "Bain Luck", "Services", "AnalyticsService.swift"),
      "utf8",
    );
    expect(analyticsSrc).toContain("Analytics.setUserID(userId)");
    expect(analyticsSrc).toContain("Crashlytics.crashlytics().setUserID(userId)");

    const parsed = parsePrivacyCollection(
      readFileSync(join(IOS, "Bain Luck", "PrivacyInfo.xcprivacy"), "utf8"),
    );
    expect(parsed.tracking).toBe(false);

    const byType = new Map(parsed.collectedTypes.map((item) => [item.dataType, item]));
    const requiredLinked: Record<string, string[]> = {
      NSPrivacyCollectedDataTypeUserID: [
        "NSPrivacyCollectedDataTypePurposeAppFunctionality",
        "NSPrivacyCollectedDataTypePurposeAnalytics",
      ],
      NSPrivacyCollectedDataTypeEmailAddress: [
        "NSPrivacyCollectedDataTypePurposeAppFunctionality",
      ],
      NSPrivacyCollectedDataTypeName: [
        "NSPrivacyCollectedDataTypePurposeAppFunctionality",
      ],
      NSPrivacyCollectedDataTypeProductInteraction: [
        "NSPrivacyCollectedDataTypePurposeAnalytics",
        "NSPrivacyCollectedDataTypePurposeAppFunctionality",
      ],
      NSPrivacyCollectedDataTypeOtherUsageData: [
        "NSPrivacyCollectedDataTypePurposeAnalytics",
        "NSPrivacyCollectedDataTypePurposeAppFunctionality",
      ],
      NSPrivacyCollectedDataTypeCrashData: [
        "NSPrivacyCollectedDataTypePurposeAppFunctionality",
      ],
      NSPrivacyCollectedDataTypePerformanceData: [
        "NSPrivacyCollectedDataTypePurposeAnalytics",
        "NSPrivacyCollectedDataTypePurposeAppFunctionality",
      ],
      NSPrivacyCollectedDataTypeOtherDiagnosticData: [
        "NSPrivacyCollectedDataTypePurposeAppFunctionality",
      ],
    };

    for (const [dataType, expectedPurposes] of Object.entries(requiredLinked)) {
      const entry = byType.get(dataType);
      expect(entry).toBeDefined();
      expect(entry?.linked).toBe(true);
      expect(entry?.tracking).toBe(false);
      for (const purpose of expectedPurposes) {
        expect(entry?.purposes).toContain(purpose);
      }
    }
  });

  test("Watch app forwards usage and timings to phone Analytics and declares both as linked", () => {
    const watchTelemetrySrc = readFileSync(
      join(IOS, "BainLuckWatch Watch App", "WatchTelemetry.swift"),
      "utf8",
    );
    expect(watchTelemetrySrc).toContain("WCSessionDelegate");

    const parsed = parsePrivacyCollection(
      readFileSync(
        join(IOS, "BainLuckWatch Watch App", "PrivacyInfo.xcprivacy"),
        "utf8",
      ),
    );
    expect(parsed.tracking).toBe(false);

    const byType = new Map(parsed.collectedTypes.map((item) => [item.dataType, item]));
    for (const dataType of [
      "NSPrivacyCollectedDataTypeOtherUsageData",
      "NSPrivacyCollectedDataTypePerformanceData",
    ]) {
      const entry = byType.get(dataType);
      expect(entry).toBeDefined();
      expect(entry?.linked).toBe(true);
      expect(entry?.tracking).toBe(false);
      expect(entry?.purposes).toContain("NSPrivacyCollectedDataTypePurposeAnalytics");
    }
  });

  test.each(["BainLuckWidget", "BainLuckClip", "BainLuckComplication"])(
    "%s has no analytics, crash, or account-linked telemetry",
    (targetDir) => {
      const parsed = parsePrivacyCollection(
        readFileSync(join(IOS, targetDir, "PrivacyInfo.xcprivacy"), "utf8"),
      );
      expect(parsed.tracking).toBe(false);
      expect(parsed.collectedTypes).toEqual([]);
    },
  );
});
