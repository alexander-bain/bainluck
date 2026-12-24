/**
 * Two dated readings on /evals (#12518, #12516): each number is held to its
 * public receipt, and each share is worked out from the counts beside it.
 */

import { CHANCE_FAILURES } from "@/lib/evals/chanceFailures";
import AUDIT from "@/lib/evals/data/matching-audit-2026-12-23.json";
import { MATCHING_AUDIT } from "@/lib/evals/matchingAudit";
import { EVALS_SOURCES } from "@/lib/evals/sources";
import { pacificClockLabel, pacificDayLabel } from "@/lib/evals/truth";
import { wilson95 } from "@/lib/evals/wilson";

beforeEach(() => jest.useFakeTimers({ now: new Date("2026-12-23T16:00:00Z") }));
afterEach(() => jest.useRealTimers());

const pct = (part: number, whole: number) => Math.round((1000 * part) / whole) / 10;

describe("how often a test run fails by chance (#12518)", () => {
  // The comment the source links: #16339, Dec 22.
  const QUOTE =
    "For the seven days requested on #12518, 15/424 runs had a fail-then-pass on the same commit (3.5%, Wilson 95% 2.2–5.8%) and 29/424 were rerun (6.8%).";
  const c = CHANCE_FAILURES;

  it("prints the receipt's own counts, and shares worked out from them", () => {
    expect(QUOTE).toContain(`${c.failedThenPassed}/${c.runs} runs had a fail-then-pass`);
    expect(QUOTE).toContain(`${c.runAgain}/${c.runs} were rerun`);
    expect(QUOTE).toContain(`(${c.failedThenPassedPct}%, Wilson 95% ${c.likelyLowPct}–${c.likelyHighPct}%)`);
    expect(QUOTE).toContain(`(${c.runAgainPct}%)`);
    expect(pct(c.failedThenPassed, c.runs)).toBe(c.failedThenPassedPct);
    expect(pct(c.runAgain, c.runs)).toBe(c.runAgainPct);
    const range = wilson95(c.failedThenPassed, c.runs)!;
    expect(range.map((x) => pct(x, 1))).toEqual([c.likelyLowPct, c.likelyHighPct]);
  });

  it("is dated to the end of its window and listed as a source", () => {
    expect(`${pacificDayLabel(c.truth.asOf)}, ${pacificClockLabel(c.truth.asOf)}`).toBe("Dec 22, 6:47 AM PT");
    expect(EVALS_SOURCES.map((s) => s.href)).toContain(c.truth.source.href);
  });
});

describe("the full matching check (#12516)", () => {
  it("prints the receipt's counts, and they add up", () => {
    const a = MATCHING_AUDIT;
    expect(a.truth.asOf).toBe(AUDIT.measured_at);
    expect(a.twoOrMoreSources + a.oneSource + a.noSource).toBe(a.games);
    expect(a.games).toBeGreaterThan(0);
    expect(AUDIT.layer2_market_linkage.mislinked + AUDIT.layer2_market_linkage.unlinked).toBe(0);
    for (const layer of [
      AUDIT.layer2_market_linkage,
      AUDIT.layer3_futures_surfacing,
      AUDIT.layer4_market_completeness,
    ]) {
      expect(layer.sampled).toBeGreaterThan(0);
      expect(layer.endpoint_failed).toBe(0);
    }
  });

  it("the page's words about the last part are what the receipt says was missing", () => {
    const last = AUDIT.layer4_market_completeness;
    expect(last.games).toBe("next_to_start");
    expect(last.missing_sections).toEqual({});
    expect(last.missing_kalshi_types).toEqual({ spread: last.sampled, total_runs: last.sampled });
    expect(last.complete).toBe(0);
  });
});
