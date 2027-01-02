/**
 * #16275 — Universal Links (AASA legacy `paths` + iOS 13+ `components`) and
 * native Safari Smart App Banner checks for `/guess` share and game routes.
 */
import * as fs from "fs";
import * as path from "path";

import { SITE_URL } from "@/lib/siteUrl";

const REPO_ROOT = path.join(__dirname, "..", "..", "..");
const FRONTEND_ROOT = path.join(__dirname, "..", "..");
const AASA_PATH = path.join(
  FRONTEND_ROOT,
  "public",
  ".well-known",
  "apple-app-site-association",
);
const APP_ID = "J893F72P4R.com.bainluck.Bain-Luck";
const CLIP_ID = "J893F72P4R.com.bainluck.Bain-Luck.Clip";

describe("#16275 — AASA Universal Links cover /guess queries and subroutes", () => {
  const aasa = JSON.parse(fs.readFileSync(AASA_PATH, "utf8"));
  const detail = aasa?.applinks?.details?.[0];

  test("declares both legacy appID/paths and modern iOS 13+ appIDs/components", () => {
    expect(detail?.appID).toBe(APP_ID);
    expect(detail?.appIDs).toEqual([APP_ID]);
    expect(Array.isArray(detail?.paths)).toBe(true);
    expect(Array.isArray(detail?.components)).toBe(true);
  });

  test("legacy paths include /guess, /guess?* (group/day/share links), and /guess/*", () => {
    expect(detail.paths).toEqual(
      expect.arrayContaining([
        "/events/*",
        "/futures/*",
        "/ei/hall-of-fame",
        "/search",
        "/search?*",
        "/my-stuff",
        "/preferences",
        "/guess",
        "/guess?*",
        "/guess/*",
      ]),
    );
  });

  test("iOS 13+ components cover every path family including /guess and /guess/*", () => {
    const patterns = detail.components.map((entry: { "/": string }) => entry["/"]);
    expect(patterns).toEqual(
      expect.arrayContaining([
        "/events/*",
        "/futures/*",
        "/ei/hall-of-fame",
        "/search",
        "/my-stuff",
        "/preferences",
        "/guess",
        "/guess/*",
      ]),
    );
  });

  test("a friend's five-card score opens in the browser, which holds the game it is compared with", () => {
    const components: Array<{ "/": string; "?"?: Record<string, string>; exclude?: boolean }> = detail.components;
    const score = components.findIndex((entry) => entry["?"]?.five === "?");
    expect(components[score]).toMatchObject({ "/": "/guess", exclude: true });
    // The first match wins, so it has to stand before the rule that sends /guess to the app.
    expect(score).toBeLessThan(components.findIndex((entry) => entry["/"] === "/guess" && !entry["?"]));
  });

  // What iOS does with a link (Apple: "Supporting associated domains"): the first rule that matches
  // decides. `*` is any run of characters, `?` is one, and a name the rule gives must be in the query.
  const like = (pattern: string, value: string) =>
    new RegExp(
      `^${pattern.replace(/[.+^${}()|[\]\\/-]/g, "\\$&").replace(/\*/g, ".*").replace(/\?/g, ".")}$`,
    ).test(value);
  const opensInApp = (address: string): boolean => {
    const url = new URL(address, SITE_URL);
    const rules: Array<{ "/": string; "?"?: Record<string, string>; exclude?: boolean }> = detail.components;
    const first = rules.find(
      (rule) =>
        like(rule["/"], url.pathname) &&
        Object.entries(rule["?"] ?? {}).every(([name, pattern]) => like(pattern, url.searchParams.get(name) ?? "")),
    );
    return first !== undefined && !first.exclude;
  };

  test.each([
    "/guess",
    "/guess?day=2024-07-15",
    "/guess?c=invite&day=2024-07-15&ask=1&utm_content=results_highlight",
    "/guess?c=invite&day=2024-07-15&card=13&ask=42&utm_content=results_highlight",
    "/guess?c=invite&day=2024-07-15&card=13&ask=42&rival=abc12345xy",
    "/guess?day=2024-07-15&group=abc12345",
    "/guess?opener=",
    "/guess/start",
    "/guess/rodeo",
    "/guess/shared?day=2024-07-15&group=abc12345",
    "/guess/showdown",
    "/guess/showdown/r/ABC123",
    "/events/77",
    "/futures/9001",
  ])("the app opens %s", (address) => {
    expect(opensInApp(address)).toBe(true);
  });

  test.each([
    "/guess?day=2024-07-15&five=3",
    "/guess?utm_medium=paid&opener=harbor",
    "/guess?opener=harbor&day=2024-07-15&rival=abc12345xy",
    "/guess/share-image",
    "/guess/share-image?day=2024-07-15&group=abc12345",
    "/guess/opengraph-image",
    "/guess/showdown/r/ABC123/opengraph-image",
    "/guess/reminder?day=2024-07-16",
    "/guess/known-for-rodeo",
    "/discover",
  ])("the app leaves %s to the browser, because it has no screen for it", (address) => {
    expect(opensInApp(address)).toBe(false);
  });

  test("every address kept out of the app says why, and no other is", () => {
    const kept: Array<{ "/": string; "?"?: Record<string, string>; comment?: string }> = detail.components.filter(
      (entry: { exclude?: boolean }) => entry.exclude,
    );
    expect(kept.map((entry) => [entry["/"], ...Object.keys(entry["?"] ?? {})].join(" "))).toEqual([
      "/guess five",
      "/guess opener",
      "/guess/share-image",
      "/guess/opengraph-image",
      "/guess/showdown/r/*/opengraph-image",
      "/guess/reminder",
      "/guess/known-for-rodeo",
    ]);
    for (const entry of kept) expect(entry.comment).toMatch(/\.$/);
  });

  test("preserves App Clip association", () => {
    expect(aasa?.appclips?.apps).toEqual([CLIP_ID]);
  });

  test("next.config.mjs keeps application/json header for AASA and /guess share rewrites", () => {
    const nextConfig = fs.readFileSync(path.join(FRONTEND_ROOT, "next.config.mjs"), "utf8");
    expect(nextConfig).toMatch(
      /source:\s*"\/\.well-known\/apple-app-site-association"[\s\S]{0,200}?"Content-Type"[\s\S]{0,80}?"application\/json"/,
    );
    expect(nextConfig).toContain('destination: "/guess/shared"');
    for (const key of ["s", "n", "day", "group", "ask"]) {
      expect(nextConfig).toContain(`"${key}"`);
    }
  });

  test("guess layouts emit native apple-itunes-app metadata with zero custom top Get bar", () => {
    for (const rel of [
      "app/layout.tsx",
      "app/guess/layout.tsx",
      "app/guess/rodeo/layout.tsx",
      "app/guess/showdown/layout.tsx",
      "app/guess/start/layout.tsx",
      "app/guess/showdown/r/[roundCode]/layout.tsx",
      "lib/guess/shareMeta.ts",
      "lib/guess/sharePreview.ts",
    ]) {
      const src = fs.readFileSync(path.join(FRONTEND_ROOT, rel), "utf8");
      expect(src).not.toContain('data-testid="phone-get-the-app-bar"');
      expect(src).not.toContain('data-testid="phone-get-the-app-link"');
    }

    // Confirm no hardcoded Smart App Banner meta override exists outside brandCopy helpers.
    const guessLayout = fs.readFileSync(path.join(FRONTEND_ROOT, "app", "guess", "layout.tsx"), "utf8");
    expect(guessLayout).toContain('"apple-itunes-app": smartAppBannerContent(');
    const shareMeta = fs.readFileSync(path.join(FRONTEND_ROOT, "lib", "guess", "shareMeta.ts"), "utf8");
    expect(shareMeta).toContain('"apple-itunes-app": smartAppBannerContent(');
    const sharePreview = fs.readFileSync(path.join(FRONTEND_ROOT, "lib", "guess", "sharePreview.ts"), "utf8");
    expect(sharePreview).toContain('"apple-itunes-app": smartAppBannerContent(');
  });

  test("NavigationCoordinator.swift handles every /guess subroute advertised in AASA", () => {
    const navSrc = fs.readFileSync(
      path.join(
        REPO_ROOT,
        "ios",
        "Bain Luck",
        "Bain Luck",
        "Services",
        "NavigationCoordinator.swift",
      ),
      "utf8",
    );
    expect(navSrc).toContain("func handleWebUserActivity(_ activity: NSUserActivity) -> Bool");
    expect(navSrc).toContain('case "rodeo", "known-for-rodeo":');
    expect(navSrc).toContain('case "start":');
    expect(navSrc).toContain('case "shared":');
    expect(navSrc).toContain('case "showdown":');
    expect(navSrc).toContain("url.host?.lowercased()");
  });

  test("iOS outgoing share URL builders emit canonical www host matching siteUrl.ts", () => {
    const canonicalHost = new URL(SITE_URL).hostname.toLowerCase();
    expect(canonicalHost).toBe("www.bainluck.com");

    const outgoingFiles = [
      "ios/Bain Luck/Bain Luck/Utilities/OutgoingShareURL14758.swift",
      "ios/Bain Luck/Bain Luck/Utilities/DailyGameChallengeLink639A.swift",
      "ios/Bain Luck/Bain Luck/Models/ShowdownSharePlayMessages15250.swift",
      "ios/Bain Luck/Bain Luck/Utilities/ShareURLs.swift",
    ];

    for (const rel of outgoingFiles) {
      const src = fs.readFileSync(path.join(REPO_ROOT, rel), "utf8");
      const codeLines = src.split("\n").filter((line) => !/^\s*\/\//.test(line));
      const hosts: string[] = [];
      for (const line of codeLines) {
        for (const match of line.matchAll(/https:\/\/[A-Za-z0-9.-]+/g)) {
          hosts.push(new URL(match[0]).hostname.toLowerCase());
        }
      }
      expect(hosts.length).toBeGreaterThan(0);
      const nonCanonicalHosts = hosts.filter((host) => host !== canonicalHost);
      expect({ rel, nonCanonicalHosts }).toEqual({ rel, nonCanonicalHosts: [] });
    }
  });
});
