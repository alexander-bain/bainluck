/**
 * #13724, #13726, #13727, #13729: four places in the iPhone app where VoiceOver
 * read letters nobody needs, read a button before its name, or could not reach
 * a control at all. The spoken words themselves are pinned in
 * `BainLuckTests/VoiceOverOneStop13724Tests.swift`; this guard pins the wiring.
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

describe("VoiceOver: one stop that says the name first", () => {
  it("reads a first-run set once, name before state (#13724)", () => {
    const step = slice(
      read("Views/FirstRunChecklistView364A.swift"),
      "struct FirstRunExploreSetsStepView364A: View {",
      "// MARK: - Step 4 & Step 5"
    );
    const stack = step.slice(step.indexOf("MachineryDiscoverEntryCardView("));
    const wiring = [
      ".accessibilityElement(children: .ignore)",
      ".accessibilityLabel(choice.spokenSummary13724)",
      '.accessibilityValue(selected ? "Following" : "Not following")',
      ".accessibilityAddTraits(selected ? [.isButton, .isSelected] : .isButton)",
      ".accessibilityAction { toggle(choice.slug) }",
      '.accessibilityIdentifier("checklist364A.set.',
    ].map((line) => stack.indexOf(line));
    expect(wiring.every((at) => at > 0)).toBe(true);
    expect([...wiring].sort((a, b) => a - b)).toEqual(wiring);
  });

  it("makes each My Stuff section header one heading (#13726)", () => {
    const header = slice(
      read("Views/MyStuffLandingView295A.swift"),
      "private func sectionBlock<Content: View>(",
      "VStack(alignment: .leading, spacing: 10) {\n                content()"
    );
    expect(header).toContain(".foregroundStyle(tint)\n                    .accessibilityHidden(true)");
    expect(header).toContain(".accessibilityElement(children: .combine)");
    expect(header).toContain("spokenSectionHeader13726(title: title, count: count)");
    expect(header).toContain(".accessibilityAddTraits(.isHeader)");
  });

  it("offers Pin and the source note as actions on a My Stuff market card (#13727)", () => {
    const source = read("Views/MyStuffLandingView295A.swift");
    const button = slice(source, "private func marketCardButton(", "private func movedEntryCard(");
    expect(button).toContain(
      ".modifier(MyStuffMarketCardActions13727(market: market, pinManager: pinManager))"
    );

    const actions = slice(
      source,
      "private struct MyStuffMarketCardActions13727: ViewModifier {",
      "struct MyStuffMarketRowCardContent15205: View {"
    );
    expect(actions).toContain(".accessibilityActions {");
    expect(actions).toContain('pinManager.togglePin(type: "future", id: market.marketId)');
    expect(actions).toContain("SourceMarkSheet(");
    // The note opens with the number the card prints, not with one rounded again (#16327).
    expect(actions).toContain("renderedPercent: market.renderedPercent, subject: market.outcomeLabel");
    expect(actions).not.toContain("renderedPercent: nil");

    // The controls drawn inside the button are not spoken twice.
    const content = source.slice(source.indexOf("struct MyStuffMarketRowCardContent15205: View {"));
    const rows = read("Utilities/TwoOutcomePairDisplay15205.swift");
    for (const [text, control, count] of [
      [content, "PinButton(type: \"future\", id: market.marketId, compact: true)", 3],
      [content, "mark.buttonStyle(.borderless)", 2],
      [rows, "mark.buttonStyle(.borderless)", 2],
    ] as const) {
      const after = text.split(control).slice(1);
      expect(after).toHaveLength(count);
      for (const rest of after) expect(rest.trimStart()).toMatch(/^\.accessibilityHidden\(true\)/);
    }
  });

  it("never speaks a team badge's letters (#13729)", () => {
    const body = slice(
      read("Components/TeamLogoView.swift"),
      "var body: some View {",
      "private var initialsFallback: some View {"
    );
    expect(body).toMatch(/\n {8}\.accessibilityHidden\(true\)\n {4}\}/);
  });
});
