/**
 * #13261 Done when #2 — fail CI whenever a new screen ships without an analytics event.
 *
 * ═══ WHY A SOURCE SCAN ═══
 *
 * Adding a SwiftUI screen under `ios/Bain Luck/Bain Luck/Views/` or a Next.js
 * App Router page under `frontend/app/` compiles and deploys even if it emits
 * zero analytics events. This test enforces that every new screen either:
 *   1. Emits its screen/view/journey event (`AnalyticsService.trackScreen`,
 *      `AnalyticsService.trackEventDetailView`, `FirstRunChecklistTelemetryTracker364A`
 *      on iOS; `usePageTracking` on web — either directly in `page.tsx` or via its
 *      imported/re-exported client view module), OR
 *   2. Is intentionally listed below as non-screen UI infrastructure / server
 *      redirect / grandfathered sheet with a concrete reason.
 *
 * Ratchet semantics: if a grandfathered file later gains instrumentation or is
 * deleted, this test fails until it is removed from the allowlist.
 */

import { existsSync, readdirSync, readFileSync } from "fs";
import { dirname, join, relative } from "path";

const REPO_ROOT = join(__dirname, "../../..");
const IOS_VIEWS_DIR = join(REPO_ROOT, "ios/Bain Luck/Bain Luck/Views");
const WEB_APP_DIR = join(REPO_ROOT, "frontend/app");

/** iOS `Views/*.swift` instrumentation patterns (consent-gated via `AnalyticsService` / `TelemetryConsent`). */
const IOS_SCREEN_EVENT_RE =
  /\bAnalyticsService\.(?:trackScreen|trackEventDetailView)\b|\bFirstRunChecklistTelemetryTracker364A\b/;

/**
 * Navigation containers, embedded subviews/cards, and macOS chrome living under `Views/`
 * that wrap or compose already-tracked screens (adding `trackScreen` here would double-count).
 */
const IOS_NON_SCREEN_CONTAINER_OR_SUBVIEW: Readonly<Record<string, string>> = {
  "AboutBainLuckView212A.swift": "212-A explainer sheet/card launched from AboutView (`about`)",
  "BrowseCollectionsView.swift": "Embedded Browse section inside LeaguesView (`leagues`)",
  "EarnedSignInCard212A.swift": "212-A inline card inside MyStuffView (`my_stuff`)",
  "FirstRunChecklistView364A.swift": "Presentational checklist view driven by FirstRunChecklistRootView364A",
  "MacMainWindowView.swift": "macOS split-view chrome wrapping already-tracked destination views",
  "MacReadingState10878.swift": "macOS scroll/window reading-state persistence helper (no standalone screen)",
  "MacSceneNavigationRoot.swift": "macOS menu command / scene-routing helper (no standalone screen)",
  "MainTabView.swift": "Root TabView/sidebar shell wrapping already-tracked tab root screens",
  "MenuBarView.swift": "macOS MenuBarExtra popover widget",
  "MyStuffLandingView295A.swift": "295-A landing section list rendered inside MyStuffView (`my_stuff`)",
  "OnboardingView.swift": "Thin 16-line wrapper delegating directly to FirstRunChecklistRootView364A",
  "Route.swift": "Navigation `Route` enum and destination switch",
  "SearchCollectionRow.swift": "Row cell subview rendered inside SearchView (`search`)",
  "SharedLinkArrivalView212A.swift": "Universal-link arrival interstitial forwarding into EventDetailView",
};

/**
 * Exact set of pre-existing iOS screens/sheets that do not yet call `AnalyticsService.trackScreen`.
 * Kept explicit and exact so any NEW screen without instrumentation fails CI immediately.
 */
const IOS_GRANDFATHERED_UNTRACKED_SCREENS: Readonly<Record<string, string>> = {
  "AppIconPickerView423A.swift": "Settings sub-sheet opened from PreferencesView (423-A)",
  "CalibrationView.swift": "Accuracy calibration screen (#13261 follow-up)",
  "DailyChallengeView.swift": "Feature-flagged challenge surface",
  "DiscoverLabelingView.swift": "Internal dev/curator labeling screen",
  "EventModelsView.swift": "Developer model inspection sheet",
  "FriendChallengeView.swift": "Feature-flagged friend challenge screen",
  "PinManagementView.swift": "Pin management sheet opened from MyStuffView / PreferencesView",
};

/**
 * Web `app/<route>/page.tsx` routes that strictly execute a server `redirect(...)` and render no UI.
 */
const WEB_REDIRECT_ONLY_PAGES: Readonly<Record<string, string>> = {
  "collections/[slug]/page.tsx": "#15382 permanent 308 redirect from legacy /collections/[slug] to /containers/[slug]",
  "event/[domain]/page.tsx": "L2-113 permanent 308 redirect from legacy encoded event URL to /event/[domain]/[slug]",
  "golf/page.tsx": "#4193 permanent alias redirecting /golf -> /categories/golf",
};

