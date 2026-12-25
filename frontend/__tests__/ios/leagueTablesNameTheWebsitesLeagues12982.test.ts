/**
 * #12982: the app names a league's grid and its sport key in three tables of its own. The website has one
 * (`lib/gridSlug.ts`) and reads it in both directions. Where a table of the app differs, the app asks the
 * server for something else than the page promises: the women's college basketball page listed the men's
 * games, and a women's team page asked for a grid under a name that is only an alias.
 *
 * The iPhone tests compare these tables too, but they need a Mac. This one runs with every pull request,
 * whichever side changes.
 */

import { readFileSync } from "fs";
import { join } from "path";
import { gridSlugToSportKey, sportKeyToGridSlug } from "../../lib/gridSlug";
import { PLAYOFF_LEAGUES } from "../../lib/playoffLeagues";

const APP = join(__dirname, "../../../ios/Bain Luck/Bain Luck");

/** The `"key": "value"` lines of one Swift dictionary. */
export function swiftTable(source: string, name: string): Record<string, string> {
  const table = source.match(new RegExp(`let ${name}: \\[String: String\\] = \\[([\\s\\S]*?)\\n\\s*\\]`));
  if (!table) throw new Error(`the app no longer has a table called ${name}`);
  const lines = table[1].replace(/\/\/.*$/gm, "");
  return Object.fromEntries(
    [...lines.matchAll(/"([^"]+)":\s*"([^"]+)"/g)].map(([, key, value]) => [key, value]),
  );
}

const appTable = (file: string, name: string) => swiftTable(readFileSync(join(APP, file), "utf8"), name);

// Golf has a page and no team grid, so the website's table leaves it out.
const websiteSportKeys = Object.fromEntries(
  PLAYOFF_LEAGUES.filter((league) => league.slug !== "golf").map(({ slug }) => [slug, gridSlugToSportKey(slug)]),
);

describe("the app's league tables name the website's leagues (#12982)", () => {
  it("knows every league of the website", () => {
    expect(Object.keys(websiteSportKeys)).toHaveLength(PLAYOFF_LEAGUES.length - 1);
    expect(Object.values(websiteSportKeys)).not.toContain(null);
  });

  it.each([
    ["the league page", "ViewModels/LeagueGridViewModel.swift", "leagueGridSlugToSportKey"],
    ["My Stuff", "ViewModels/MyStuffLandingViewModel295A.swift", "myStuffLeagueSlugToSportKey295A"],
  ])("%s asks for the games of its own league", (_where, file, name) => {
    expect(appTable(file, name)).toEqual({ ...websiteSportKeys, golf: "golf" });
  });

  it("the team page asks for its grid by the website's name", () => {
    const table = appTable("Utilities/TeamDivisionRace.swift", "gridSlugMap");
    expect(Object.keys(table).sort()).toEqual(Object.values(websiteSportKeys).sort());
    for (const [sportKey, slug] of Object.entries(table)) {
      expect([sportKey, slug]).toEqual([sportKey, sportKeyToGridSlug(sportKey)]);
    }
  });
});

describe("swiftTable reads what the app compiles", () => {
  it("takes the entries and leaves comments and neighbours out", () => {
    const source = [
      "private let first: [String: String] = [",
      '    "a": "one",',
      '    // "b": "commented out",',
      '    "c-d": "two_three", // a remark',
      "]",
      'private let second: [String: String] = [',
      '    "e": "other",',
      "]",
    ].join("\n");
    expect(swiftTable(source, "first")).toEqual({ a: "one", "c-d": "two_three" });
    expect(() => swiftTable(source, "third")).toThrow("third");
  });
});
