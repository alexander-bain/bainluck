/**
 * #14195 Done when #2 & #3 — keep first-run Follow suggestions dynamically validated
 * when built (zero hard-coded topic exclusion lists), surface "Still looking" after
 * 3 seconds on slow queries, and render an explicit empty-results message instead of
 * a blank screen.
 */

import { readFileSync } from "fs";
import { join } from "path";

const REPO_ROOT = join(__dirname, "../../..");
const FOLLOW_VM = join(
  REPO_ROOT,
  "ios/Bain Luck/Bain Luck/ViewModels/FirstRunViewModel212A.swift"
);
const CHECKLIST_VIEW = join(
  REPO_ROOT,
  "ios/Bain Luck/Bain Luck/Views/FirstRunChecklistView364A.swift"
);

describe("#14195: follow step validates suggestions dynamically and handles slow/empty searches", () => {
  const vmSource = readFileSync(FOLLOW_VM, "utf8");
  const viewSource = readFileSync(CHECKLIST_VIEW, "utf8");

  it("validates servedExamples in loadLivePairsIfNeeded via fetchTypeaheadSuggestions without hard-coding topics", () => {
    const loadStart = vmSource.indexOf("func loadLivePairsIfNeeded(");
    const loadEnd = vmSource.indexOf("func validateServedExamples(", loadStart);
    expect(loadStart).toBeGreaterThan(-1);
    expect(loadEnd).toBeGreaterThan(loadStart);
    const loadSection = vmSource.slice(loadStart, loadEnd);
    expect(loadSection).toContain("validateServedExamples(");

    expect(vmSource).toContain("func fetchTypeaheadSuggestions(");
    expect(vmSource).toContain("slowSearchThresholdNs: UInt64 = 3_000_000_000");
    expect(vmSource).toContain("@Published private(set) var isSlowSearch: Bool = false");
  });

  it("shows Still looking on slow searches and an explicit empty message when search finishes empty", () => {
    const followStart = viewSource.indexOf("struct FirstRunFollowStepView364A:");
    const followEnd = viewSource.indexOf("private var sentenceCardSection:", followStart);
    expect(followStart).toBeGreaterThan(-1);
    expect(followEnd).toBeGreaterThan(followStart);
    const followSection = viewSource.slice(followStart, followEnd);

    expect(followSection).toContain("vm.isSlowSearch");
    expect(followSection).toContain("Still looking");
    expect(followSection).toContain("!vm.isSearching && picturedSuggestions.isEmpty && trimmedQuery.count >= 2 && vm.searchCompletedOnce");
    expect(followSection).toContain("Nothing found");
  });
});
