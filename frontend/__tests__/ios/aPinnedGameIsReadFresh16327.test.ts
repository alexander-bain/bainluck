/**
 * #16327: a pull, or coming back to My Stuff, reads a pinned game from the
 * server. The app answers an ordinary read of a game from its own copy for 15
 * seconds, and that copy kept the old score on screen. What the reader sees is
 * tested in `BainLuckTests/MyStuffPinnedStability14337Tests.swift`. Hosted
 * checks compile no Swift, so this guard pins the wiring.
 */

import { readFileSync } from "fs";
import { join } from "path";

const APP = join(__dirname, "../../..", "ios/Bain Luck/Bain Luck");
const read = (path: string) => readFileSync(join(APP, path), "utf8");

function slice(source: string, from: string, to: string): string {
  const start = source.indexOf(from);
  const end = source.indexOf(to, start + from.length);
  if (start < 0 || end < 0) throw new Error(`Could not find '${from}' then '${to}'`);
  return source.slice(start, end);
}

describe("a pinned game on My Stuff (#16327)", () => {
  const view = read("Views/MyStuffView.swift");
  const model = read("ViewModels/SavedPinContentViewModel.swift");

  it("is read again after a return and after each pull", () => {
    const comingBack = slice(
      view,
      "private func handleExplicitReturnToMyStuffTab14337() {",
      "private var managePinsHeaderRow13661"
    );
    const landingPull = slice(view, "onRefresh: {", "onRetryTeamFutures: {");
    const listPull = slice(view, ".refreshable {", ".macReadingOffset(macPlace)");
    for (const path of [comingBack, landingPull, listPull]) {
      expect(path).toMatch(/pinContent\.load\([\w.]+, refresh: true\)/);
    }
  });

  it("is still read when SwiftUI calls off the pull's own task", () => {
    const landing = read("Views/MyStuffLandingView295A.swift");
    expect(slice(landing, ".refreshable {", "\n        }")).toContain("await refreshOnPull16327()");
    expect(slice(landing, "private func refreshOnPull16327() async {", "\n    }")).toContain(
      "await Task { await onRefresh() }.value"
    );
  });

  it("goes past the app's own copy when it is read again", () => {
    expect(model).toContain("reread = { await SavedPinContentViewModel.lookupPin($0, client: client, fresh: true) }");
    expect(model.match(/rereading\.contains\((?:pin|next)\) \? reread : lookup/g)).toHaveLength(2);
    expect(slice(model, "if fresh {", "} else {")).toContain("client.fetchFreshEvent(id: pin.value)");
    expect(slice(read("Services/APIClient.swift"), "func fetchFreshEvent(id: Int)", "\n    }")).toContain(
      "requiresNetwork: true"
    );
  });

  it("keeps its last good card when that read fails", () => {
    expect(model).toMatch(
      /if case \.failed = result, let known = content\[pin\], known\.isAnswer \{[^}]*\} else \{\s*content\[pin\] = result/
    );
  });
});
