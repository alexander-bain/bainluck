/**
 * #12482: a widget tap, a bainluck.com link, Handoff and a Spotlight result
 * open in front of the reader. A sheet or full-screen view left open is closed
 * first, as a Siri "open" already does (#10873); otherwise the page opened
 * behind it and nothing seemed to happen.
 *
 * What the closer closes and leaves up, and the one link that closes nothing,
 * are pinned in `BainLuckTests/IntentRouteCloser10873Tests.swift`. No test there
 * can see whether each door still goes through it; this can.
 */

import { readFileSync } from "fs";
import { join } from "path";

const APP = join(__dirname, "../../..", "ios/Bain Luck/Bain Luck");
const read = (path: string) =>
  readFileSync(join(APP, path), "utf8")
    .replace(/\/\*[\s\S]*?\*\//g, " ")
    .replace(/\/\/[^\n]*/g, " ");

/** The body of the first `{ … }` block after `head`, braces matched. */
function blockAfter(source: string, head: string): string {
  const from = source.indexOf(head);
  const open = source.indexOf("{", from + head.length);
  if (from < 0 || open < 0) throw new Error(`Could not find '${head}'`);
  let depth = 0;
  for (let i = open; i < source.length; i++) {
    if (source[i] === "{") depth++;
    if (source[i] === "}" && --depth === 0) return source.slice(open + 1, i);
  }
  throw new Error(`'${head}' never closes`);
}

describe("#12482: a link from outside closes what is open before it routes", () => {
  const app = read("Bain_LuckApp.swift");

  it("opens a widget tap or an app link through the closer, and leaves Google sign-in alone", () => {
    const door = blockAfter(app, ".onOpenURL");
    expect(door).toContain("LinkInFront12482.open(url, with: navCoordinator)");
    expect(door).not.toContain("handleURL(");
    expect(door.indexOf("GIDSignIn.sharedInstance.handle(url)")).toBeLessThan(
      door.indexOf("LinkInFront12482")
    );
  });

  it("opens a web link, a handed-off game and a handed-off story the same way", () => {
    expect(blockAfter(app, ".onContinueUserActivity(NSUserActivityTypeBrowsingWeb)")).toContain(
      "LinkInFront12482.open(url, with: navCoordinator)"
    );
    for (const [door, route] of [
      ["GameContinuation", "handleGameContinuation"],
      ["StoryContinuation", "handleStoryContinuation"],
    ]) {
      const body = blockAfter(app, `.onContinueUserActivity(${door}.activityType)`);
      expect(blockAfter(body, "LinkInFront12482.closingWhatIsOpen")).toContain(`navCoordinator.${route}(activity)`);
      expect(body.match(new RegExp(route, "g"))).toHaveLength(1);
    }
  });

  it("opens a Spotlight result the same way", () => {
    const door = blockAfter(
      read("Spotlight/SpotlightHooks10874.swift"),
      ".onContinueUserActivity(CSSearchableItemActionType)"
    );
    expect(blockAfter(door, "LinkInFront12482.closingWhatIsOpen")).toContain("_ = navigation.handleURL(url)");
    expect(door.match(/handleURL\(/g)).toHaveLength(1);
  });

  it("closes before it routes on iOS, except for the bug report", () => {
    const door = blockAfter(read("Intents/IntentRouteCloser10873.swift"), "enum LinkInFront12482");
    expect(door).toMatch(/#if os\(iOS\)\s+IntentRouteCloser10873\.closePresentations\(over: [^\n]+, then: route\)/);
    expect(blockAfter(door, "static func open(")).toMatch(/if keepsWhatIsOpen\(url\)/);
    expect(blockAfter(door, "static func keepsWhatIsOpen(")).toContain('first == "bug-report"');
  });
});
