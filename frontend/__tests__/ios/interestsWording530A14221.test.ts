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

describe("#14221 Decision 530: A — Your Interests spells out choices and dark explanation", () => {
  const prefsSource = fs.readFileSync(PREFS_VIEW_PATH, "utf8");
  const modelsSource = fs.readFileSync(ONBOARDING_MODELS_PATH, "utf8");

  it("replaces the old grey subtitle with the dark Decision 530: A sentence", () => {
    expect(prefsSource).toContain(
      '"More or less of each on Discover. Nothing is hidden."'
    );
    expect(prefsSource).not.toContain('"More or less of a whole category"');
    expect(prefsSource).toMatch(
      /Text\(Self\.interestsExplanationCopy14221\)\s*\n\s*\.font\(\.subheadline\)\s*\n\s*\.foregroundStyle\(\.primary\)/
    );
  });

  it("uses the full AffinityLevel.label strings everywhere in Your Interests instead of shortLabel", () => {
    expect(modelsSource).toContain('case .loveIt: "Love it"');
    expect(modelsSource).toContain('case .bigMoments: "Big moments"');
    expect(modelsSource).toContain('case .ifWild: "If wild"');
    expect(modelsSource).toContain('case .nah: "Nah"');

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
});
