/**
 * #14863 (Call 166) — Ensure every `MARKETING_VERSION` in Xcode's project.pbxproj
 * passes both Swift anonymous telemetry sanitizers (`AnonymousFunnelCounts608A` and
 * `AnonymousLifecycleCounts424A`) and the backend funnel validator unchanged.
 *
 * A two-part version like `"1.1"` fails `parts.count == 3` in
 * `AnonymousFunnelCounts608A.sanitizedAppVersion` (filing every new install/game step
 * under `"0.0.0"`). Only three numeric parts (e.g. `"1.1.0"`) pass unchanged.
 */

import { readFileSync } from "fs";
import { join } from "path";

const REPO_ROOT = join(__dirname, "../../..");
const PBXPROJ_PATH = join(
  REPO_ROOT,
  "ios/Bain Luck/Bain Luck.xcodeproj/project.pbxproj"
);
const FUNNEL_SWIFT_PATH = join(
  REPO_ROOT,
  "ios/Bain Luck/Bain Luck/Services/AnonymousFunnelCounts608A.swift"
);
const LIFECYCLE_SWIFT_PATH = join(
  REPO_ROOT,
  "ios/Bain Luck/Bain Luck/Services/AnonymousLifecycleCounts424A.swift"
);
const FUNNEL_ROUTE_PATH = join(REPO_ROOT, "backend/app/routes/funnel.py");

function sanitizeFunnelVersion(raw: string): string {
  const trimmed = raw.trim();
  const parts = trimmed.split(".");
  if (
    parts.length !== 3 ||
    !parts.every((p) => p.length >= 1 && p.length <= 4 && /^\d+$/.test(p))
  ) {
    return "0.0.0";
  }
  return trimmed;
}

function sanitizeLifecycleVersion(raw: string): string {
  const trimmed = raw.trim();
  const filtered = trimmed
    .split("")
    .filter((ch) => (ch >= "0" && ch <= "9") || ch === ".")
    .join("")
    .slice(0, 16);
  return filtered.length === 0 ? "unknown" : filtered;
}

describe("#14863 MARKETING_VERSION telemetry sanitizer guard", () => {
  const pbxproj = readFileSync(PBXPROJ_PATH, "utf8");
  const funnelSwift = readFileSync(FUNNEL_SWIFT_PATH, "utf8");
  const lifecycleSwift = readFileSync(LIFECYCLE_SWIFT_PATH, "utf8");
  const funnelRoute = readFileSync(FUNNEL_ROUTE_PATH, "utf8");

  const versions = Array.from(
    pbxproj.matchAll(/MARKETING_VERSION\s*=\s*([^;\n]+);/g),
    (m) => m[1].trim().replace(/^"|"$/g, "")
  );

  test("project.pbxproj defines a uniform MARKETING_VERSION across all configurations", () => {
    expect(versions.length).toBeGreaterThanOrEqual(20);
    expect(new Set(versions).size).toBe(1);
    expect(versions[0]).toBe("1.1.0");
  });

  test("Swift sanitizers keep their documented rules and accept MARKETING_VERSION unchanged", () => {
    expect(funnelSwift).toContain("guard parts.count == 3");
    expect(funnelSwift).toContain('(1...4).contains(part.count)');
    expect(lifecycleSwift).toContain('CharacterSet(charactersIn: "0123456789.")');
    expect(lifecycleSwift).toContain(".prefix(16)");

    const marketingVersion = versions[0];
    expect(sanitizeFunnelVersion(marketingVersion)).toBe(marketingVersion);
    expect(sanitizeLifecycleVersion(marketingVersion)).toBe(marketingVersion);

    const routeMatch = funnelRoute.match(
      /_APP_VERSION_RE\s*=\s*re\.compile\(r"([^"]+)"\)/
    );
    expect(routeMatch).not.toBeNull();
    const backendRegex = new RegExp(routeMatch![1]);
    expect(backendRegex.test(marketingVersion)).toBe(true);
  });
});