function stripSwiftComments(source: string): string {
  return source
    .replace(/\/\*[\s\S]*?\*\//g, "")
    .replace(/^[ \t]*\/\/.*$/gm, "")
    .replace(/(?<!:)\/\/.*$/gm, "");
}

function stripTsComments(source: string): string {
  return source
    .replace(/\/\*[\s\S]*?\*\//g, "")
    .replace(/(?<!:)\/\/.*$/gm, "");
}

function listSwiftViewFiles(dir: string): string[] {
  return readdirSync(dir)
    .filter((name) => name.endsWith(".swift"))
    .sort();
}

function listWebPageFiles(dir: string, base: string = dir): string[] {
  const results: string[] = [];
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    const full = join(dir, entry.name);
    if (entry.isDirectory()) {
      results.push(...listWebPageFiles(full, base));
    } else if (entry.isFile() && entry.name === "page.tsx") {
      results.push(relative(base, full).split("\\").join("/"));
    }
  }
  return results.sort();
}

function resolveImportedComponentPaths(pageFullPath: string, source: string, webAppDir: string): string[] {
  const candidates: string[] = [];
  const importRe = /from\s+["']([^"']+)["']/g;
  let match: RegExpExecArray | null;
  while ((match = importRe.exec(source)) !== null) {
    const spec = match[1];
    let resolvedBase: string | null = null;
    if (spec.startsWith("./") || spec.startsWith("../")) {
      resolvedBase = join(dirname(pageFullPath), spec);
    } else if (spec.startsWith("@/app/")) {
      resolvedBase = join(webAppDir, spec.slice("@/app/".length));
    }
    if (!resolvedBase) continue;
    for (const suffix of [".tsx", ".ts", "/index.tsx", "/page.tsx", ""]) {
      const candidate = `${resolvedBase}${suffix}`;
      if (existsSync(candidate) && candidate.endsWith(".tsx")) {
        candidates.push(candidate);
        break;
      }
    }
  }
  return candidates;
}

export function scanIosScreens(files: Array<{ name: string; content: string }>) {
  const instrumented: string[] = [];
  const missing: string[] = [];
  const staleAllowlisted: string[] = [];

  const knownExempt = {
    ...IOS_NON_SCREEN_CONTAINER_OR_SUBVIEW,
    ...IOS_GRANDFATHERED_UNTRACKED_SCREENS,
  };
  const presentNames = new Set(files.map((f) => f.name));

  for (const file of files) {
    const code = stripSwiftComments(file.content);
    const hasEvent = IOS_SCREEN_EVENT_RE.test(code);
    if (hasEvent) {
      instrumented.push(file.name);
      if (file.name in knownExempt) {
        staleAllowlisted.push(file.name);
      }
    } else if (!(file.name in knownExempt)) {
      missing.push(file.name);
    }
  }

  const deletedExempt = Object.keys(knownExempt).filter((name) => !presentNames.has(name));
  return { instrumented, missing, staleAllowlisted, deletedExempt };
}

export function scanWebPages(
  pages: Array<{ relPath: string; content: string; importedContents: string[] }>
) {
  const instrumented: string[] = [];
  const missing: string[] = [];
  const invalidRedirectExempt: string[] = [];
  const presentPaths = new Set(pages.map((p) => p.relPath));

  for (const page of pages) {
    const combined = [stripTsComments(page.content), ...page.importedContents.map(stripTsComments)].join("\n");
    const hasTracking = /\busePageTracking\s*\(/.test(combined);
    if (hasTracking) {
      instrumented.push(page.relPath);
      if (page.relPath in WEB_REDIRECT_ONLY_PAGES) {
        invalidRedirectExempt.push(page.relPath);
      }
    } else if (page.relPath in WEB_REDIRECT_ONLY_PAGES) {
      if (!/\b(?:permanentRedirect|redirect)\s*\(/.test(stripTsComments(page.content))) {
        invalidRedirectExempt.push(page.relPath);
      }
    } else {
      missing.push(page.relPath);
    }
  }

  const deletedExempt = Object.keys(WEB_REDIRECT_ONLY_PAGES).filter((rel) => !presentPaths.has(rel));
  return { instrumented, missing, invalidRedirectExempt, deletedExempt };
}

describe("#13261 — every screen carries an analytics event", () => {
  const hasIos = existsSync(IOS_VIEWS_DIR);
  const hasWeb = existsSync(WEB_APP_DIR);

  (hasIos ? it : it.skip)("fails if any new iOS screen under Views/ lacks a screen/journey analytics event", () => {
    const fileNames = listSwiftViewFiles(IOS_VIEWS_DIR);
    const scan = scanIosScreens(
      fileNames.map((name) => ({
        name,
        content: readFileSync(join(IOS_VIEWS_DIR, name), "utf8"),
      }))
    );

    expect(scan.instrumented.length).toBeGreaterThanOrEqual(24);
    expect(scan.missing).toEqual([]);
    expect(scan.staleAllowlisted).toEqual([]);
    expect(scan.deletedExempt).toEqual([]);
  });

  (hasWeb ? it : it.skip)("fails if any Web App Router page under app/**/page.tsx lacks usePageTracking", () => {
    const relPaths = listWebPageFiles(WEB_APP_DIR);
    const scan = scanWebPages(
      relPaths.map((relPath) => {
        const fullPath = join(WEB_APP_DIR, relPath);
        const content = readFileSync(fullPath, "utf8");
        const importedContents = resolveImportedComponentPaths(fullPath, content, WEB_APP_DIR).map((p) =>
          readFileSync(p, "utf8")
        );
        return { relPath, content, importedContents };
      })
    );

    expect(scan.instrumented.length).toBeGreaterThanOrEqual(70);
    expect(scan.missing).toEqual([]);
    expect(scan.invalidRedirectExempt).toEqual([]);
    expect(scan.deletedExempt).toEqual([]);
  });

  it("self-test: catches an uninstrumented new iOS View or Web page.tsx", () => {
    const iosCheck = scanIosScreens([
      {
        name: "BrandNewFeatureView.swift",
        content: "import SwiftUI\nstruct BrandNewFeatureView: View { var body: some View { Text(\"Hi\") } }\n",
      },
    ]);
    expect(iosCheck.missing).toEqual(["BrandNewFeatureView.swift"]);

    const webCheck = scanWebPages([
      {
        relPath: "brand-new-feature/page.tsx",
        content: "export default function Page() { return <main>Hi</main>; }",
        importedContents: [],
      },
    ]);
    expect(webCheck.missing).toEqual(["brand-new-feature/page.tsx"]);
  });
});
