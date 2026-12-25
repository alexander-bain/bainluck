/**
 * #16703: SwiftUI ends a pull's own task when the page redraws under it, and a
 * request made in that task is called off with it. A page uses `pullToRefresh`,
 * which works in a task of its own. Each page that still uses `.refreshable` is
 * named here with the reason. What the reader sees is tested in
 * `BainLuckTests/APullFinishesWhatItStarted16703Tests.swift`.
 */

import { readdirSync, readFileSync } from "fs";
import { join } from "path";

const APP = join(__dirname, "../../..", "ios/Bain Luck/Bain Luck");
const read = (path: string) => readFileSync(join(APP, path), "utf8");

const HELPER = "Utilities/PullToRefresh16703.swift";

const PLAIN_PULLS: Record<string, string> = {
  // The work already runs in a task of its own, in the page or in its model.
  "Views/DiscoverView.swift": "own task (#7170)",
  "Views/MyStuffLandingView295A.swift": "own task (#16479)",
  "Views/MyStuffView.swift": "own task, in startLoad",
  "Views/FeedView.swift": "own task, in startLoad",
  "Views/FuturesDetailView.swift": "own task, in FuturesDetailViewModel.refresh",
  "Views/SearchView.swift": "own task, in SearchViewModel.search",
  "Views/DailyGameView12619.swift": "asks again in an own task, in each board's load",
  // Nothing on the page changes before the request, so the page doesn't redraw. Measured.
  "Views/ConceptCardView.swift": "no redraw",
  "Views/GolfCategoryView.swift": "no redraw",
  "Views/GolfTournamentView.swift": "no redraw",
  "Views/TournamentHubView.swift": "no redraw",
  // A `List` keeps its pull when it redraws. Measured on the first three.
  "Views/FuturesListView.swift": "list",
  "Views/LeagueGridView.swift": "list",
  "Views/SportCategoryView.swift": "list",
  "Views/LabelProgressPanel.swift": "list",
  // Asks for nothing itself.
  "Views/LeaguesView.swift": "no request",
  // Still to do: other open pull requests hold these files (#16703).
  "Views/EntertainmentView.swift": "loses its request",
  "Views/DailyLabelingView14562.swift": "not measured",
};

function swiftFiles(folder = ""): string[] {
  return readdirSync(join(APP, folder), { withFileTypes: true }).flatMap((entry) => {
    const path = folder ? `${folder}/${entry.name}` : entry.name;
    if (entry.isDirectory()) return swiftFiles(path);
    return entry.name.endsWith(".swift") ? [path] : [];
  });
}

const code = (path: string) => read(path).replace(/^\s*\/\/.*$/gm, "");

describe("a pull finishes what it started (#16703)", () => {
  it("works in a task of its own, and the spinner waits for it", () => {
    expect(code(HELPER)).toContain("refreshable { await Task { await refresh() }.value }");
    expect(code("ViewModels/FuturesDetailViewModel.swift")).toContain(
      "await Task { await performLoad(allowLayoutRebuild: true) }.value"
    );
    expect(code("ViewModels/SearchViewModel.swift")).toContain(
      "try await Task { try await searchFetch(trimmed, sport) }.value"
    );
    for (const board of ["DailyGameGroupBoardViewModel12619", "DailyGamePublicBoardViewModel12619"]) {
      expect(code(`ViewModels/${board}.swift`)).toMatch(/try await askAgainIfCalledOff \{ \[loader\] in\s+try await loader\(/);
    }
  });

  it("is what every page with a pull uses, or the page is named above", () => {
    const plain = swiftFiles().filter((path) => path !== HELPER && /\brefreshable\s*[({]/.test(code(path)));
    expect(plain.sort()).toEqual(Object.keys(PLAIN_PULLS).sort());
  });
});
