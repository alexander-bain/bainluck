import fs from "fs";
import path from "path";

const ROOT = path.resolve(__dirname, "../../..");
const VM_PATH = path.join(
  ROOT,
  "ios/Bain Luck/Bain Luck/ViewModels/EventDetailViewModel.swift"
);

function stripComments(src: string): string {
  return src
    .split("\n")
    .map((line) => {
      const idx = line.indexOf("//");
      return idx >= 0 ? line.slice(0, idx) : line;
    })
    .join("\n");
}

describe("Scheduled-game iPhone All history retention (#16831)", () => {
  const raw = fs.readFileSync(VM_PATH, "utf8");
  const code = stripComments(raw);

  it("tracks the wire range that produced the held history", () => {
    expect(code).toMatch(/private var appliedHistoryRequestRange:\s*String\?/);
    expect(code).toMatch(/case history\(EventHistoryResponse,\s*requestedRange:\s*String\)/);
    expect(code).toMatch(/appliedHistoryRequestRange\s*=\s*requestedRange/);
    expect(code).toMatch(/appliedHistoryRequestRange\s*=\s*"all"/);
  });

  it("uses effectiveHistoryRange() in both fetchOptional and rereadPricePair (onResync)", () => {
    expect(code).toMatch(/private func effectiveHistoryRange\(\)\s*->\s*String/);
    expect(code).toMatch(
      /let requestedRange = section == \.history \? effectiveHistoryRange\(\) : requestedHistoryRange/
    );
    expect(code).toMatch(/let requestedRange = effectiveHistoryRange\(\)\s*\n\s*async let detailRead/);
    expect(code).not.toMatch(/let requestedRange = self\.requestedHistoryRange\s*\n\s*async let detailRead/);
  });

  it("upgrades unstarted scheduled games whose pre-detail request went out as since_start", () => {
    expect(code).toMatch(
      /private static func isUnstartedScheduledGame\(for event: EventDetail, history: EventHistoryResponse\?\) -> Bool/
    );
    expect(code).toMatch(/guard event\.status\?\.lowercased\(\) == "scheduled" else \{ return false \}/);
    expect(code).toMatch(
      /let needsUnstartedAll = Self\.isUnstartedScheduledGame\(for: ev, history: history\)\s*&& history != nil\s*&& appliedHistoryRequestRange != "all"/
    );
    expect(code).toMatch(
      /guard needsOmittedUpgrade \|\| needsUnstartedAll else \{ return \}/
    );
    expect(code).toMatch(
      /await fetchFullHistory\(markSelected: false, requireOmitted: !needsUnstartedAll\)/
    );
  });
});
