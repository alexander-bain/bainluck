/**
 * #14822 Row 07 (Decision 761: B + Checker's 7 missing first-party types +
 * personalization purposes) — Every shipping Apple target's `PrivacyInfo.xcprivacy`
 * declares each data type sent by our own code, marks every account-linkable
 * kind as `Linked = true`, includes `ProductPersonalization` where behavior or
 * setup inputs personalize Discover, and names the Swift sender file(s) for
 * every declared data type.
 */

import { readFileSync } from "fs";
import { join } from "path";

const REPO_ROOT = join(__dirname, "..", "..", "..");
const IOS = join(REPO_ROOT, "ios", "Bain Luck");
const APP_DIR = join(IOS, "Bain Luck");
const WATCH_DIR = join(IOS, "BainLuckWatch Watch App");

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

interface SenderProof {
  /** Relative path from the target directory. */
  file: string;
  /** Literal code snippet proving this target sends/collects this data type. */
  marker: string;
}

interface DataTypeSpec {
  dataType: string;
  linked: boolean;
  tracking: boolean;
  purposes: string[];
  senders: SenderProof[];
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
  let bodyEnd = -1;
  const tagRegex = /<\/?array\b[^>]*>/g;
  tagRegex.lastIndex = bodyStart;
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

const APP_SPEC: DataTypeSpec[] = [
  {
    dataType: "NSPrivacyCollectedDataTypeUserID",
    linked: true,
    tracking: false,
    purposes: [
      "NSPrivacyCollectedDataTypePurposeAppFunctionality",
      "NSPrivacyCollectedDataTypePurposeAnalytics",
    ],
    senders: [
      {
        file: "Services/AnalyticsService.swift",
        marker: "Analytics.setUserID(userId)",
      },
      {
        file: "Services/AnalyticsService.swift",
        marker: "Crashlytics.crashlytics().setUserID(userId)",
      },
      {
        file: "Services/APIClient.swift",
        marker: "body[\"user_id\"] = String(userId)",
      },
    ],
  },
  {
    dataType: "NSPrivacyCollectedDataTypeEmailAddress",
    linked: true,
    tracking: false,
    purposes: ["NSPrivacyCollectedDataTypePurposeAppFunctionality"],
    senders: [
      {
        file: "Services/AuthManager.swift",
        marker: "APIClient.shared.signInWithApple(",
      },
    ],
  },
  {
    dataType: "NSPrivacyCollectedDataTypeName",
    linked: true,
    tracking: false,
    purposes: ["NSPrivacyCollectedDataTypePurposeAppFunctionality"],
    senders: [
      {
        file: "Services/AuthManager.swift",
        marker: "firstName: firstName,",
      },
      {
        file: "Views/BugReportView.swift",
        marker: "\"user_name\": userName,",
      },
    ],
  },
  {
    dataType: "NSPrivacyCollectedDataTypeProductInteraction",
    linked: true,
    tracking: false,
    purposes: [
      "NSPrivacyCollectedDataTypePurposeAnalytics",
      "NSPrivacyCollectedDataTypePurposeAppFunctionality",
      "NSPrivacyCollectedDataTypePurposeProductPersonalization",
    ],
    senders: [
      {
        file: "Services/APIClient.swift",
        marker: "postEncodableWithProvenance(\"/api/feed/interactions\"",
      },
      {
        file: "Services/AnalyticsService.swift",
        marker: "Analytics.logEvent(name, parameters:",
      },
    ],
  },
  {
    dataType: "NSPrivacyCollectedDataTypeOtherUsageData",
    linked: true,
    tracking: false,
    purposes: [
      "NSPrivacyCollectedDataTypePurposeAnalytics",
      "NSPrivacyCollectedDataTypePurposeAppFunctionality",
    ],
    senders: [
      {
        file: "Services/AnonymousFunnelCounts608A.swift",
        marker: "https://api.bainluck.com/api/funnel/count",
      },
      {
        file: "Services/WatchTelemetryReceiver.swift",
        marker: "AnalyticsService.log(event.kind.rawValue",
      },
    ],
  },
  {
    dataType: "NSPrivacyCollectedDataTypeCrashData",
    linked: true,
    tracking: false,
    purposes: ["NSPrivacyCollectedDataTypePurposeAppFunctionality"],
    senders: [
      {
        file: "Services/AnalyticsService.swift",
        marker: "Crashlytics.crashlytics().setUserID(userId)",
      },
      {
        file: "Diagnostics12309/MetricKitForwarder12309.swift",
        marker: "var request = URLRequest(url: url)",
      },
      {
        file: "Services/AnonymousLifecycleCounts424A.swift",
        marker: "https://api.bainluck.com/api/telemetry/anonymous-counts",
      },
    ],
  },
  {
    dataType: "NSPrivacyCollectedDataTypePerformanceData",
    linked: true,
    tracking: false,
    purposes: [
      "NSPrivacyCollectedDataTypePurposeAnalytics",
      "NSPrivacyCollectedDataTypePurposeAppFunctionality",
    ],
    senders: [
      {
        file: "Services/ScreenTiming.swift",
        marker: "AnalyticsService.log(\"screen_timing\"",
      },
      {
        file: "Services/WatchTelemetryReceiver.swift",
        marker: "AnalyticsService.log(event.kind.rawValue",
      },
      {
        file: "Diagnostics12309/MetricKitForwarder12309.swift",
        marker: "var request = URLRequest(url: url)",
      },
    ],
  },
  {
    dataType: "NSPrivacyCollectedDataTypeOtherDiagnosticData",
    linked: true,
    tracking: false,
    purposes: ["NSPrivacyCollectedDataTypePurposeAppFunctionality"],
    senders: [
      {
        file: "Services/AnalyticsService.swift",
        marker: "Crashlytics.crashlytics().setUserID(userId)",
      },
      {
        file: "Diagnostics12309/MetricKitForwarder12309.swift",
        marker: "var request = URLRequest(url: url)",
      },
      {
        file: "Views/BugReportView.swift",
        marker: "BugReportSubmission(",
      },
    ],
  },
  {
    dataType: "NSPrivacyCollectedDataTypeDeviceID",
    linked: true,
    tracking: false,
    purposes: [
      "NSPrivacyCollectedDataTypePurposeAppFunctionality",
      "NSPrivacyCollectedDataTypePurposeProductPersonalization",
    ],
    senders: [
      {
        file: "Services/APIClient.swift",
        marker: "request.setValue(sessionId, forHTTPHeaderField: \"x-session-id\")",
      },
      {
        file: "Services/APIClient.swift",
        marker: "post(\"/api/notifications/register\", body: body)",
      },
      {
        file: "Services/PushDeviceClient254A.swift",
        marker: ".appendingPathComponent(\"api/devices\")",
      },
    ],
  },
  {
    dataType: "NSPrivacyCollectedDataTypeSearchHistory",
    linked: true,
    tracking: false,
    purposes: [
      "NSPrivacyCollectedDataTypePurposeAppFunctionality",
      "NSPrivacyCollectedDataTypePurposeAnalytics",
    ],
    senders: [
      {
        file: "Services/APIClient.swift",
        marker: "return try await fetch(\"/api/events/search\", query: q)",
      },
      {
        file: "Services/AnalyticsService.swift",
        marker: "nonisolated static func trackSearch(",
      },
    ],
  },
  {
    dataType: "NSPrivacyCollectedDataTypeCoarseLocation",
    linked: true,
    tracking: false,
    purposes: [
      "NSPrivacyCollectedDataTypePurposeAppFunctionality",
      "NSPrivacyCollectedDataTypePurposeProductPersonalization",
    ],
    senders: [
      {
        file: "ViewModels/OnboardingViewModel.swift",
        marker: "homeLocation:",
      },
      {
        file: "Services/APIClient.swift",
        marker: "fetch(\"/api/me/teams/by-location\"",
      },
    ],
  },
  {
    dataType: "NSPrivacyCollectedDataTypeGameplayContent",
    linked: true,
    tracking: false,
    purposes: ["NSPrivacyCollectedDataTypePurposeAppFunctionality"],
    senders: [
      {
        file: "Views/DailyGameView12619.swift",
        marker: "boardAutoSender.sendFinishedGame(",
      },
      {
        file: "Services/DailyGameAppOpenCatchUpCall211.swift",
        marker: "catchUpTodayIfNeeded(",
      },
      {
        file: "Services/APIClient.swift",
        marker: "postEncodable(\"/api/guess/me/games\"",
      },
    ],
  },
  {
    dataType: "NSPrivacyCollectedDataTypeCustomerSupport",
    linked: true,
    tracking: false,
    purposes: ["NSPrivacyCollectedDataTypePurposeAppFunctionality"],
    senders: [
      {
        file: "Views/BugReportView.swift",
        marker: "BugReportSubmission(",
      },
      {
        file: "Services/APIClient.swift",
        marker: "postEncodable(\"/api/feedback/bug-report\"",
      },
    ],
  },
  {
    dataType: "NSPrivacyCollectedDataTypePhotosorVideos",
    linked: true,
    tracking: false,
    purposes: ["NSPrivacyCollectedDataTypePurposeAppFunctionality"],
    senders: [
      {
        file: "Views/BugReportView.swift",
        marker: "screenshotBase64: base64,",
      },
      {
        file: "Services/APIClient.swift",
        marker: "postEncodable(\"/api/feedback/bug-report\"",
      },
    ],
  },
  {
    dataType: "NSPrivacyCollectedDataTypeOtherUserContent",
    linked: true,
    tracking: false,
    purposes: [
      "NSPrivacyCollectedDataTypePurposeProductPersonalization",
      "NSPrivacyCollectedDataTypePurposeAppFunctionality",
    ],
    senders: [
      {
        file: "ViewModels/OnboardingViewModel.swift",
        marker: "rawInputs: buildRawInputs()",
      },
      {
        file: "Services/APIClient.swift",
        marker: "postEncodable(\"/api/me/onboarding\"",
      },
    ],
  },
];

const WATCH_SPEC: DataTypeSpec[] = [
  {
    dataType: "NSPrivacyCollectedDataTypeOtherUsageData",
    linked: true,
    tracking: false,
    purposes: ["NSPrivacyCollectedDataTypePurposeAnalytics"],
    senders: [
      {
        file: "WatchTelemetry.swift",
        marker: "WCSessionDelegate",
      },
    ],
  },
  {
    dataType: "NSPrivacyCollectedDataTypePerformanceData",
    linked: true,
    tracking: false,
    purposes: ["NSPrivacyCollectedDataTypePurposeAnalytics"],
    senders: [
      {
        file: "WatchTelemetry.swift",
        marker: "firstCardMS",
      },
    ],
  },
];

function verifyTargetManifestAndSenders(
  targetDir: string,
  expectedSpecs: DataTypeSpec[],
): void {
  const parsed = parsePrivacyCollection(
    readFileSync(join(targetDir, "PrivacyInfo.xcprivacy"), "utf8"),
  );
  expect(parsed.tracking).toBe(false);

  const byType = new Map(parsed.collectedTypes.map((item) => [item.dataType, item]));
  expect(byType.size).toBe(parsed.collectedTypes.length);
  expect(Array.from(byType.keys()).sort()).toEqual(
    expectedSpecs.map((s) => s.dataType).sort(),
  );

  for (const spec of expectedSpecs) {
    const entry = byType.get(spec.dataType);
    expect(entry).toBeDefined();
    expect(entry?.linked).toBe(spec.linked);
    expect(entry?.tracking).toBe(spec.tracking);
    expect([...(entry?.purposes ?? [])].sort()).toEqual([...spec.purposes].sort());

    expect(spec.senders.length).toBeGreaterThan(0);
    for (const sender of spec.senders) {
      const source = readFileSync(join(targetDir, sender.file), "utf8");
      expect(source).toContain(sender.marker);
    }
  }
}

describe("#14822 Row 07 — complete PrivacyInfo collected-data declarations and sender proofs", () => {
  test("main app declares all 15 account-linked types, personalization purposes, and verified sender files", () => {
    verifyTargetManifestAndSenders(APP_DIR, APP_SPEC);
  });

  test("Watch app forwards usage and timings to phone Analytics and declares both as linked with sender proofs", () => {
    verifyTargetManifestAndSenders(WATCH_DIR, WATCH_SPEC);
  });

  test.each(["BainLuckWidget", "BainLuckClip", "BainLuckComplication"])(
    "%s collects no first-party analytics, crash, or user-linked telemetry",
    (targetDir) => {
      const parsed = parsePrivacyCollection(
        readFileSync(join(IOS, targetDir, "PrivacyInfo.xcprivacy"), "utf8"),
      );
      expect(parsed.tracking).toBe(false);
      expect(parsed.collectedTypes).toEqual([]);
    },
  );
});
