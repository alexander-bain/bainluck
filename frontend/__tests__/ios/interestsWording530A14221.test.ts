import * as fs from "fs";
import * as path from "path";

const PREFS_VIEW_PATH = path.resolve(
  __dirname,
  "../../../ios/Bain Luck/Bain Luck/Views/PreferencesView.swift"
);
const ONBOARDING_MODELS_PATH = path.resolve(
  __dirname,
  "../../../ios/Bain Luck/Bain Luck/Models/OnboardingModels.swift"
);

describe("#14221 Decision 530: A and #14346 Decision 548: A — Your Interests spells out its four choices", () => {
  const prefsSource = fs.readFileSync(PREFS_VIEW_PATH, "utf8");
  const modelsSource = fs.readFileSync(ONBOARDING_MODELS_PATH, "utf8");

  it("says how much of each the reader sees, and no longer promises that nothing is hidden", () => {
    expect(prefsSource).toContain('"How much of each you see on Discover."');
    expect(prefsSource).not.toContain("Nothing is hidden");
    expect(prefsSource).not.toContain('"More or less of a whole category"');
    expect(prefsSource).toMatch(
      /Text\(Self\.interestsExplanationCopy14221\)\s*\n\s*\.font\(\.subheadline\)\s*\n\s*\.foregroundStyle\(\.primary\)/
    );
  });

  it("uses the full AffinityLevel.label strings everywhere in Your Interests instead of shortLabel", () => {
    expect(modelsSource).toContain('case .more: "More"');
    expect(modelsSource).toContain('case .normal: "Normal"');
    expect(modelsSource).toContain('case .less: "Less"');
    expect(modelsSource).toContain('case .hide: "Hide"');

    expect(prefsSource).toContain("Text(level.label)");
    expect(prefsSource).not.toContain("shortLabel");
  });

  it("omits the redundant four-dot legend row under the Your Interests sentence (Call 80)", () => {
    expect(prefsSource).not.toContain("legendChip");
    const sectionMatch = prefsSource.match(
      /private var interestsSection:[\s\S]*?\n    \}\n\n    private func affinityCard/
    );
    expect(sectionMatch).not.toBeNull();
    expect(sectionMatch![0]).not.toContain("Circle()");
  });

  it("stores the same four numbers as the website, so a choice made on one shows on the other (#14346)", () => {
    const webPage = fs.readFileSync(
      path.resolve(__dirname, "../../app/preferences/page.tsx"),
      "utf8"
    );
    for (const [level, stored] of [
      ["More", "1.0"],
      ["Normal", "0.3"],
      ["Less", "0.1"],
      ["Hide", "-1.0"],
    ]) {
      expect(webPage).toContain(`{ label: "${level}", value: ${stored} }`);
      expect(modelsSource).toContain(`case ${level.toLowerCase()} = ${stored}`);
    }
  });

  it("opens the first five leagues without the ones turned down (#14346) or not promoted (#14727)", () => {
    const leagues = fs.readFileSync(
      path.resolve(
        __dirname,
        "../../../ios/Bain Luck/Bain Luck/Utilities/SportsLeagueVisibility14338.swift"
      ),
      "utf8"
    );
    expect(leagues).toMatch(
      /promotedGroups\s+\.filter \{ !isTurnedDownSport\(leagueKey: \$0\.leagueKey, sportAffinities: sportAffinities\) \}\s+\.prefix\(defaultOpenLeagueCapWhenNoSignal\)/
    );
  });
});
