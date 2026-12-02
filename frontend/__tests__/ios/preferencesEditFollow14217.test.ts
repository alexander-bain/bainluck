/**
 * #14217 — Preferences "Edit what you follow" and empty-state "Follow your teams"
 * must open the follow step itself (standalone `FirstRunFollowStepView364A`),
 * seeded from `FollowManager295A.subjects` with zero new screen and zero new copy,
 * rather than opening the five-row "Start anywhere" checklist.
 */

import { readFileSync } from "fs";
import { join } from "path";

const IOS_ROOT = join(__dirname, "../../../ios/Bain Luck/Bain Luck");
const PREFS_VIEW = join(IOS_ROOT, "Views/PreferencesView.swift");
const ROOT_VIEW = join(IOS_ROOT, "Views/FirstRunChecklistRootView364A.swift");
const CHECKLIST_VIEW = join(IOS_ROOT, "Views/FirstRunChecklistView364A.swift");
const FOLLOW_VM = join(IOS_ROOT, "ViewModels/FirstRunViewModel212A.swift");
const FOLLOW_MODELS = join(IOS_ROOT, "Utilities/FirstRunModels212A.swift");

describe("#14217 Preferences Edit what you follow routing and seeding", () => {
  const prefs = readFileSync(PREFS_VIEW, "utf8");
  const root = readFileSync(ROOT_VIEW, "utf8");
  const checklist = readFileSync(CHECKLIST_VIEW, "utf8");
  const vm = readFileSync(FOLLOW_VM, "utf8");
  const models = readFileSync(FOLLOW_MODELS, "utf8");

  test("Edit what you follow and Follow your teams open standalone .follow instead of checklist", () => {
    const editIdx = prefs.indexOf("private var editTeamsButton: some View");
    const interestsIdx = prefs.indexOf("private var interestsSection: some View");
    expect(editIdx).toBeGreaterThan(-1);
    expect(interestsIdx).toBeGreaterThan(editIdx);
    const editBlock = prefs.slice(editIdx, interestsIdx);
    expect(editBlock).toContain('"Edit what you follow"');
    expect(editBlock).toContain("activeOnboardingSheet = .follow");
    expect(editBlock).not.toContain("activeOnboardingSheet = .checklist");

    const emptyIdx = prefs.indexOf("private var emptyTeamsCard: some View");
    const groupIdx = prefs.indexOf("private func teamGroupCard");
    expect(emptyIdx).toBeGreaterThan(-1);
    expect(groupIdx).toBeGreaterThan(emptyIdx);
    const emptyBlock = prefs.slice(emptyIdx, groupIdx);
    expect(emptyBlock).toContain('"Follow your teams"');
    expect(emptyBlock).toContain("activeOnboardingSheet = .follow");
    expect(emptyBlock).not.toContain("activeOnboardingSheet = .checklist");
  });

  test("Open the checklist continues to route to OnboardingView(entryPoint: \"preferences\")", () => {
    const actionsIdx = prefs.indexOf("private var actionsSection: some View");
    const openIdx = prefs.indexOf('"Open the checklist"', actionsIdx);
    expect(actionsIdx).toBeGreaterThan(-1);
    expect(openIdx).toBeGreaterThan(actionsIdx);
    const actionsPrefix = prefs.slice(actionsIdx, openIdx);
    expect(actionsPrefix).toContain("activeOnboardingSheet = .checklist");
    expect(prefs).toContain('OnboardingView(entryPoint: "preferences")');
  });

  test("PreferencesView presents FirstRunChecklistRootView364A in standalone .follow mode and merges server favorites", () => {
    expect(prefs).toContain("case .follow:");
    expect(prefs).toContain("initialStep: .follow");
    expect(prefs).toContain("standaloneStep: true");
    expect(prefs).toContain("followManager.mergeServerFavorites(");
  });

  test("FirstRunChecklistRootView364A supports standaloneStep without rendering 5-row checklist underneath", () => {
    expect(root).toContain("var standaloneStep: Bool = false");
    expect(root).toContain("if standaloneStep, let initialStep");
    expect(root).toContain("stepDestination(for: initialStep)");
    expect(root).toContain("followVM.syncFollowedSubjects(followManager.subjects)");
  });

  test("Follow step seeds existing follows via syncFollowedSubjects and matches via suggestionMatches", () => {
    expect(models).toContain("static func fromFollowedSubject(_ subject: FollowedSubject295A) -> FirstRunSuggestion212A");
    expect(vm).toContain("func syncFollowedSubjects(_ subjects: [FollowedSubject295A])");
    expect(vm).toContain("private func suggestionMatches(_ lhs: FirstRunSuggestion212A, _ rhs: FirstRunSuggestion212A) -> Bool");
    expect(vm).toContain("s1.matches(s2)");
    expect(vm).toContain("!seededSuggestionIds.contains(");
    expect(checklist).toContain("vm.syncFollowedSubjects(followManager.subjects)");
  });
});
