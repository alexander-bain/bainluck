/**
 * #14134 / #14107 owed follow-up #2 — keep `MyStuffLandingViewModel295A.serverCoveredMyStuffSportKeys`
 * pinned to `MY_STUFF_ALLOWED_SPORT_KEYS` in `backend/app/routes/feed.py`.
 *
 * The app skips per-team hydration for sports listed in `serverCoveredMyStuffSportKeys` once
 * `/api/feed?my_teams_only=true` succeeds. If either side changes without the other, followed
 * teams in the drifted sport silently lose their My Stuff games.
 */

import { existsSync, readFileSync } from "fs";
import { join } from "path";

const REPO_ROOT = join(__dirname, "../../..");
const BACKEND_FEED_PATH = join(REPO_ROOT, "backend/app/routes/feed.py");
const IOS_VIEWMODEL_PATH = join(
  REPO_ROOT,
  "ios/Bain Luck/Bain Luck/ViewModels/MyStuffLandingViewModel295A.swift"
);

function extractQuotedStrings(block: string): string[] {
  const keys: string[] = [];
  const re = /["']([a-z0-9_]+)["']/g;
  let match: RegExpExecArray | null;
  while ((match = re.exec(block)) !== null) {
    keys.push(match[1]);
  }
  return keys;
}

export function parseBackendMyStuffSportKeys(source: string): string[] {
  const match = source.match(/MY_STUFF_ALLOWED_SPORT_KEYS\s*=\s*\{([\s\S]*?)\}/);
  if (!match) {
    throw new Error("Could not find MY_STUFF_ALLOWED_SPORT_KEYS in backend/app/routes/feed.py");
  }
  const withoutComments = match[1].replace(/#.*$/gm, "");
  return extractQuotedStrings(withoutComments);
}

export function parseIosServerCoveredMyStuffSportKeys(source: string): string[] {
  const match = source.match(/serverCoveredMyStuffSportKeys\s*:\s*Set<String>\s*=\s*\[([\s\S]*?)\]/);
  if (!match) {
    throw new Error(
      "Could not find serverCoveredMyStuffSportKeys in MyStuffLandingViewModel295A.swift"
    );
  }
  const withoutComments = match[1]
    .replace(/\/\*[\s\S]*?\*\//g, "")
    .replace(/\/\/.*$/gm, "");
  return extractQuotedStrings(withoutComments);
}

export function diffSportKeySets(backendKeys: string[], iosKeys: string[]) {
  const backendSet = new Set(backendKeys);
  const iosSet = new Set(iosKeys);
  const missingOnIos = [...backendSet].filter((k) => !iosSet.has(k)).sort();
  const extraOnIos = [...iosSet].filter((k) => !backendSet.has(k)).sort();
  return { missingOnIos, extraOnIos };
}

const filesPresent = existsSync(BACKEND_FEED_PATH) && existsSync(IOS_VIEWMODEL_PATH);

(filesPresent ? describe : describe.skip)(
  "My Stuff serverCoveredMyStuffSportKeys parity with MY_STUFF_ALLOWED_SPORT_KEYS (#14134 / #14107)",
  () => {
    it("matches backend/app/routes/feed.py MY_STUFF_ALLOWED_SPORT_KEYS exactly", () => {
      const backendKeys = parseBackendMyStuffSportKeys(readFileSync(BACKEND_FEED_PATH, "utf8"));
      const iosKeys = parseIosServerCoveredMyStuffSportKeys(readFileSync(IOS_VIEWMODEL_PATH, "utf8"));

      expect(backendKeys.length).toBeGreaterThanOrEqual(11);
      expect(iosKeys.length).toBeGreaterThanOrEqual(11);
      expect(new Set(backendKeys).size).toBe(backendKeys.length);
      expect(new Set(iosKeys).size).toBe(iosKeys.length);

      expect(diffSportKeySets(backendKeys, iosKeys)).toEqual({
        missingOnIos: [],
        extraOnIos: [],
      });
    });
  }
);

describe("diffSportKeySets self-test", () => {
  it("detects both missing and extra sport keys when either side drifts", () => {
    const diff = diffSportKeySets(
      ["basketball_nba", "soccer_epl"],
      ["basketball_nba", "baseball_kbo"]
    );
    expect(diff).toEqual({
      missingOnIos: ["soccer_epl"],
      extraOnIos: ["baseball_kbo"],
    });
  });
});
